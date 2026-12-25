"""Tests for the login."""

import time

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from custom_components.anwb_laadpas.auth import (
    InvalidCode,
    InvalidCredentials,
    LaadpasConnectionError,
    LaadpasError,
    LoginExpired,
    LoginFlow,
    LoginPageChanged,
    Tokens,
    refresh,
)

from .server import CODE, EMAIL, PASSWORD, USER_ID, FakeServer

OLD = Tokens("access-1", "refresh-1", 0, USER_ID)


@pytest.fixture
def flow(hass: HomeAssistant, server: FakeServer) -> LoginFlow:
    """Return a login flow that talks to the fake server."""
    return LoginFlow(async_create_clientsession(hass))


async def test_login_returns_tokens(flow: LoginFlow, server: FakeServer) -> None:
    """A correct password gives tokens and sends the complete form."""
    tokens = await flow.start(EMAIL, PASSWORD)
    assert tokens is not None
    assert tokens.access_token == "access-1"
    assert tokens.refresh_token == "refresh-1"
    assert tokens.user_id == USER_ID
    assert tokens.expires_at == pytest.approx(time.time() + 604800, abs=5)

    [(_, _, form)] = [r for r in server.paths("/Account/Login") if r[0] == "post"]
    assert form == {
        "ReturnUrl": "/connect/authorize/callback?a=1&b=2",
        "EmailAddress": EMAIL,
        "Password": PASSWORD,
        "button": "login",
        "__RequestVerificationToken": "login-token",
    }
    [(_, authorize, _)] = server.paths("/connect/authorize")
    assert authorize.query["redirect_uri"] == "nl.anwb.laadpas:/callback"
    assert authorize.query["code_challenge_method"] == "S256"
    [(_, _, exchange)] = server.paths("/connect/token")
    assert exchange["code"] == "the-code"
    assert len(exchange["code_verifier"]) >= 43


async def test_wrong_password_raises_invalid_credentials(flow: LoginFlow) -> None:
    """The login form that comes back means a wrong password."""
    with pytest.raises(InvalidCredentials):
        await flow.start(EMAIL, "wrong")


@pytest.mark.parametrize("redirect_page", [False, True])
async def test_two_factor_login(
    flow: LoginFlow, server: FakeServer, redirect_page: bool
) -> None:
    """A code completes the login, also with a redirect page at the end."""
    server.two_factor = True
    server.redirect_page = redirect_page
    assert await flow.start(EMAIL, PASSWORD) is None
    tokens = await flow.submit_code(CODE)
    assert tokens.user_id == USER_ID
    form = server.paths("/account/two-factor-authentication")[-1][2]
    assert form == {
        "TwoFactorCode": CODE,
        "button": "login",
        "__RequestVerificationToken": "code-token",
    }


async def test_wrong_code_can_be_repeated(flow: LoginFlow, server: FakeServer) -> None:
    """A wrong code does not end the login."""
    server.two_factor = True
    await flow.start(EMAIL, PASSWORD)
    with pytest.raises(InvalidCode):
        await flow.submit_code("000000")
    assert (await flow.submit_code(CODE)).user_id == USER_ID


async def test_unknown_page_raises_login_page_changed(
    flow: LoginFlow, server: FakeServer
) -> None:
    """A page without the known fields is not a wrong password."""
    server.overrides["/Account/Login"] = {"text": "<form><input name='Other'></form>"}
    with pytest.raises(LoginPageChanged):
        await flow.start(EMAIL, PASSWORD)


@pytest.mark.parametrize(
    "location",
    [
        "https://evil.example/Account/Login",
        "http://account.deftpower.com/Account/Login",
        "nl.anwb.laadpas:/callback?code=x&state=wrong",
        "nl.anwb.laadpas:/callback?error=access_denied",
    ],
)
async def test_unexpected_redirect_raises_login_page_changed(
    flow: LoginFlow, server: FakeServer, location: str
) -> None:
    """The login never leaves the login server or accepts a foreign answer."""
    server.overrides["/connect/authorize"] = {
        "status": 302,
        "headers": {"Location": location},
    }
    with pytest.raises(LoginPageChanged):
        await flow.start(EMAIL, PASSWORD)
    assert len(server.requests) == 1


@pytest.mark.parametrize("answer", [{"exc": TimeoutError()}, {"status": 503}])
async def test_server_problem_raises_connection_error(
    flow: LoginFlow, server: FakeServer, answer: dict
) -> None:
    """A server problem is not a wrong password."""
    server.overrides["/connect/authorize"] = answer
    with pytest.raises(LaadpasConnectionError):
        await flow.start(EMAIL, PASSWORD)


async def test_refresh(hass: HomeAssistant, server: FakeServer) -> None:
    """The renewal returns new tokens for the same user."""
    tokens = await refresh(async_create_clientsession(hass), OLD)
    assert tokens.access_token == "access-renewed-1"
    assert tokens.refresh_token == "refresh-renewed-1"
    assert tokens.user_id == USER_ID


async def test_refresh_keeps_old_refresh_token_when_none_returned(
    hass: HomeAssistant, server: FakeServer
) -> None:
    """The server may leave out an unchanged refresh token."""
    server.rotate = False
    tokens = await refresh(async_create_clientsession(hass), OLD)
    assert tokens.refresh_token == "refresh-1"


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ({"status": 400, "json": {"error": "invalid_grant"}}, LoginExpired),
        ({"status": 503, "text": "down"}, LaadpasConnectionError),
        ({"status": 429}, LaadpasConnectionError),
        ({"exc": TimeoutError()}, LaadpasConnectionError),
        ({"status": 200, "text": "<html>"}, LaadpasConnectionError),
        ({"status": 400, "json": {"error": "invalid_client"}}, LaadpasError),
    ],
)
async def test_refresh_errors(
    hass: HomeAssistant,
    server: FakeServer,
    answer: dict,
    error: type[LaadpasError],
) -> None:
    """Only a rejected refresh token means that the login expired."""
    server.overrides["/connect/token"] = answer
    with pytest.raises(LaadpasError) as caught:
        await refresh(async_create_clientsession(hass), OLD)
    assert type(caught.value) is error

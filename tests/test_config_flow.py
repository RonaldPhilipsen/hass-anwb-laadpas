"""Tests for the setup form."""

import pytest
from homeassistant.components.recorder import Recorder
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.anwb_laadpas.const import DOMAIN

from .server import CODE, EMAIL, PASSWORD, USER_ID, FakeServer

LOGIN = {"email": EMAIL, "password": PASSWORD}


@pytest.fixture(autouse=True)
def use_recorder(recorder_mock: Recorder) -> None:
    """The integration depends on the recorder."""


async def start(hass: HomeAssistant, login: dict[str, str] = LOGIN):
    """Open the setup form and submit it."""
    form = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert form["step_id"] == "user"
    return await hass.config_entries.flow.async_configure(form["flow_id"], login)


async def test_user_flow_creates_entry(hass: HomeAssistant, server: FakeServer) -> None:
    """The entry keeps tokens, but never the password."""
    result = await start(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "ANWB account"
    assert result["result"].unique_id == USER_ID
    assert set(result["data"]) == {
        "access_token",
        "refresh_token",
        "expires_at",
        "user_id",
    }
    assert PASSWORD not in str(result["data"])


async def test_two_factor_step(hass: HomeAssistant, server: FakeServer) -> None:
    """An account with two-factor login gets a second form."""
    server.two_factor = True
    form = await start(hass)
    assert form["step_id"] == "code"
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"code": f" {CODE} "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_wrong_code_shows_error_and_can_be_repeated(
    hass: HomeAssistant, server: FakeServer
) -> None:
    """A wrong code keeps the login open."""
    server.two_factor = True
    form = await start(hass)
    form = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"code": "000000"}
    )
    assert (form["step_id"], form["errors"]) == ("code", {"base": "invalid_code"})
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"code": CODE}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_problem_after_the_code_returns_to_the_login(
    hass: HomeAssistant, server: FakeServer, caplog: pytest.LogCaptureFixture
) -> None:
    """The user can start again, and the log has the reason."""
    server.two_factor = True
    form = await start(hass)
    server.overrides["/connect/authorize/callback"] = {"status": 503}
    form = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"code": CODE}
    )
    assert (form["step_id"], form["errors"]) == ("user", {"base": "cannot_connect"})
    assert "LaadpasConnectionError: HTTP 503" in caplog.text
    for secret in (EMAIL, PASSWORD, CODE):
        assert secret not in caplog.text
    server.overrides.clear()
    form = await hass.config_entries.flow.async_configure(form["flow_id"], LOGIN)
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"code": CODE}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (None, "invalid_auth"),
        ({"status": 503}, "cannot_connect"),
        ({"text": "<form></form>"}, "login_page_changed"),
    ],
)
async def test_errors(
    hass: HomeAssistant, server: FakeServer, answer: dict | None, error: str
) -> None:
    """Each problem has its own message, and a new attempt works."""
    if answer:
        server.overrides["/Account/Login"] = answer
        form = await start(hass)
    else:
        form = await start(hass, LOGIN | {"password": "wrong"})
    assert (form["step_id"], form["errors"]) == ("user", {"base": error})
    server.overrides.clear()
    result = await hass.config_entries.flow.async_configure(form["flow_id"], LOGIN)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_same_account_twice_aborts(
    hass: HomeAssistant, server: FakeServer, entry: MockConfigEntry
) -> None:
    """One account has one entry."""
    result = await start(hass)
    assert result["reason"] == "already_configured"


async def test_reauth_updates_tokens(
    hass: HomeAssistant, server: FakeServer, entry: MockConfigEntry
) -> None:
    """A new login replaces the tokens of the same entry."""
    server.two_factor = True
    server.valid_access = "access-new"
    form = await entry.start_reauth_flow(hass)
    assert form["step_id"] == "reauth_confirm"
    form = await hass.config_entries.flow.async_configure(form["flow_id"], LOGIN)
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"code": CODE}
    )
    await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert entry.data["access_token"] == "access-new"


async def test_reauth_with_other_account_aborts(
    hass: HomeAssistant, server: FakeServer, entry: MockConfigEntry
) -> None:
    """Another account cannot take over the entry."""
    server.user_id = "somebody-else"
    form = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(form["flow_id"], LOGIN)
    assert result["reason"] == "wrong_account"
    assert entry.data["access_token"] == "access-1"

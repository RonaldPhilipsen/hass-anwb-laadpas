"""Login and token renewal for the Deftpower login server."""

import base64
import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout
from yarl import URL

from .const import AUTH_URL, CLIENT_ID, REDIRECT_URI, SCOPE, TENANT_ID

TIMEOUT = ClientTimeout(total=30)
MAX_STEPS = 10
CALLBACK_PATH = "/connect/authorize/callback"


class LaadpasError(Exception):
    """The service gave an unexpected answer."""


class LaadpasConnectionError(LaadpasError):
    """The service is not available."""


class InvalidCredentials(LaadpasError):
    """The email address or the password is wrong."""


class InvalidCode(LaadpasError):
    """The two-factor code is wrong."""


class LoginExpired(LaadpasError):
    """The user must sign in again."""


class LoginPageChanged(LaadpasError):
    """The login page does not have the expected form."""


@dataclass(frozen=True, slots=True)
class Tokens:
    """The result of a login."""

    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: float
    user_id: str


@dataclass(slots=True)
class _Form:
    names: set[str] = field(default_factory=set)
    hidden: dict[str, str] = field(default_factory=dict)
    button: dict[str, str] = field(default_factory=dict)


class _Page(HTMLParser):
    """The forms and the redirect address of a login page."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.forms: list[_Form] = []
        self._inside = False
        self._refresh: str | None = None
        self._links: list[str] = []
        self.feed(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or "" for key, value in attrs}
        if tag == "form":
            self.forms.append(_Form())
            self._inside = True
        elif tag == "meta" and values.get("http-equiv", "").lower() == "refresh":
            self._refresh = values.get("content", "").partition("=")[2].strip(" '\"")
        elif tag == "a":
            self._links.append(values.get("href", ""))
        elif self._inside and (name := values.get("name")):
            form = self.forms[-1]
            value = values.get("value", "")
            if tag == "button" and not form.button:
                form.button = {name: value}
            elif tag == "input":
                form.names.add(name)
                if values.get("type") == "hidden":
                    form.hidden[name] = value

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._inside = False

    def form_with(self, *names: str) -> _Form | None:
        """Return the form that has all these fields."""
        return next((form for form in self.forms if form.names.issuperset(names)), None)

    @property
    def redirect(self) -> str | None:
        """Return the target of a page that only sends the browser onward."""
        if self.forms:
            return None
        if self._refresh:
            return self._refresh
        targets = (CALLBACK_PATH, REDIRECT_URI)
        return next(
            (x for x in self._links if x.removeprefix(AUTH_URL).startswith(targets)),
            None,
        )


class LoginFlow:
    """One login, with a two-factor code if the account needs it."""

    def __init__(self, session: ClientSession) -> None:
        """Use a session with its own cookies for each login."""
        self._session = session
        self._verifier = secrets.token_urlsafe(48)
        self._state = secrets.token_urlsafe(16)
        self._url = URL(AUTH_URL)
        self._code_form: _Form | None = None

    async def start(self, email: str, password: str) -> Tokens | None:
        """Sign in. None means that submit_code must follow."""
        challenge = hashlib.sha256(self._verifier.encode()).digest()
        self._url = URL(f"{AUTH_URL}/connect/authorize").with_query(
            client_id=CLIENT_ID,
            redirect_uri=REDIRECT_URI,
            response_type="code",
            scope=SCOPE,
            code_challenge=base64.urlsafe_b64encode(challenge).decode().rstrip("="),
            code_challenge_method="S256",
            state=self._state,
            acr_values=f"tenant:{TENANT_ID}",
            prompt="login",
        )
        page = await self._browse()
        form = isinstance(page, _Page) and page.form_with("EmailAddress", "Password")
        if not form:
            raise LoginPageChanged("no login form")
        result = await self._browse(
            form.hidden | form.button | {"EmailAddress": email, "Password": password}
        )
        if isinstance(result, Tokens):
            return result
        if result.form_with("EmailAddress", "Password"):
            raise InvalidCredentials
        self._code_form = result.form_with("TwoFactorCode")
        if not self._code_form:
            raise LoginPageChanged("unknown page after the password")
        return None

    async def submit_code(self, code: str) -> Tokens:
        """Complete the login. Repeat this call after InvalidCode."""
        if not (form := self._code_form):
            raise LoginPageChanged("no code form")
        result = await self._browse(form.hidden | form.button | {"TwoFactorCode": code})
        if isinstance(result, Tokens):
            return result
        if again := result.form_with("TwoFactorCode"):
            self._code_form = again
            raise InvalidCode
        raise LoginPageChanged("unknown page after the code")

    async def _browse(self, data: dict[str, str] | None = None) -> _Page | Tokens:
        """Request the current address and follow redirects by hand."""
        for _ in range(MAX_STEPS):
            status, location, text = await self._request(data)
            data = None
            if status == 200:
                page = _Page(text)
                if not (location := page.redirect):
                    return page
            if not location:
                raise LoginPageChanged(f"HTTP {status}")
            if location.startswith(REDIRECT_URI):
                return await self._exchange(URL(location))
            self._url = self._url.join(URL(location))
            if self._url.origin() != URL(AUTH_URL):
                raise LoginPageChanged("redirect to another server")
        raise LoginPageChanged("too many redirects")

    async def _request(self, data: dict[str, str] | None) -> tuple[int, str, str]:
        try:
            async with self._session.request(
                "POST" if data else "GET",
                self._url,
                data=data,
                allow_redirects=False,
                timeout=TIMEOUT,
            ) as response:
                raise_if_unavailable(response.status)
                return (
                    response.status,
                    response.headers.get("Location", ""),
                    await response.text(),
                )
        except (ClientError, TimeoutError) as err:
            raise LaadpasConnectionError(type(err).__name__) from err

    async def _exchange(self, callback: URL) -> Tokens:
        if callback.query.get("state") != self._state or "code" not in callback.query:
            raise LoginPageChanged("the login gave no code")
        answer = await _token_request(
            self._session,
            grant_type="authorization_code",
            code=callback.query["code"],
            redirect_uri=REDIRECT_URI,
            code_verifier=self._verifier,
        )
        try:
            # The token comes directly from the server over TLS, so its
            # signature needs no extra check.
            body = answer["id_token"].split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            return _tokens(answer, answer["refresh_token"], claims["user_id"])
        except (KeyError, IndexError, ValueError) as err:
            raise LaadpasError("incomplete token answer") from err


async def refresh(session: ClientSession, tokens: Tokens) -> Tokens:
    """Renew the tokens without the user."""
    answer = await _token_request(
        session, grant_type="refresh_token", refresh_token=tokens.refresh_token
    )
    try:
        return _tokens(
            answer, answer.get("refresh_token") or tokens.refresh_token, tokens.user_id
        )
    except (KeyError, ValueError) as err:
        raise LaadpasError("incomplete token answer") from err


def raise_if_unavailable(status: int) -> None:
    """Separate a busy or broken server from a rejected request."""
    if status == 429 or status >= 500:
        raise LaadpasConnectionError(f"HTTP {status}")


def _tokens(answer: dict[str, Any], refresh_token: str, user_id: str) -> Tokens:
    return Tokens(
        access_token=answer["access_token"],
        refresh_token=refresh_token,
        expires_at=time.time() + float(answer["expires_in"]),
        user_id=user_id,
    )


async def _token_request(session: ClientSession, **data: str) -> dict[str, Any]:
    try:
        async with session.post(
            f"{AUTH_URL}/connect/token",
            data=data | {"client_id": CLIENT_ID},
            timeout=TIMEOUT,
        ) as response:
            raise_if_unavailable(response.status)
            answer = await response.json(content_type=None)
            status = response.status
    except (ClientError, TimeoutError, ValueError) as err:
        raise LaadpasConnectionError(type(err).__name__) from err
    if status == 200 and isinstance(answer, dict):
        return answer
    error = answer.get("error") if isinstance(answer, dict) else None
    if error == "invalid_grant":
        raise LoginExpired
    raise LaadpasError(f"token request: HTTP {status}, {error}")

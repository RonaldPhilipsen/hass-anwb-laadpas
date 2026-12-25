"""A fake Deftpower login server and API."""

import base64
import json
import re
from pathlib import Path
from typing import Any

from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

FIXTURES = Path(__file__).parent / "fixtures"
EMAIL = "driver@example.com"
PASSWORD = "correct-password"
CODE = "123456"
USER_ID = "user-1"
PROFILE_ID = "profile-1"

LOGIN_PAGE = """
<a href="/languages?culture=nl-NL">nl</a>
<form action="" method="post">
<input type="hidden" name="ReturnUrl" value="/connect/authorize/callback?a=1&amp;b=2">
<input type="email" name="EmailAddress" value=""><input type="password" name="Password">
<button name="button" value="login">Log in</button>
<input name="__RequestVerificationToken" type="hidden" value="login-token"></form>
"""
CODE_PAGE = """
<form action="" method="post"><input name="TwoFactorCode">
<input type="checkbox" name="RememberMachine" value="true">
<button name="button" value="login">Log in</button>
<input name="__RequestVerificationToken" type="hidden" value="code-token"></form>
"""
REDIRECT_PAGE = """
<meta http-equiv="refresh" content="0;url=/connect/authorize/callback?a=1&amp;b=2">
"""


def load(name: str) -> Any:
    """Read a fixture."""
    return json.loads((FIXTURES / name).read_text())


def id_token(user_id: str = USER_ID) -> str:
    """Return an unsigned ID token."""
    body = base64.urlsafe_b64encode(json.dumps({"user_id": user_id}).encode())
    return f"header.{body.decode().rstrip('=')}.signature"


class FakeServer:
    """Answer requests and remember them."""

    def __init__(self, mocker: AiohttpClientMocker) -> None:
        self.two_factor = False
        self.redirect_page = False
        self.user_id = USER_ID
        self.valid_access = "access-1"
        self.renewals = 0
        self.rotate = True
        self.expires_in = 604800
        self.state: str | None = None
        self.overrides: dict[str, dict[str, Any]] = {}
        self.pages: list[dict[str, Any]] | None = None
        self.fail_offset: int | None = None
        self.sessions = load("sessions.json")
        self.statistics = load("statistics.json")
        self.requests: list[tuple[str, URL, Any]] = []
        pattern = re.compile(r"^https://(account|api)\.deftpower\.com/")
        for method in ("get", "post"):
            mocker.request(method, pattern, side_effect=self._answer)

    def paths(self, suffix: str) -> list[tuple[str, URL, Any]]:
        """Return the requests for one path."""
        return [r for r in self.requests if r[1].path.endswith(suffix)]

    async def _answer(
        self, method: str, url: URL, data: Any
    ) -> AiohttpClientMockResponse:
        self.requests.append((method.lower(), url, data))
        for path, override in self.overrides.items():
            if url.path.endswith(path):
                return AiohttpClientMockResponse(method, url, **override)
        return AiohttpClientMockResponse(
            method, url, **self._route(method.lower(), url, data)
        )

    def _route(self, method: str, url: URL, data: Any) -> dict[str, Any]:
        match method, url.path:
            case "get", "/connect/authorize":
                self.state = url.query["state"]
                return _redirect("/Account/Login?ReturnUrl=x")
            case "get", "/Account/Login":
                return {"text": LOGIN_PAGE}
            case "post", "/Account/Login":
                if data["Password"] != PASSWORD:
                    return {"text": LOGIN_PAGE}
                if self.two_factor:
                    return _redirect("/account/two-factor-authentication")
                return _redirect("/connect/authorize/callback?a=1")
            case "get", "/account/two-factor-authentication":
                return {"text": CODE_PAGE}
            case "post", "/account/two-factor-authentication":
                if data["TwoFactorCode"] != CODE:
                    return {"text": CODE_PAGE}
                if self.redirect_page:
                    return {"text": REDIRECT_PAGE}
                return _redirect("/connect/authorize/callback?a=1")
            case "get", "/connect/authorize/callback":
                return _redirect(
                    f"nl.anwb.laadpas:/callback?code=the-code&state={self.state}"
                )
            case "post", "/connect/token":
                return self._token(data)
        return self._api(url)

    def _token(self, data: dict[str, str]) -> dict[str, Any]:
        answer: dict[str, Any] = {
            "access_token": self.valid_access,
            "expires_in": self.expires_in,
            "id_token": id_token(self.user_id),
            "refresh_token": "refresh-1",
        }
        if data["grant_type"] == "refresh_token":
            self.renewals += 1
            self.valid_access = f"access-renewed-{self.renewals}"
            answer["access_token"] = self.valid_access
            answer["refresh_token"] = f"refresh-renewed-{self.renewals}"
            if not self.rotate:
                del answer["refresh_token"]
        return {"json": answer}

    def _api(self, url: URL) -> dict[str, Any]:
        path = url.path.removeprefix("/app-backend/v1/")
        if path == f"users/{self.user_id}":
            return {"json": {"result": {"profileIds": [PROFILE_ID]}}}
        if path == "sessions":
            offset = int(url.query.get("offset", 0))
            if offset == self.fail_offset:
                return {"status": 503}
            if self.pages is not None:
                items = self.pages[offset : offset + int(url.query["limit"])]
                return {"json": {"result": items}}
            return {"json": self.sessions if offset == 0 else {"result": []}}
        if path.endswith("session-statistics"):
            return {"json": self.statistics}
        return {"status": 404}


def _redirect(location: str) -> dict[str, Any]:
    return {"status": 302, "headers": {"Location": location}}

"""Test the ANWB Laadpas login and save anonymized API answers.

Run: uv run scripts/probe.py

The script only reads data. It keeps the password and the tokens in memory and
never writes them to a file or to the screen.
"""

import asyncio
import base64
import getpass
import hashlib
import json
import re
import secrets
import sys
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout
from yarl import URL

API_URL = "https://api.deftpower.com/app-backend/"
AUTH_URL = "https://account.deftpower.com"
CLIENT_ID = "fd0addd9-7ef0-48cb-b4bc-19373e6203a7"
TENANT_ID = "468e5c33-2b83-42f6-a623-a7305e77dcc0"
REDIRECT_URI = "nl.anwb.laadpas:/callback"
APP_HEADERS = {
    "Ocp-Apim-Subscription-Key": "6837277c24284370b90beb35b8fe469b",
    "Accept-Language": "nl",
    "X-App-Version": "2.5.1",
    "X-App-Platform": "android",
}
OUTPUT = Path(__file__).parent.parent / "probe-output"

SAFE_STRING_KEYS = {"currency", "sessionStatus"}
TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\dT[\d:.]+(Z|[+-]\d\d:\d\d)?")
SAFE_KEY = re.compile(r"[A-Za-z][A-Za-z_]{0,60}")
LOCATION_KEY = re.compile(r"lat|lng|lon|coord", re.IGNORECASE)


class ProbeError(Exception):
    """The probe cannot continue."""


class Form:
    """One form of a page."""

    def __init__(self, action: str) -> None:
        self.action = action
        self.names: set[str] = set()
        self.hidden: dict[str, str] = {}
        self.buttons: list[tuple[str, str]] = []


class FormParser(HTMLParser):
    """Collect the forms of a page."""

    def __init__(self) -> None:
        super().__init__()
        self.forms: list[Form] = []
        self.inside = False
        self.refresh: str | None = None
        self.links: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or "" for key, value in attrs}
        if tag == "meta" and values.get("http-equiv", "").lower() == "refresh":
            _, _, target = values.get("content", "").partition("=")
            self.refresh = target.strip(" '\"") or values.get("data-url")
        elif tag == "a" and values.get("href"):
            self.links.append(values["href"])
        elif tag == "script" and values.get("src"):
            self.scripts.append(values["src"])
        if tag == "form":
            self.forms.append(Form(values.get("action", "")))
            self.inside = True
            return
        name = values.get("name")
        if not self.inside or not name:
            return
        form = self.forms[-1]
        kind = values.get("type", "")
        if tag == "button" or (tag == "input" and kind == "submit"):
            form.buttons.append((name, values.get("value", "")))
        elif tag == "input":
            form.names.add(name)
            if kind == "hidden":
                form.hidden[name] = values.get("value", "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self.inside = False

    def find(self, *names: str) -> Form | None:
        """Return the form that has all these fields."""
        return next((f for f in self.forms if set(names) <= f.names), None)

    def continuation(self) -> str | None:
        """Return the address of a "you are being redirected" page."""
        if self.refresh:
            return self.refresh
        targets = ("/connect/authorize/callback", REDIRECT_URI)
        return next(
            (x for x in self.links if x.removeprefix(AUTH_URL).startswith(targets)),
            None,
        )


class Anonymizer:
    """Replace everything that can identify a person or a place."""

    def __init__(self) -> None:
        self.ids: dict[str, str] = {}

    def clean(self, value: Any, key: str = "") -> Any:
        """Return a copy that is safe to share."""
        if isinstance(value, dict):
            return {
                (k if SAFE_KEY.fullmatch(k) else "<key>"): self.clean(v, k)
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [self.clean(item, key) for item in value]
        if value is None or isinstance(value, bool):
            return value
        if key.lower().endswith(("id", "ids")):
            return self.ids.setdefault(str(value), f"id-{len(self.ids) + 1}")
        if isinstance(value, int | float):
            return 0 if LOCATION_KEY.search(key) else value
        if key in SAFE_STRING_KEYS or TIMESTAMP.fullmatch(value):
            return value
        return "<str>"


async def login(session: ClientSession, email: str, password: str) -> dict[str, Any]:
    """Sign in the way the app does and return the token answer."""
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    state = secrets.token_urlsafe(16)
    url = URL(f"{AUTH_URL}/connect/authorize").with_query(
        client_id=CLIENT_ID,
        redirect_uri=REDIRECT_URI,
        response_type="code",
        scope="openid app-backend offline_access",
        code_challenge=challenge,
        code_challenge_method="S256",
        state=state,
        acr_values=f"tenant:{TENANT_ID}",
        prompt="login",
    )
    form: dict[str, str] | None = None
    submitted = False
    code_attempts = 0
    for _ in range(20):
        request = (
            session.post(url, data=form, allow_redirects=False)
            if form
            else session.get(url, allow_redirects=False)
        )
        form = None
        async with request as response:
            location: str | None = None
            page = FormParser()
            if response.status in (301, 302, 303, 307, 308):
                location = response.headers["Location"]
            elif response.status == 200:
                page.feed(await response.text())
                if not page.forms:
                    location = page.continuation()
            else:
                raise ProbeError(f"Login page gave HTTP {response.status}")
            if location:
                if location.startswith(REDIRECT_URI):
                    query = URL(location).query
                    if query.get("state") != state or "code" not in query:
                        raise ProbeError(f"Login error: {query.get('error')}")
                    return await token_request(
                        session,
                        grant_type="authorization_code",
                        code=query["code"],
                        redirect_uri=REDIRECT_URI,
                        code_verifier=verifier,
                    )
                url = url.join(URL(location))
                if url.origin() != URL(AUTH_URL).origin():
                    raise ProbeError(f"Unexpected redirect to host {url.host}")
                continue
        if found := page.find("EmailAddress", "Password"):
            if submitted:
                raise ProbeError("The login page came back: wrong email or password?")
            submitted = True
            answers = {"EmailAddress": email, "Password": password}
        elif found := page.find("TwoFactorCode"):
            if code_attempts == 3:
                raise ProbeError("The code page came back 3 times")
            code_attempts += 1
            print(f"Two-factor page, attempt {code_attempts}")
            print(f"  buttons: {found.buttons}")
            print(f"  other forms: {[f.buttons for f in page.forms if f is not found]}")
            code = await asyncio.to_thread(input, "Two-factor code: ")
            answers = {"TwoFactorCode": code.strip()}
        else:
            fields = [sorted(f.names) for f in page.forms]
            links = sorted({x.split("?")[0].split("#")[0] for x in page.links})
            raise ProbeError(
                f"Unknown page at {url.path}\n  fields: {fields}\n"
                f"  links: {links}\n  scripts: {page.scripts}"
            )
        form = found.hidden | answers | dict(found.buttons[:1])
        if found.action:
            url = url.join(URL(found.action))
            if url.origin() != URL(AUTH_URL).origin():
                raise ProbeError(f"The form goes to host {url.host}")
    raise ProbeError("Too many redirects")


async def token_request(session: ClientSession, **data: str) -> dict[str, Any]:
    """Call the token endpoint."""
    async with session.post(
        f"{AUTH_URL}/connect/token", data=data | {"client_id": CLIENT_ID}
    ) as response:
        if response.status != 200:
            try:
                reason = (await response.json()).get("error")
            except ValueError, ClientError:
                reason = "no JSON"
            raise ProbeError(f"Token request: HTTP {response.status}, {reason}")
        return await response.json()


def unwrap(answer: Any) -> Any:
    """Return the content of a result wrapper, if there is one."""
    return answer.get("result", answer) if isinstance(answer, dict) else answer


async def main(email: str, password: str) -> None:
    """Run the probe."""
    anonymizer = Anonymizer()
    OUTPUT.mkdir(exist_ok=True)

    async with ClientSession(timeout=ClientTimeout(total=30)) as session:
        tokens = await login(session, email, password)
        print("Login: OK")
        print(f"  token lifetime: {tokens.get('expires_in')} seconds")
        old_refresh = tokens.get("refresh_token")
        if not old_refresh:
            raise ProbeError("The login gave no refresh token")
        body = tokens["id_token"].split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if "user_id" not in claims:
            raise ProbeError(f"No user_id claim. Claims: {sorted(claims)}")
        user_id = claims["user_id"]

        tokens = await token_request(
            session, grant_type="refresh_token", refresh_token=old_refresh
        )
        new_refresh = tokens.get("refresh_token")
        print("Token renewal: OK")
        print(
            f"  new refresh token each time: {new_refresh not in (None, old_refresh)}"
        )
        headers = APP_HEADERS | {"Authorization": f"Bearer {tokens['access_token']}"}

        async def get(name: str, path: str, **query: str | int) -> Any:
            url = URL(API_URL + path).with_query(query)
            async with session.get(url, headers=headers) as response:
                print(f"{name}: HTTP {response.status}")
                if response.status != 200:
                    return None
                answer = await response.json()
            text = json.dumps(anonymizer.clean(answer), indent=2)
            (OUTPUT / f"{name}.json").write_text(text + "\n")
            if isinstance(answer, dict):
                print(f"  top-level keys: {sorted(answer)}")
            return unwrap(answer)

        user = await get("user", f"v1/users/{user_id}")
        profile_ids = (user or {}).get("profileIds") or []
        print(f"Profiles: {len(profile_ids)}")
        for number, profile_id in enumerate(profile_ids, 1):
            for offset in (0, 20):
                query: dict[str, str | int] = {"limit": 20, "profileId": profile_id}
                if offset:
                    query["offset"] = offset
                name = f"profile{number}-sessions-{offset}"
                sessions = await get(name, "v1/sessions", **query)
                if not isinstance(sessions, list):
                    continue
                print(f"  sessions on this page: {len(sessions)}")
                for item in sessions:
                    if item.get("sessionStatus") == "ACTIVE":
                        empty = sorted(k for k, v in item.items() if v is None)
                        print(f"  ACTIVE session, empty fields: {empty}")
            await get(
                f"profile{number}-statistics",
                f"v1/users/{user_id}/profiles/{profile_id}/session-statistics",
                year=datetime.now().astimezone().year,
            )
    print(f"\nAnonymized answers are in {OUTPUT}")


if __name__ == "__main__":
    try:
        asyncio.run(
            main(
                input("ANWB Laadpas email: ").strip(),
                getpass.getpass("Password (not shown): "),
            )
        )
    except (ProbeError, ClientError, TimeoutError) as err:
        sys.exit(f"STOPPED: {err or type(err).__name__}")

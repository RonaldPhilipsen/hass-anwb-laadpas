# ANWB Laadpas Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A read-only Home Assistant integration that shows the current ANWB Laadpas session, costs, and the history of costs and usage.

**Architecture:** An API client without Home Assistant imports handles login, token renewal and requests. One coordinator per account feeds the entities. A separate module keeps a local copy of all sessions and rebuilds the long-term statistics from it.

**Tech Stack:** Python 3.14, Home Assistant, aiohttp, uv, ruff, ty, prek, mise, pytest-homeassistant-custom-component.

**Spec:** `docs/superpowers/specs/2026-12-25-anwb-laadpas-design.md`

## Global Constraints

- Domain `anwb_laadpas`. Minimum Home Assistant version `2026.10.0`. No runtime requirements in the manifest.
- Read-only: no call to `/commands/*` or any other write endpoint.
- Never store or log the password. Never log tokens, addresses or request bodies.
- API base `https://api.deftpower.com/app-backend/`. Login server `https://account.deftpower.com`.
- Client ID `fd0addd9-7ef0-48cb-b4bc-19373e6203a7`, tenant `468e5c33-2b83-42f6-a623-a7305e77dcc0`, redirect `nl.anwb.laadpas:/callback`, scope `openid app-backend offline_access`.
- API headers: `Authorization: Bearer <token>`, `Ocp-Apim-Subscription-Key: 6837277c24284370b90beb35b8fe469b`, `Accept-Language: nl`, `X-App-Version: 2.5.1`, `X-App-Platform: android`.
- Poll every 15 minutes, every 2 minutes during an active session. Full history read once a day.
- Costs: EUR including VAT. `INVALID` sessions never count.
- Texts in English and Dutch. Tests never contact the live service.
- Commits have no Claude attribution.

## Review Focus

1. The history request fails halfway: existing graphs stay unchanged (Task 5).
2. A running session has `null` for kWh and price: the sensors show unknown, not 0 (Task 4).
3. The server is down during token renewal: no request to sign in again (Task 3).
4. The server replaces the refresh token at each renewal: the new token is saved, so a restart still works (Task 4).
5. A session ends across midnight or a clock change: it counts once, in its UTC end hour (Task 5).

## File Structure

```
mise.toml  prek.toml  pyproject.toml  uv.lock  .gitignore  hacs.json  README.md
scripts/probe.py                      throwaway login test
custom_components/anwb_laadpas/
  __init__.py  manifest.json  const.py
  auth.py         login and token renewal
  api.py          requests
  models.py       Session, Totals and parsing
  coordinator.py  polling
  history.py      local session copy and statistics
  config_flow.py  entity.py  sensor.py  binary_sensor.py  diagnostics.py
  strings.json  translations/en.json  translations/nl.json
tests/            one test file per module, fixtures/*.json
```

---

### Task 1: Toolchain

**Files:** Create `mise.toml`, `prek.toml`, `pyproject.toml`, `.gitignore`, `custom_components/anwb_laadpas/{__init__.py,manifest.json,const.py}`, `tests/{__init__.py,conftest.py,test_manifest.py}`

**Interfaces:** Produces `const.DOMAIN = "anwb_laadpas"` and the Global Constraints values as constants; test fixture `enable_custom_integrations` active for all tests.

- [ ] **Step 1:** Run `git init -b main`. The hooks need a git repository.
- [ ] **Step 2:** Write `mise.toml`:

```toml
[tools]
python = "3.14"
uv = "0.14.0"
prek = "0.6.2"

[hooks]
postinstall = ["uv sync", "prek install --prepare-hooks"]

[tasks.check]
run = "prek run --all-files"

[tasks.test]
run = "uv run pytest -n auto"
```

- [ ] **Step 3:** Write `prek.toml`:

```toml
[[repos]]
repo = "builtin"
hooks = [
  { id = "trailing-whitespace" },
  { id = "end-of-file-fixer" },
  { id = "check-json" },
  { id = "check-toml" },
  { id = "check-yaml" },
  { id = "check-merge-conflict" },
  { id = "check-added-large-files" },
  { id = "detect-private-key" },
]

[[repos]]
repo = "local"
hooks = [
  { id = "ruff-check", name = "ruff check", language = "system", entry = "uv run --frozen ruff check --fix", types = ["python"] },
  { id = "ruff-format", name = "ruff format", language = "system", entry = "uv run --frozen ruff format", types = ["python"] },
  { id = "ty", name = "ty", language = "system", entry = "uv run --frozen ty check", types = ["python"], pass_filenames = false },
  { id = "uv-lock", name = "uv lock", language = "system", entry = "uv lock --check", files = "^(pyproject\\.toml|uv\\.lock)$", pass_filenames = false },
]
```

- [ ] **Step 4:** Write `pyproject.toml`: `requires-python = ">=3.14.2"`, `[tool.uv] package = false`, dev group `pytest-homeassistant-custom-component==0.13.375`, `ruff==0.17.8`, `ty==1.5.0`. Ruff rules `E,F,I,UP,B,SIM,ASYNC,S,T20,RUF`, with `S101` off in `tests/` and `T20` off in `scripts/`. pytest `asyncio_mode = "auto"`.
- [ ] **Step 5:** Write the manifest (`config_flow: true`, `dependencies: ["recorder"]`, `integration_type: "service"`, `iot_class: "cloud_polling"`, `version: "0.1.0"`) and `test_manifest.py`, which asserts that the domain equals `DOMAIN` and that `requirements == []`.
- [ ] **Step 6:** Put `.venv/`, caches and `probe-output/` in `.gitignore`.
- [ ] **Step 7:** Run `mise trust && mise install`. Expected: `.venv` exists and `.git/hooks/pre-commit` exists. If `prek` is not on the PATH in `postinstall`, use `mise exec -- prek install --prepare-hooks` in that line.
- [ ] **Step 8:** Run `mise run check` and `mise run test`. Expected: both pass. Commit `chore: set up toolchain`.

### Task 2: Login test script (spike)

**Files:** Create `scripts/probe.py`

**Interfaces:** Produces anonymized answers in `probe-output/`, which replace the assumed fixtures in Tasks 3 to 5.

- [ ] **Step 1:** Write one script on aiohttp that does the login from Task 3, step 3. It reads the email with `input()` and the password with `getpass`.
- [ ] **Step 2:** After login, it calls `v1/users/:userId`, then for each profile `v1/sessions?limit=20&profileId=`, the same with `&offset=20`, and `session-statistics?year=<this year>`.
- [ ] **Step 3:** It saves each answer through an allow list. Keys, numbers, booleans, nulls, timestamps, `currency` and `sessionStatus` stay. Each other string becomes `"<str>"`. Identifiers become `id-1`, `id-2` and so on. Tokens are never written.
- [ ] **Step 4:** It prints: login result, whether a refresh works, keys of the list answer, item count per page, and which fields of an `ACTIVE` session are null.
- [ ] **Step 5: STOP.** The user runs `uv run scripts/probe.py` in their own terminal. If the login fails, stop the plan and change the design. If a shape differs from Tasks 3 to 5, change those tasks first.
- [ ] **Step 6:** The user reads `probe-output/` and agrees to use it. Copy the needed parts to `tests/fixtures/`. Commit `test: add recorded API shapes`.

### Task 3: API client

**Files:** Create `auth.py`, `api.py`, `models.py`; test `tests/test_auth.py`, `tests/test_api.py`

**Interfaces:** Produces:

```python
# auth.py
class LaadpasError(Exception): ...
class LaadpasConnectionError(LaadpasError): ...
class InvalidCredentials(LaadpasError): ...
class LoginExpired(LaadpasError): ...
class LoginPageChanged(LaadpasError): ...
class InvalidCode(LaadpasError): ...

@dataclass(frozen=True, slots=True)
class Tokens:
    access_token: str; refresh_token: str; expires_at: float; user_id: str

class LoginFlow:
    def __init__(self, session: ClientSession)
    async def start(self, email: str, password: str) -> Tokens | None   # None: a two-factor code is needed
    async def submit_code(self, code: str) -> Tokens                    # may be repeated after InvalidCode
async def refresh(session: ClientSession, tokens: Tokens) -> Tokens

# models.py
@dataclass(frozen=True, slots=True)
class Session:
    id: str; status: str; start: datetime | None; end: datetime | None
    kwh: float | None; price: float | None; currency: str | None
    address: str | None; city: str | None; operator: str | None
    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Session

@dataclass(frozen=True, slots=True)
class Totals:
    kwh: float; cost: float

# api.py
class LaadpasClient:
    def __init__(self, session: ClientSession, tokens: Tokens, on_tokens: Callable[[Tokens], None])
    async def profile_ids(self) -> list[str]
    async def sessions(self, profile_id: str, *, offset: int = 0) -> list[Session]   # limit=20
    async def all_sessions(self, profile_id: str) -> list[Session]
    async def year_totals(self, profile_id: str, year: int) -> tuple[Totals, dict[int, Totals]]  # year, by month
```

- [ ] **Step 1: Write the failing login tests** with `aioclient_mock`: `test_login_returns_tokens`, `test_wrong_password_raises_invalid_credentials` (the form comes back with 200), `test_page_without_password_field_raises_login_page_changed`, `test_redirect_to_other_host_raises_login_page_changed`, `test_state_mismatch_raises_login_page_changed`, `test_timeout_raises_connection_error`, `test_two_factor_login`, `test_wrong_code_can_be_repeated`, `test_redirect_page_is_followed`. The first asserts `user_id` from the ID token and that the POST contains `EmailAddress`, `Password`, `button=login` and `__RequestVerificationToken`.
- [ ] **Step 2:** Run `uv run pytest tests/test_auth.py`. Expected: FAIL, module not found.
- [ ] **Step 3: Implement `LoginFlow`.** The algorithm:
  1. `GET /connect/authorize` with the constants, `response_type=code`, PKCE S256, random `state`, `acr_values=tenant:<tenant>`, `prompt=login`.
  2. Read all hidden inputs with `html.parser`. Without `EmailAddress` and `Password` inputs, raise `LoginPageChanged`.
  3. `POST` the form to the page address with `allow_redirects=False`.
  4. Follow at most 10 redirects by hand, only to `https://account.deftpower.com`. Stop at `nl.anwb.laadpas:/callback`, compare `state`, and take `code`.
     A page with a `TwoFactorCode` field needs a code: post it with the hidden fields of that form.
     A page without a form, but with a meta refresh or a link to `/connect/authorize/callback` or to the redirect address, counts as a redirect.
  5. `POST /connect/token` with `grant_type=authorization_code`, `code_verifier`, client ID and redirect.
  6. Read `user_id` from the ID token payload. No signature check is needed, because the token comes directly from the server over TLS.
- [ ] **Step 4: Write the failing renewal and request tests:** `test_refresh_invalid_grant_raises_login_expired`, `test_refresh_server_error_raises_connection_error` (status 503), `test_refresh_keeps_old_refresh_token_when_none_returned`, `test_client_refreshes_before_expiry_and_calls_on_tokens`, `test_parallel_requests_refresh_once`, `test_401_refreshes_and_retries_once`, `test_all_sessions_reads_until_short_page` (20 + 5 items give 25 sessions), `test_all_sessions_stops_when_page_repeats`, `test_session_null_values_stay_none`, `test_year_totals_add_ac_dc_and_unknown`.
- [ ] **Step 5: Implement.** Renew 60 seconds before expiry under an `asyncio.Lock`. Session lists are in `result`. Statistics accept an answer with or without a `result` wrapper; a year is the sum of `ac`, `dc` and `unknown`, with `totalKwh` and `totalCostsInclVat`. Cost counts only when `currency == "EUR"`. A missing block counts as 0.
- [ ] **Step 6:** Run `uv run pytest tests/test_auth.py tests/test_api.py`. Expected: PASS. Commit `feat: add API client`.

### Task 4: Setup, coordinator and entities

**Files:** Create `config_flow.py`, `coordinator.py`, `entity.py`, `sensor.py`, `binary_sensor.py`, `diagnostics.py`, `strings.json`, `translations/{en,nl}.json`; modify `__init__.py`; test `tests/test_{config_flow,coordinator,sensor,diagnostics}.py`

**Interfaces:** Consumes Task 3. Produces:

```python
type LaadpasConfigEntry = ConfigEntry[LaadpasCoordinator]

@dataclass(frozen=True, slots=True)
class ProfileData:
    active: Session | None; last: Session | None; month: Totals; year: Totals
    recent: list[Session]

class LaadpasCoordinator(DataUpdateCoordinator[dict[str, ProfileData]])  # key: profile ID
    client: LaadpasClient
```

- [ ] **Step 1: Write the failing setup tests:** `test_user_flow_creates_entry` (unique ID is `user_id`; `"password" not in entry.data`), `test_errors` for `invalid_auth`, `cannot_connect` and `login_page_changed`, `test_two_factor_step`, `test_wrong_code_shows_error_and_can_be_repeated`, `test_same_account_twice_aborts`, `test_reauth_updates_tokens`, `test_reauth_with_other_account_aborts`.
- [ ] **Step 2: Implement `config_flow.py`.** Login uses `async_create_clientsession` with its own cookie jar. The entry stores the four `Tokens` fields, and the email address as title.
- [ ] **Step 3: Write the failing coordinator tests:** `test_interval_is_2_minutes_while_active_and_15_otherwise`, `test_login_expired_starts_reauth`, `test_connection_error_does_not_start_reauth`, `test_new_refresh_token_is_saved_in_entry`, `test_last_session_is_newest_completed` (statuses `COMPLETED` and `COMPLETED_MANUALLY`).
- [ ] **Step 4: Implement `coordinator.py` and `__init__.py`.** `LoginExpired` becomes `ConfigEntryAuthFailed`. Other `LaadpasError` types become `UpdateFailed`. Month and year use the Home Assistant time zone.
- [ ] **Step 5: Write the failing entity tests:** `test_active_session_values`, `test_active_session_without_kwh_and_price_is_unknown`, `test_no_active_session_is_unknown_and_charging_off`, `test_totals`, `test_diagnostics_has_no_token_id_name_or_address`.
- [ ] **Step 6: Implement the entities** from the spec table, one device per profile. Unique IDs are `<profile_id>_<key>`. Keys: `charging`, `current_{energy,cost,start,location}`, `last_{energy,cost,end,location}`, `month_{energy,cost}`, `year_{energy,cost}`. Energy uses device class `energy` in kWh. Cost uses `monetary` in EUR. Month and year totals have state class `total` with `last_reset` at the start of the period. Session values have no state class, because the imported statistics already hold the history.
- [ ] **Step 7:** Run `mise run test` and `mise run check`. Expected: both pass. Commit `feat: add setup and sensors`.

### Task 5: History

**Files:** Create `history.py`; modify `coordinator.py`, `__init__.py`; test `tests/test_history.py`

**Interfaces:** Consumes `Session`, `LaadpasClient.all_sessions`, `ProfileData.recent`. Produces:

```python
@dataclass(frozen=True, slots=True)
class HourPoint:
    start: datetime; kwh: float; kwh_sum: float; cost: float; cost_sum: float

def hourly_points(sessions: Iterable[Session]) -> list[HourPoint]

class SessionHistory:
    def __init__(self, hass: HomeAssistant, profile_id: str)
    async def async_load(self) -> None
    async def async_merge(self, sessions: Iterable[Session]) -> bool   # True if something changed
    def async_publish(self) -> None
```

- [ ] **Step 1: Write the failing tests:** `test_two_sessions_in_one_hour_are_added`, `test_sums_increase_in_time_order` (input in reverse order), `test_invalid_active_and_endless_sessions_are_skipped`, `test_other_currency_counts_energy_only`, `test_session_across_clock_change_counts_once_in_utc_end_hour`, `test_corrected_price_changes_later_sums`, `test_session_that_becomes_invalid_disappears`, `test_failed_history_read_keeps_existing_statistics`, `test_unchanged_sessions_do_not_publish`.
- [ ] **Step 2: Implement `hourly_points` and `SessionHistory`.** The local copy is a Home Assistant `Store` per profile. It holds only ID, end, kWh, price, currency and status. A merge replaces sessions by ID and never deletes one that the server no longer returns.
- [ ] **Step 3: Implement `async_publish`.** Statistic IDs are `anwb_laadpas:<profile_id with non-alphanumerics as _, lower case>_energy` and `_cost`. Clear both IDs through the recorder instance, then call `async_add_external_statistics`. The recorder runs both in order. Never clear when there are no points. Read the `StatisticMetaData` fields from the installed Home Assistant version.
- [ ] **Step 4: Connect it.** After setup and then every 24 hours, a background task runs `all_sessions`, merges and publishes. It must not delay the start. Each normal poll merges `ProfileData.recent` and publishes only after a change. Removing the entry removes the local copy and keeps the statistics.
- [ ] **Step 5:** Run `mise run test` and `mise run check`. Expected: both pass. Commit `feat: import session history`.

### Task 6: Documentation and live check

**Files:** Create `README.md`, `hacs.json`

- [ ] **Step 1:** Write the README: purpose, installation as a HACS custom repository, setup, entity list, statistics graph example, development with `mise install`. State that the API is private and can stop without notice, and that the project is not from ANWB or Deftpower.
- [ ] **Step 2:** Write `hacs.json` with the name and `"homeassistant": "2026.10.0"`.
- [ ] **Step 3:** The user installs the integration in Home Assistant and signs in. Compare the last session, the month total and three history entries with the ANWB app. Look for errors in the log.
- [ ] **Step 4:** Commit `docs: add readme`.

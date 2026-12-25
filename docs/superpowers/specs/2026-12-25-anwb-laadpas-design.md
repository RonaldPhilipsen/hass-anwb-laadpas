# ANWB Laadpas integration for Home Assistant: design

Status: approved on 2026-12-25.

## Purpose

The integration shows charging sessions from the ANWB Laadpas (a charge card for electric cars) in Home Assistant. The user wants to see the current session, the costs, and the history of costs and usage.

## Goals

- Show the current session while the car charges.
- Show the last session and the totals for this month and this year.
- Import all past sessions into the long-term statistics, so that graphs also cover the time before the installation.

## Not included

- The integration does not start or stop sessions. It only reads data.
- It does not show charger locations, prices on a map, invoices, or home charger controls.
- It never stores or logs the password. It never writes tokens or addresses to the log.

## Approaches

1. **Email and password form (chosen).** Home Assistant signs in on the Deftpower login page and keeps only the tokens. It is easy to repeat. It breaks if the login page changes or adds a captcha.
2. **Browser login with a pasted address.** Home Assistant never sees the password. The user must copy an address from the developer tools of the browser at each login.

The normal Home Assistant login flow does not work, because the login server returns only to the address of the ANWB app.

## What the app code shows

These facts come from ANWB Laadpas 2.5.1 for Android. A login with a real account confirmed them on 2026-12-25, except for the content of a running session.

- API base: `https://api.deftpower.com/app-backend/`
- Login server: `https://account.deftpower.com`, OpenID Connect authorization code flow with PKCE.
- Scopes: `openid app-backend offline_access`. Redirect: `nl.anwb.laadpas:/callback`.
- Each API request needs a bearer token, the app's fixed `Ocp-Apim-Subscription-Key`, `Accept-Language`, `X-App-Version`, and `X-App-Platform`.
- The `user_id` claim in the ID token identifies the user. `GET v1/users/:userId` returns `profileIds`.

| Request | Use |
|---|---|
| `GET v1/sessions?limit&offset&profileId` | Session list, newest data and history |
| `GET v1/users/:userId/profiles/:profileId/session-statistics?year&month` | Totals per year, month and day, split by AC and DC |

Session fields used: `id`, `sessionStatus`, `sessionStartDateTime`, `sessionEndDateTime`, `kWh`, `priceInclVat`, `currency`, `address`, `city`, `operator`, `isValidatedWithMspCdr`. The last field shows that the final billing record confirmed the session.

Status values: `ACTIVE`, `PENDING`, `RESERVATION`, `COMPLETED`, `COMPLETED_MANUALLY`, `INVALID`.

## What the user sees

Setup asks for an email address and a password. If the account uses two-factor login, a second step asks for the code. The token renewal does not need a code. One entry is one ANWB account. Each profile in the account becomes one device.

| Entity | Value |
|---|---|
| Charging (binary sensor) | On during an active session |
| Current session energy | kWh, or unknown if the API sends no value yet |
| Current session cost | EUR including VAT, or unknown |
| Current session start | Time |
| Current session location | Address, with operator as an attribute |
| Last session energy, cost, end, location | The most recent completed session |
| Energy this month, cost this month | Totals from the statistics request |
| Energy this year, cost this year | Totals from the statistics request |

The integration also adds two long-term statistics per profile: energy and cost. The user can show them in a statistics graph card or in the Energy dashboard.

## Behavior

- **Updates:** every 15 minutes, and every 2 minutes during an active session.
- **History:** the first run reads all session pages. Each session counts in the hour in which it ended, because the API gives one total per session.
- **Corrections:** prices can change after a session ends. Once a day, the integration reads all sessions again and rebuilds the statistics.
- **Currency:** cost values contain EUR sessions only. Energy values contain all sessions.
- **Invalid sessions:** sessions with status `INVALID` do not count.
- **Expired login:** if the token renewal fails because the login is no longer valid, Home Assistant asks the user to sign in again. A network error does not cause a new login request.
- **Changed login page:** if the login form is not recognized, setup shows a separate message, not "wrong password".
- **Diagnostics:** the download removes tokens, identifiers, names and addresses.

## How it is built

- A custom integration, `anwb_laadpas`, for installation through HACS. Texts are in English and Dutch.
- An API client without Home Assistant code (login, token renewal, requests), so that tests can run it alone.
- One update coordinator per account, and a separate module for the statistics import.
- The integration keeps a small local copy of each session (end time, kWh, price, status). The history graphs survive if ANWB removes old sessions.
- Tests use recorded answers with personal details removed. No test contacts the live service.

## Toolchain

- mise installs Python, uv and prek. Its `postinstall` step installs the Python packages and the prek git hooks.
- uv manages the Python packages and the lock file.
- ruff formats and lints the code. ty checks the types.
- prek runs the hooks from `prek.toml`.

## First step: test the unknowns

The first task in the plan is a throwaway script that the user runs in a terminal. It asks for the password without showing it, signs in, and saves a few answers with personal details removed. It answers these questions:

1. Does the login work outside the app?
2. How does the session list wrap its results and signal the last page?
3. Does a running session contain energy and cost?

If the login does not work, the work stops and this design changes. If a running session has no energy or cost, those two sensors stay unknown until the session ends.

## Risk

This is a private API. ANWB or Deftpower can change or block it without notice, and the README states this.

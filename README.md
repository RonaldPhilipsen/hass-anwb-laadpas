# ANWB Laadpas for Home Assistant

This integration shows the charging sessions of your ANWB Laadpas (a charge card for electric cars) in Home Assistant. You see the current session, the costs, and the history of costs and usage.

The integration only reads data. It cannot start or stop a session.

This project is not from ANWB or Deftpower, the company behind the app. It uses the private API of the ANWB Laadpas app. ANWB or Deftpower can change or block this API without notice.

## Installation

You need Home Assistant 2026.10 or later.

1. Open HACS in Home Assistant.
2. Open the menu with the three dots, and select **Custom repositories**.
3. Enter `https://github.com/RonaldPhilipsen/hass-anwb-laadpas` as the repository.
4. Select **Integration** as the type, and select **Add**.
5. Search for "ANWB Laadpas" in HACS, and select **Download**.
6. Restart Home Assistant.

HACS can only install from GitHub, so it uses the GitHub mirror of this project. The project itself is on [git.rphilipsen.nl](https://git.rphilipsen.nl/ronald245/hass-anwb-laadpas).

Without HACS, copy the folder `custom_components/anwb_laadpas` to the `custom_components` folder of your Home Assistant configuration. Then restart Home Assistant.

## Setup

1. Go to **Settings > Devices & services** and select **Add integration**.
2. Search for "ANWB Laadpas".
3. Enter the email address and password of the ANWB Laadpas app.
4. If your account uses two-factor login, enter the code.

Home Assistant does not save your password. It saves a login token and renews it. If the token expires, Home Assistant asks you to sign in again.

## Entities

| Entity | Value |
|---|---|
| Charging | On during an active session |
| Current session energy, cost, start, location | The active session, or unknown |
| Last session energy, cost, end, location | The most recent completed session |
| Energy this month, Cost this month | Totals of this month |
| Energy this year, Cost this year | Totals of this year |

Costs are in euros and include VAT. A session in another currency adds energy, but no cost.

The integration asks for new data every 15 minutes, and every 2 minutes during a session.

## Graphs of the history

The integration imports all your past sessions into the long-term statistics of Home Assistant. It creates two statistics: "ANWB Laadpas energy" and "ANWB Laadpas cost". To show them, add a **Statistics graph** card, select one of them, and choose "Change" as the value.

A session counts in the hour in which it ended, because the service gives one total per session. The integration reads the complete history again every day, because a price can change after a session.

If you remove the integration, the statistics stay. You can delete them in **Developer tools > Statistics**.

## Problems

Open the integration page and download the diagnostics. The file contains times, energy and prices of recent sessions. It does not contain your name, addresses, identifiers or login tokens.

## Development

Install [mise](https://mise.jdx.dev), then run these commands in the repository:

```sh
mise trust
mise install      # Python, uv, prek, packages and git hooks
mise run test     # tests
mise run check    # ruff, ty and the other hooks
```

The script `scripts/probe.py` tests the login and saves anonymized answers of the service in `probe-output`. Start it with `uv run scripts/probe.py`.

## Release

The `Release` workflow on Forgejo makes the versions after each merge to `main`. The program semVersie reads the title of the pull request. If the title has no type, it reads the commit messages. `fix:` gives a patch version, `feat:` gives a minor version, and `!` (a breaking change) gives a major version.

The workflow writes the version in `manifest.json`, and commits and tags that change. The manifest on `main` always has the version `0.0.0`. Then the workflow creates the release on Forgejo, with the file `anwb_laadpas.zip` for HACS. The push mirror copies the tag to GitHub, but not the release. The workflow copies the release with the secret `GH_RELEASE_TOKEN`. This is a fine-grained GitHub token for the mirror, with read and write access to "Contents".

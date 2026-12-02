# CyShock

A Cynthia plugin for PiShock, using PiShock's
current HTTP discovery API and WebSocket v2 broker. It does not use the legacy
`pishock` Python package.

## Installation

Requires Cynthia 2.0.2 or later and Python 3.11. Add it to Cynthia's `plugins.toml`
to load it once published:

```toml
plugins = ["serenagrace/cyshock"]
```

Shorthand requires Cynthia 2.0.3 or later. Merge entries into your existing
`plugins` array. Older hosts require explicitly named `[[plugins]]`
entries with full GitHub URLs.

Install and restart Cynthia as the non-root owner of its virtual environment.
For local development, install Cynthia first, then run
`env/bin/python -m pip install -e ".[dev]"` in this checkout.

## Configuration

Set the PiShock account username in Cynthia's `config.yaml`:

```yaml
cyshock:
  username: "your-pishock-username"
```

The existing `pishock_username` setting is also accepted. Put the credentials
in **Cynthia's working-directory `.env`**, never in configuration, the drive,
Discord commands, or Git:

```dotenv
PISHOCK_API_KEY=your-api-key
PISHOCK_SHARE_CODE=your-share-code
```

Use an API key generated after **2024-10-15**, as required by the WebSocket API.
The share code must already be accessible to that PiShock account and permit
desired operations. Paused shares and operations outside the share's
permissions or intensity limit are rejected.

## Commands

All commands are restricted to the configured bot owner in DMs.

| Command | Behavior |
| --- | --- |
| `/pishock enable` | Validate credentials and the share without activating the device. |
| `/pishock disable` | Disable future requests. |
| `/pishock status` | Show local enabled/busy state without contacting PiShock. |
| `/pishock beep duration:1` | Request a finite beep; duration defaults to 1 second. |
| `/pishock buzz duration:1 intensity:10` | Request a finite vibration; intensity defaults to 10. |
| `/pishock shock duration:0.3 intensity:10` | Request a finite shock; intensity defaults to 10. |

CyShock starts **disabled** on every bot restart or application reload. Enable
is a session-only switch; it is not saved. Durations are restricted to
0.1-5 seconds and vibration intensity to 1-100, additionally limited by the
share's permissions. Each action opens a short-lived connection; no background
worker, automatic activation, continuous command, or automatic retry is used.
The application serializes requests and rejects concurrent commands rather
than queuing device activations. Disable cannot interrupt an in-flight request.

An accepted request means the broker acknowledged publication, not that the
device physically responded. If delivery fails or is unconfirmed, CyShock
disables itself. Check the device before enabling and trying again: a failed
acknowledgment does not prove that the action did not occur.

Reference: [PiShock API documentation](https://docs.pishock.com/pishock/api-documentation/pishock-api-documentation.html)
and [WebSocket v2 documentation](https://docs.pishock.com/pishock/api-documentation/websocket-api-documentation.html).

## Development

Install the development tools in a Python 3.11 environment with Cynthia installed:

```bash
python3.11 -m venv env
env/bin/python -m pip install -e ".[dev]"
env/bin/pre-commit install --install-hooks
env/bin/isort --check-only .
env/bin/black --check --target-version py311 .
env/bin/python -m pytest
```

The installed hooks check formatting on commits and pushes. Activate `env`
before running `bin/black.sh` to format the project.

Tests use local HTTP/WebSocket fixtures and mocked commands only; they do not
contact PiShock or activate a device. CI uses the `CYNTHIA_RELEASE_TAG` repository
variable to select the published Cynthia release.

Licensed under GPL-3.0-or-later; see [LICENSE](LICENSE).

import asyncio
from unittest.mock import AsyncMock, Mock

import aiohttp
import pytest
from aiohttp import web

from cyshock import api
from cyshock.api import PiShockClient, PiShockError


def target(**changes):
    return {
        "shareCode": "example-share",
        "clientId": 10,
        "shockerId": 20,
        "isPaused": False,
        "canBeep": True,
        "canVibrate": True,
        "canShock": True,
        "maxIntensity": 40,
        "maxDuration": 5,
    } | changes


def shared_target(**changes):
    record = target()
    record["id"] = record.pop("shockerId")
    record["paused"] = record.pop("isPaused")
    record["sharePaused"] = False
    return record | changes


def resolved_client(**changes):
    client = PiShockClient("example-user", "example-key", "example-share")
    client._user_id = 30
    client._target = target(**changes)
    return client


@pytest.mark.parametrize("capitalized_fields", [False, True])
@pytest.mark.parametrize("claim_status", [204, 410])
def test_current_api_resolves_share_and_publishes_supported_actions(
    monkeypatch, capitalized_fields, claim_status
):
    requests, commands = [], []

    async def account(request):
        requests.append(request.path)
        assert not request.query
        assert request.headers["X-PiShock-Api-Key"] == "example-key"
        return web.json_response({"UserId": 30, "Username": "example-user"})

    async def claim(request):
        requests.append(request.path)
        assert request.headers["X-PiShock-Api-Key"] == "example-key"
        assert not request.query
        assert await request.json() == {"Shares": ["example-share"]}
        return web.Response(status=claim_status)

    async def devices(request):
        requests.append(request.path)
        assert request.headers["X-PiShock-Api-Key"] == "example-key"
        assert not request.query
        records = [shared_target(shareCode="other"), shared_target(maxIntensity=25)]
        if capitalized_fields:
            records = [
                {key[:1].upper() + key[1:]: value for key, value in record.items()}
                for record in records
            ]
        return web.json_response(records)

    async def broker(request):
        assert dict(request.query) == {
            "Username": "example-user",
            "ApiKey": "example-key",
        }
        assert request.headers["X-PiShock-Api-Key"] == "example-key"
        websocket = web.WebSocketResponse()
        await websocket.prepare(request)
        commands.append(await websocket.receive_json())
        await websocket.send_json({"IsError": False, "Message": "Publish successful."})
        await websocket.close()
        return websocket

    async def run():
        app = web.Application()
        app.router.add_get("/Account", account)
        app.router.add_put("/Share", claim)
        app.router.add_get("/Share/GetShared", devices)
        app.router.add_get("/v2", broker)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        monkeypatch.setattr(api, "AUTH_URL", f"{base}/Account")
        monkeypatch.setattr(api, "API_URL", base)
        monkeypatch.setattr(api, "BROKER_URL", f"ws://127.0.0.1:{port}/v2")
        try:
            client = PiShockClient("example-user", "example-key", "example-share")
            await client.resolve()
            assert commands == []
            await client.beep(duration=0.1)
            await client.beep(duration=1, volume=60)
            await client.buzz(duration=1.5, intensity=100)
            await client.shock(duration=0.3, intensity=25)
        finally:
            await runner.cleanup()

    asyncio.run(run())
    assert len(requests) == 3
    assert len(commands) == 5
    for command, (mode, intensity, duration) in zip(
        commands,
        [
            ("b", 100, 100),
            ("b", 60, 1000),
            ("v", 100, 1500),
            ("v", 40, 1000),
            ("s", 25, 300),
        ],
    ):
        warning = mode == "v" and intensity == 40
        assert command == {
            "Operation": "PUBLISH",
            "PublishCommands": [
                {
                    "Target": "c10-sops-example-share",
                    "Body": {
                        "id": 20,
                        "m": mode,
                        "i": intensity,
                        "d": duration,
                        "r": True,
                        "l": {
                            "u": 30,
                            "ty": "sc",
                            "w": warning,
                            "h": False,
                            "o": "CyShock",
                        },
                    },
                }
            ],
        }


@pytest.mark.parametrize(
    "account",
    [
        {"UserId": 30, "Username": "different-user"},
        {"UserId": 30},
        {"UserId": 30, "Username": None},
        {"UserId": 0, "Username": "example-user"},
        {"UserID": 30, "Username": "example-user"},
    ],
)
def test_invalid_or_mismatched_account_stops_before_device_discovery(
    monkeypatch, account
):
    client = resolved_client()
    lookup = AsyncMock(return_value=account)
    monkeypatch.setattr(client, "_get", lookup)
    with pytest.raises(PiShockError) as error:
        asyncio.run(client.resolve())
    assert client._target is None
    assert lookup.await_count == 1
    assert "example-key" not in str(error.value)
    assert "different-user" not in str(error.value)


@pytest.mark.parametrize(
    "records",
    [
        [shared_target(shareCode="different-share")],
        [shared_target(), shared_target()],
    ],
)
def test_discovery_does_not_select_an_unmatched_or_ambiguous_share(
    monkeypatch, records
):
    client = resolved_client()
    lookup = AsyncMock(
        side_effect=[
            {"UserId": 30, "Username": "example-user"},
            records,
        ]
    )
    monkeypatch.setattr(client, "_get", lookup)
    claim = AsyncMock()
    monkeypatch.setattr(client, "_claim_share", claim)
    with pytest.raises(PiShockError, match="match exactly one"):
        asyncio.run(client.resolve())
    assert client._target is None
    assert lookup.await_count == 2
    claim.assert_awaited_once()


@pytest.mark.parametrize("status", [401, 403, 404])
def test_share_registration_rejection_is_sanitized(status):
    response = AsyncMock()
    response.status = status
    response.__aenter__.return_value = response
    session = Mock()
    session.put.return_value = response
    with pytest.raises(PiShockError, match="register") as error:
        asyncio.run(resolved_client()._claim_share(session))
    assert "example-key" not in str(error.value)
    assert "example-share" not in str(error.value)
    response.json.assert_not_awaited()


@pytest.mark.parametrize(
    "changes",
    [
        {"paused": True},
        {"sharePaused": True},
        {"canBeep": False, "canVibrate": False},
    ],
)
def test_registered_share_still_requires_unpaused_permitted_device(
    monkeypatch, changes
):
    client = resolved_client()
    monkeypatch.setattr(
        client,
        "_get",
        AsyncMock(
            side_effect=[
                {"UserId": 30, "Username": "example-user"},
                [shared_target(**changes)],
            ]
        ),
    )
    monkeypatch.setattr(client, "_claim_share", AsyncMock())
    with pytest.raises(PiShockError):
        asyncio.run(client.resolve())
    assert client._target is None


@pytest.mark.parametrize(
    ("mode", "duration", "intensity", "changes"),
    [
        ("e", 1, 10, {}),
        ("v", 0, 10, {}),
        ("v", 6, 10, {}),
        ("v", float("nan"), 10, {}),
        ("v", 1, True, {}),
        ("v", 1, 0, {}),
        ("v", 1, 101, {}),
        ("s", 1, 41, {}),
        ("s", 1, 10, {"maxIntensity": None}),
        ("b", 1, 0, {}),
        ("b", 1, 101, {}),
        ("b", 1, True, {}),
        ("v", 2, 10, {"maxDuration": 1}),
        ("b", 2, 100, {"maxDuration": 1}),
        ("b", 1, 100, {"canBeep": False}),
        ("v", 1, 10, {"canVibrate": False}),
        ("s", 1, 10, {"canShock": False}),
        ("v", 1, 10, {"isPaused": True}),
    ],
)
def test_invalid_or_disallowed_actions_never_open_a_connection(
    monkeypatch, mode, duration, intensity, changes
):
    session = AsyncMock(side_effect=AssertionError("Must not contact PiShock"))
    monkeypatch.setattr(api.aiohttp, "ClientSession", session)
    with pytest.raises(PiShockError):
        asyncio.run(resolved_client(**changes)._publish(mode, duration, intensity))
    session.assert_not_called()


def test_unresolved_client_cannot_activate_a_device(monkeypatch):
    session = AsyncMock(side_effect=AssertionError("Must not contact PiShock"))
    monkeypatch.setattr(api.aiohttp, "ClientSession", session)
    client = PiShockClient("example-user", "example-key", "example-share")
    with pytest.raises(PiShockError, match="Enable"):
        asyncio.run(client.beep())
    session.assert_not_called()


def test_lookup_failure_does_not_expose_credentials_or_retry(monkeypatch):
    session = AsyncMock()
    session.__aenter__.side_effect = aiohttp.ClientError(
        "https://example.invalid/?Token=example-key"
    )
    factory = lambda: session
    monkeypatch.setattr(api.aiohttp, "ClientSession", factory)
    client = PiShockClient("example-user", "example-key", "example-share")
    with pytest.raises(PiShockError) as error:
        asyncio.run(client.resolve())
    assert "example-key" not in str(error.value)
    assert client._target is None
    assert session.__aenter__.await_count == 1


@pytest.mark.parametrize(
    "reply",
    [
        {"IsError": True, "Message": "example-key"},
        {"IsError": False, "Message": "PONG"},
    ],
)
def test_unconfirmed_delivery_is_not_reported_as_success_or_retried(monkeypatch, reply):
    session = AsyncMock()
    websocket = AsyncMock()
    websocket.receive_json.return_value = reply
    session.ws_connect = lambda *args, **kwargs: websocket
    session.__aenter__.return_value = session
    websocket.__aenter__.return_value = websocket
    monkeypatch.setattr(api.aiohttp, "ClientSession", lambda: session)
    with pytest.raises(PiShockError, match="not confirm") as error:
        asyncio.run(resolved_client().beep())
    assert "example-key" not in str(error.value)
    assert websocket.send_json.await_count == 1


def test_delivery_timeout_does_not_expose_credentials_or_retry(monkeypatch):
    session = AsyncMock()
    websocket = AsyncMock()
    websocket.receive_json.side_effect = TimeoutError(
        "wss://example.invalid/?ApiKey=example-key"
    )
    session.ws_connect = lambda *args, **kwargs: websocket
    session.__aenter__.return_value = session
    websocket.__aenter__.return_value = websocket
    monkeypatch.setattr(api.aiohttp, "ClientSession", lambda: session)
    with pytest.raises(PiShockError, match="could not be confirmed") as error:
        asyncio.run(resolved_client().buzz())
    assert "example-key" not in str(error.value)
    assert websocket.send_json.await_count == 1

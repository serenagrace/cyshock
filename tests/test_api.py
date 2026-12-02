import asyncio
from unittest.mock import AsyncMock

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
        "maxIntensity": 25,
    } | changes


def resolved_client(**changes):
    client = PiShockClient("example-user", "example-key", "example-share")
    client._user_id = 30
    client._target = target(**changes)
    return client


def test_current_api_resolves_share_and_only_publishes_beep_and_vibration(monkeypatch):
    requests, commands = [], []

    async def account(request):
        requests.append(request.path)
        assert dict(request.query) == {
            "username": "example-user",
            "apikey": "example-key",
        }
        return web.json_response({"UserID": 30})

    async def shares(request):
        requests.append(request.path)
        assert dict(request.query) == {
            "UserId": "30",
            "Token": "example-key",
            "api": "true",
        }
        return web.json_response({"owner": [40, 41]})

    async def devices(request):
        requests.append(request.path)
        assert request.query.getall("shareIds") == ["40", "41"]
        assert request.query["api"] == "true"
        assert request.query["Token"] == "example-key"
        return web.json_response({"owner": [target(shareCode="other"), target()]})

    async def broker(request):
        assert dict(request.query) == {
            "Username": "example-user",
            "ApiKey": "example-key",
        }
        websocket = web.WebSocketResponse()
        await websocket.prepare(request)
        commands.append(await websocket.receive_json())
        await websocket.send_json({"IsError": False, "Message": "Publish successful."})
        await websocket.close()
        return websocket

    async def run():
        app = web.Application()
        app.router.add_get("/account", account)
        app.router.add_get("/PiShock/GetShareCodesByOwner", shares)
        app.router.add_get("/PiShock/GetShockersByShareIds", devices)
        app.router.add_get("/v2", broker)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        monkeypatch.setattr(api, "AUTH_URL", f"{base}/account")
        monkeypatch.setattr(api, "API_URL", f"{base}/PiShock")
        monkeypatch.setattr(api, "BROKER_URL", f"ws://127.0.0.1:{port}/v2")
        try:
            client = PiShockClient("example-user", "example-key", "example-share")
            await client.resolve()
            assert commands == []
            await client.beep(duration=0.1)
            await client.buzz(duration=1.5, intensity=20)
        finally:
            await runner.cleanup()

    asyncio.run(run())
    assert len(requests) == 3
    assert len(commands) == 2
    for command, (mode, intensity, duration) in zip(
        commands, [("b", 0, 100), ("v", 20, 1500)]
    ):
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
                            "w": False,
                            "h": False,
                            "o": "CyShock",
                        },
                    },
                }
            ],
        }


@pytest.mark.parametrize(
    ("mode", "duration", "intensity", "changes"),
    [
        ("s", 1, 10, {}),
        ("e", 1, 10, {}),
        ("v", 0, 10, {}),
        ("v", 6, 10, {}),
        ("v", float("nan"), 10, {}),
        ("v", 1, True, {}),
        ("v", 1, 26, {}),
        ("b", 1, 0, {"canBeep": False}),
        ("v", 1, 10, {"canVibrate": False}),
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

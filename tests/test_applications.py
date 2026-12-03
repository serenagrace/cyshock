import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from cynthia.plugins import Plugin, PluginManager, read_manifest
from cynthia.utils.config import Config
from discord import app_commands
from host_support import cynthia_host

from cyshock import applications
from cyshock.api import PiShockError
from cyshock.applications import CyShockCommands


def test_enable_uses_real_host_config_without_device_actions(cynthia_host, monkeypatch):
    async def run():
        api = SimpleNamespace(
            resolve=AsyncMock(), beep=AsyncMock(), buzz=AsyncMock(), shock=AsyncMock()
        )
        factory = Mock(return_value=api)
        monkeypatch.setattr(applications, "PiShockClient", factory)
        async with cynthia_host({"cyshock": {"username": "example-user"}}) as bot:
            bot.env.PISHOCK_API_KEY = "example-key"
            bot.env.PISHOCK_SHARE_CODE = "example-share"
            interaction = SimpleNamespace(
                client=bot,
                response=SimpleNamespace(defer=AsyncMock()),
                followup=SimpleNamespace(send=AsyncMock()),
            )
            commands = CyShockCommands()
            await commands.enable.callback(commands, interaction)
            factory.assert_called_once_with(
                "example-user", "example-key", "example-share"
            )
            api.resolve.assert_awaited_once()
            api.beep.assert_not_awaited()
            api.buzz.assert_not_awaited()
            api.shock.assert_not_awaited()

    asyncio.run(run())


def interaction():
    return SimpleNamespace(
        user=SimpleNamespace(id=42, name="example-discord-user"),
        client=SimpleNamespace(
            owner="42",
            perms_check=Mock(return_value=True),
            config=Config({"cyshock": {"username": "example-user"}}),
            env={
                "PISHOCK_API_KEY": "example-key",
                "PISHOCK_SHARE_CODE": "example-share",
            },
        ),
        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )


def test_permitted_commands_enable_without_activation_and_disable(monkeypatch):
    client = SimpleNamespace(
        resolve=AsyncMock(), beep=AsyncMock(), buzz=AsyncMock(), shock=AsyncMock()
    )
    factory = Mock(return_value=client)
    monkeypatch.setattr(applications, "PiShockClient", factory)

    async def run():
        commands = CyShockCommands()
        itx = interaction()
        assert await commands.interaction_check(itx)
        itx.client.perms_check.assert_called_once_with(itx, perm="cyshock")
        itx.user.id = 7
        assert await commands.interaction_check(itx)
        itx.client.perms_check.return_value = False
        with pytest.raises(app_commands.CheckFailure, match="cyshock"):
            await commands.interaction_check(itx)
        itx.client.perms_check.return_value = True
        itx.user.id = 42
        with pytest.raises(app_commands.CheckFailure, match="enable"):
            await commands.beep.callback(commands, itx)
        await commands.enable.callback(commands, itx)
        client.resolve.assert_awaited_once()
        client.beep.assert_not_awaited()
        client.buzz.assert_not_awaited()
        await commands.beep.callback(commands, itx, duration=0.5, volume=60)
        client.beep.assert_awaited_once_with(
            duration=0.5, volume=60, user="example-discord-user"
        )
        await commands.buzz.callback(commands, itx, duration=1, intensity=10)
        client.buzz.assert_awaited_once_with(
            duration=1, intensity=10, user="example-discord-user"
        )
        await commands.shock.callback(commands, itx, duration=0.3, intensity=20)
        client.shock.assert_awaited_once_with(
            duration=0.3, intensity=20, user="example-discord-user"
        )
        await commands.disable.callback(commands, itx)
        with pytest.raises(app_commands.CheckFailure, match="enable"):
            await commands.buzz.callback(commands, itx)
        assert {cmd.name for cmd in commands.commands} == {
            "enable",
            "disable",
            "status",
            "beep",
            "buzz",
            "shock",
        }

    asyncio.run(run())
    factory.assert_called_once_with("example-user", "example-key", "example-share")


def test_failed_or_concurrent_operations_do_not_queue_and_fail_disabled():
    async def run():
        commands = CyShockCommands()
        client = SimpleNamespace(
            beep=AsyncMock(side_effect=PiShockError("Not confirmed."))
        )
        commands._api = client
        itx = interaction()
        async with commands._lock:
            with pytest.raises(app_commands.CheckFailure, match="in progress"):
                await commands.beep.callback(commands, itx)
        client.beep.assert_not_awaited()
        with pytest.raises(app_commands.CheckFailure, match="now disabled"):
            await commands.beep.callback(commands, itx)
        assert commands._api is None
        with pytest.raises(app_commands.CheckFailure, match="enable"):
            await commands.beep.callback(commands, itx)
        client.beep.assert_awaited_once_with(
            duration=1.0, volume=100, user="example-discord-user"
        )
        itx.followup.send.assert_not_awaited()

    asyncio.run(run())


def test_failed_enable_does_not_keep_previously_enabled_access(monkeypatch):
    client = SimpleNamespace(
        resolve=AsyncMock(side_effect=PiShockError("Access denied.")),
        beep=AsyncMock(),
        buzz=AsyncMock(),
    )
    monkeypatch.setattr(applications, "PiShockClient", Mock(return_value=client))

    async def run():
        commands = CyShockCommands()
        commands._api = object()
        with pytest.raises(app_commands.CheckFailure, match="Access denied"):
            await commands.enable.callback(commands, interaction())
        assert commands._api is None
        client.beep.assert_not_awaited()
        client.buzz.assert_not_awaited()

    asyncio.run(run())


def test_manifest_registers_settings_and_redacts_secrets():
    plugin = read_manifest(
        Path(__file__).parents[1],
        Plugin("cyshock", "https://github.com/serenagrace/cyshock"),
    )
    manager = PluginManager()
    manager.active["cyshock"] = plugin
    config = Config(
        {"pishock_username": "example-user"}, registry=manager.settings_registry()
    )
    assert config.get("cyshock.username") == "example-user"
    assert set(plugin.sensitive_environment) == {
        "PISHOCK_API_KEY",
        "PISHOCK_SHARE_CODE",
    }

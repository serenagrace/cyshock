"""Permission-checked, on-demand PiShock commands."""

import asyncio

import discord
from cynthia.utils.auth import PermGroup
from cynthia.utils.embeds import make_embed
from discord import app_commands

from .api import PiShockClient, PiShockError


class CyShockCommands(PermGroup):
    def __init__(self):
        super().__init__(
            name="cyshock", description="PiShock control.", permission="cyshock"
        )
        self._api = None
        self._lock = asyncio.Lock()

    def check_busy(self):
        if self._lock.locked():
            raise app_commands.CheckFailure("Another PiShock request is in progress.")

    @app_commands.command(
        name="enable", description="Register and enable PiShock access."
    )
    async def enable(self, interaction: discord.Interaction):
        self.check_busy()
        async with self._lock:
            await interaction.response.defer(ephemeral=True, thinking=True)
            self._api = None
            client = interaction.client
            try:
                api = PiShockClient(
                    client.config.get("cyshock.username", ""),
                    client.env.get("PISHOCK_API_KEY", None),
                    client.env.get("PISHOCK_SHARE_CODE", None),
                )
                await api.resolve()
            except PiShockError as error:
                raise app_commands.CheckFailure(str(error)) from None
            self._api = api
            await interaction.followup.send(
                "PiShock enabled. No device action was sent.",
                ephemeral=True,
            )

    @app_commands.command(
        name="disable", description="Disable future beep and buzz requests."
    )
    async def disable(self, interaction: discord.Interaction):
        self.check_busy()
        async with self._lock:
            self._api = None
            await interaction.response.send_message("PiShock disabled.", ephemeral=True)

    @app_commands.command(name="status", description="Show whether CyShock is enabled.")
    async def status(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            embed=make_embed(
                "CyShock",
                "Enabled" if self._api is not None else "Disabled",
                fields=[
                    ("Request", "In progress" if self._lock.locked() else "Idle"),
                ],
            ),
            ephemeral=True,
        )

    async def actuate(self, interaction, operation, **arguments):
        self.check_busy()
        async with self._lock:
            if self._api is None:
                raise app_commands.CheckFailure("Run `/cyshock enable` first.")
            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                if operation == "beep":
                    await self._api.beep(**arguments)
                elif operation == "buzz":
                    await self._api.buzz(**arguments)
                elif operation == "shock":
                    await self._api.shock(**arguments)
                else:
                    raise PiShockError("Unsupported operation: " + operation)
            except PiShockError as error:
                self._api = None
                raise app_commands.CheckFailure(
                    f"{error} CyShock is now disabled; re-enable it before another request."
                ) from None
            await interaction.followup.send(
                f"PiShock {operation} request accepted.",
                ephemeral=True,
            )

    @app_commands.command(name="beep", description="Send a beep.")
    async def beep(
        self,
        interaction: discord.Interaction,
        duration: app_commands.Range[float, 0.1, 5.0] = 1.0,
        volume: app_commands.Range[int, 1, 100] = 100,
    ):
        await self.actuate(
            interaction,
            "beep",
            duration=duration,
            volume=volume,
            user=interaction.user.name,
        )

    @app_commands.command(name="buzz", description="Send a vibration.")
    async def buzz(
        self,
        interaction: discord.Interaction,
        duration: app_commands.Range[float, 0.1, 5.0] = 1.0,
        intensity: app_commands.Range[int, 1, 100] = 10,
    ):
        await self.actuate(
            interaction,
            "buzz",
            duration=duration,
            intensity=intensity,
            user=interaction.user.name,
        )

    @app_commands.command(name="shock", description="Send a shock.")
    async def shock(
        self,
        interaction: discord.Interaction,
        duration: app_commands.Range[float, 0.1, 1.0] = 0.3,
        intensity: app_commands.Range[int, 1, 100] = 20,
    ):
        await self.actuate(
            interaction,
            "shock",
            duration=duration,
            intensity=intensity,
            user=interaction.user.name,
        )


cyshock = CyShockCommands()
__application__ = cyshock

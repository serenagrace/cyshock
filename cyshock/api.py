"""On-demand PiShock API access."""

import asyncio
import re

import aiohttp

API_URL = "https://api.pishock.com"
AUTH_URL = f"{API_URL}/Account"
BROKER_URL = "wss://broker.pishock.com/v2"
TIMEOUT_SECONDS = 10


class PiShockError(Exception):
    """A safe-to-display configuration, permission, or delivery error."""


def positive_id(value):
    if isinstance(value, bool) or not re.fullmatch(r"[1-9][0-9]*", str(value)):
        raise PiShockError("PiShock returned an invalid device or account ID.")
    return int(value)


class PiShockClient:
    """Resolve one configured share code and send commands."""

    def __init__(self, username, api_key, share_code):
        if not all(
            isinstance(value, str) and value.strip()
            for value in (username, api_key, share_code)
        ):
            raise PiShockError(
                "Set `cyshock.username`, `PISHOCK_API_KEY`, and "
                "`PISHOCK_SHARE_CODE` before enabling CyShock."
            )
        self.username = username.strip()
        self._api_key = api_key.strip()
        self._share_code = share_code.strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]+", self._share_code):
            raise PiShockError("The configured PiShock share code is invalid.")
        self._user_id = None
        self._target = None

    async def _get(self, session, url):
        async with session.get(
            url,
            headers={"X-PiShock-Api-Key": self._api_key},
            allow_redirects=False,
        ) as response:
            if response.status != 200:
                raise PiShockError(
                    "PiShock rejected the lookup. Check credentials and share access."
                )
            return await response.json(content_type=None)

    async def _claim_share(self, session):
        async with session.put(
            f"{API_URL}/Share",
            json={"Shares": [self._share_code]},
            headers={"X-PiShock-Api-Key": self._api_key},
            allow_redirects=False,
        ) as response:
            if response.status not in (204, 410):
                raise PiShockError(
                    "Could not register the configured PiShock share code. "
                    "Check the code and API-key permissions."
                )

    async def resolve(self):
        """Register and resolve the configured share without activating a device."""
        self._target = None
        try:
            async with asyncio.timeout(TIMEOUT_SECONDS):
                async with aiohttp.ClientSession() as session:
                    account = await self._get(session, AUTH_URL)
                    self._user_id = positive_id(account["UserId"])
                    if (
                        not isinstance(account.get("Username"), str)
                        or account["Username"].casefold() != self.username.casefold()
                    ):
                        raise PiShockError(
                            "The configured `cyshock.username` does not match the PiShock API key's account."
                        )
                    await self._claim_share(session)
                    devices = await self._get(session, f"{API_URL}/Share/GetShared")
            targets = (
                {key[:1].lower() + key[1:]: value for key, value in target.items()}
                for target in devices
            )
            matches = [
                target
                for target in targets
                if target.get("shareCode") == self._share_code
            ]
            if len(matches) != 1:
                raise PiShockError(
                    "The configured PiShock share code must match exactly one accessible device."
                )
            target = matches[0]
            target["clientId"] = positive_id(target["clientId"])
            target["shockerId"] = positive_id(target["id"])
            if (
                target.get("paused") is not False
                or target.get("sharePaused") is not False
            ):
                raise PiShockError(
                    "The PiShock device or share is paused or unavailable."
                )
            if not any(target.get(key) is True for key in ("canBeep", "canVibrate")):
                raise PiShockError(
                    "The PiShock share allows neither beep nor vibration."
                )
            self._target = target | {"isPaused": False}
        except PiShockError:
            raise
        except (
            aiohttp.ClientError,
            TimeoutError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
        ):
            raise PiShockError(
                "Could not validate PiShock access. Check credentials, share access, and connectivity."
            ) from None

    async def beep(self, duration=1.0, user=None, *, volume=100):
        await self._publish("b", duration, volume, user)

    async def buzz(self, duration=1.0, intensity=10, user=None):
        await self._publish("v", duration, intensity, user)

    async def shock(self, duration=0.3, intensity=10, user=None):
        await self._publish("v", 1, 40, None, warning=True)
        await self._publish("s", duration, intensity, user, warning=False)

    async def _publish(self, mode, duration, intensity, user=None, warning=False):
        if mode not in ("b", "v", "s"):
            raise PiShockError("Only beep and vibration are supported.")
        if type(duration) not in (int, float) or not 0.1 <= duration <= 5:
            raise PiShockError("Duration must be between 0.1 and 5 seconds.")
        if type(intensity) is not int or not 1 <= intensity <= 100:
            raise PiShockError("Intensity or volume must be an integer from 1 to 100.")
        target = self._target
        if target is None:
            raise PiShockError("Enable CyShock first.")

        permissions = {
            "b": target.get("canBeep"),
            "v": target.get("canVibrate"),
            "s": target.get("canShock"),
        }

        if target.get("isPaused") is not False or permissions[mode] is not True:
            raise PiShockError("This PiShock share does not permit that operation.")
        # Share limits use seconds; broker payloads use milliseconds.
        maximum_duration = target.get("maxDuration")
        if (
            type(maximum_duration) is not int
            or maximum_duration < 1
            or duration > maximum_duration
        ):
            raise PiShockError("Duration exceeds the PiShock share's limit.")
        if mode in ("v", "s"):
            maximum = target.get("maxIntensity")
            if type(maximum) is not int or intensity > maximum:
                raise PiShockError("Intensity exceeds the share's limit.")
        payload = {
            "Operation": "PUBLISH",
            "PublishCommands": [
                {
                    "Target": f"c{positive_id(target['clientId'])}-sops-{self._share_code}",
                    "Body": {
                        "id": positive_id(target["shockerId"]),
                        "m": mode,
                        "i": intensity,
                        "d": round(duration * 1000),
                        "r": True,
                        "l": {
                            "u": self._user_id,
                            "ty": "sc",
                            "w": warning,
                            "h": False,
                            "o": "CyShock"
                            + (
                                (": " + user.strip())
                                if isinstance(user, str) and user.strip()
                                else ""
                            ),
                        },
                    },
                }
            ],
        }
        try:
            async with asyncio.timeout(TIMEOUT_SECONDS):
                async with aiohttp.ClientSession() as session:
                    async with session.ws_connect(
                        BROKER_URL,
                        params={"Username": self.username, "ApiKey": self._api_key},
                        headers={"X-PiShock-Api-Key": self._api_key},
                        max_msg_size=65536,
                    ) as websocket:
                        await websocket.send_json(payload)
                        reply = await websocket.receive_json()
                        if (
                            reply.get("IsError") is not False
                            or reply.get("Message", "").rstrip(".")
                            != "Publish successful"
                        ):
                            raise PiShockError(
                                "PiShock did not confirm delivery. Check the device before retrying."
                            )
        except PiShockError:
            raise
        except (
            aiohttp.ClientError,
            TimeoutError,
            ValueError,
            TypeError,
            AttributeError,
        ):
            raise PiShockError(
                "PiShock delivery could not be confirmed. Check the device before retrying."
            ) from None

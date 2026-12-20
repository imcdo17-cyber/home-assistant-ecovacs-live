"""Offline account tests with Home Assistant and the integration dependencies."""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, create_autospec, patch

from deebot_client.exceptions import (
    DeviceVerificationRequiredError,
    InvalidAuthenticationError,
    InvalidVerificationCodeError,
)
from deebot_client.util import md5

from custom_components.ecovacs_live import client, config_flow


def _legacy_client(config, account_id, password_hash):
    """Constructor signature of released clients."""


def _login2_client(config, account_id, password_hash, *, use_login2=False):
    """Constructor signature with explicit login2 support."""


class AuthenticationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.session = object()
        self.data = {
            "account": "test@example.invalid",
            "password": "  example + input  ",
            "country": "US",
            "live_view_pin": "0123",
        }
        self.flow = config_flow.EcovacsLiveConfigFlow()
        self.flow.hass = object()
        self.flow.async_set_unique_id = AsyncMock()
        self.flow._abort_if_unique_id_configured = lambda: None
        self.enterContext(
            patch.object(config_flow, "async_get_clientsession", return_value=self.session)
        )
        self.discover = AsyncMock(return_value=[{"deviceName": "Test robot"}])
        for module in (config_flow, client):
            self.enterContext(
                patch.object(module, "async_get_global_device_list", self.discover)
            )

    def use_client(self, signature):
        constructor = create_autospec(signature, return_value=AsyncMock())
        self.enterContext(patch.object(client, "Authenticator", constructor))
        return constructor

    async def test_login2_verification_and_restart(self) -> None:
        constructor = self.use_client(_login2_client)
        auth = constructor.return_value
        auth.authenticate.side_effect = DeviceVerificationRequiredError()
        auth.verify_device.side_effect = [InvalidVerificationCodeError(), object()]

        step = await self.flow.async_step_user(self.data)
        self.assertEqual(step["step_id"], "verify")
        auth.request_device_verification_code.assert_awaited_once()
        invalid = await self.flow.async_step_verify({"verification_code": "000000"})
        self.assertEqual(invalid["errors"]["base"], "invalid_verification_code")
        self.discover.assert_not_awaited()
        auth.authenticate.side_effect = None
        entry = await self.flow.async_step_verify({"verification_code": "123456"})
        auth.verify_device.assert_awaited_with("123456")
        self.assertEqual(entry["data"]["live_view_pin"], self.data["live_view_pin"])
        self.assertEqual(entry["data"]["password"], self.data["password"])

        constructor.return_value = AsyncMock()
        await client.async_authenticate_and_discover(
            self.flow.hass, entry["data"], session=self.session
        )
        self.assertEqual(self.discover.await_count, 2)
        self.assertEqual(constructor.call_count, 2)
        for call in constructor.call_args_list:
            self.assertEqual(call.args[0].device_id, entry["data"]["client_id"])
            self.assertEqual(
                call.args[1:], (self.data["account"], self.data["password"])
            )
            self.assertEqual(call.kwargs, {"use_login2": True})

    async def check_legacy_login(self, signature) -> None:
        constructor = self.use_client(signature)
        entry = await self.flow.async_step_user(self.data)
        await client.async_authenticate_and_discover(
            self.flow.hass, entry["data"], session=self.session
        )
        self.assertEqual(constructor.call_count, 2)
        for call in constructor.call_args_list:
            self.assertEqual(call.args[2], md5(self.data["password"]))
            self.assertFalse(call.kwargs.get("use_login2"))

    async def test_released_client(self) -> None:
        await self.check_legacy_login(_legacy_client)

    async def test_china_uses_legacy_login(self) -> None:
        self.data["country"] = "CN"
        await self.check_legacy_login(_login2_client)

    async def test_rejected_login_does_not_retry_legacy(self) -> None:
        constructor = self.use_client(_login2_client)
        constructor.return_value.authenticate.side_effect = InvalidAuthenticationError()
        step = await self.flow.async_step_user(self.data)
        self.assertEqual(step["errors"]["base"], "invalid_auth")
        constructor.assert_called_once()
        self.discover.assert_not_awaited()

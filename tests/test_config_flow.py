"""Config flow tests."""

from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType

from custom_components.waschkueche.api import AuthError
from custom_components.waschkueche.const import DOMAIN

INPUT = {"url": "https://example.wendelius.info/", "username": "42", "password": "1234"}
LOGIN = "custom_components.waschkueche.config_flow.WendeliusApi.login"


async def test_create_entry(hass):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    with patch(LOGIN, return_value=None), patch(
        "custom_components.waschkueche.async_setup_entry", return_value=True
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(INPUT))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["url"] == "https://example.wendelius.info"


async def test_invalid_auth(hass):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    with patch(LOGIN, side_effect=AuthError):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(INPUT))
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

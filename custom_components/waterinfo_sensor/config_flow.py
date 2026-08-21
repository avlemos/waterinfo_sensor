"""Config flow for the Waterinfo Sensor integration."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback

from .const import (
    CONF_FETCH_WINDOW,
    CONF_SCAN_INTERVAL,
    CONF_TIMEZONE,
    CONF_TS_ID,
    DEFAULT_FETCH_WINDOW_HOURS,
    DEFAULT_NAME,
    DEFAULT_SCAN_INTERVAL_MIN,
    DEFAULT_TIMEZONE,
    DEFAULT_TS_ID,
    DOMAIN,
)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required("name", default=DEFAULT_NAME): str,
        vol.Required(CONF_TS_ID, default=DEFAULT_TS_ID): str,
        vol.Required(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL_MIN): vol.All(
            vol.Coerce(int), vol.Range(min=5, max=1440)
        ),
        vol.Optional(CONF_FETCH_WINDOW, default=DEFAULT_FETCH_WINDOW_HOURS): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=168)
        ),
        vol.Optional(CONF_TIMEZONE, default=DEFAULT_TIMEZONE): str,
    }
)


class WaterinfoConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Waterinfo Sensor."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> WaterinfoOptionsFlowHandler:
        """Return the options flow handler."""
        return WaterinfoOptionsFlowHandler(config_entry)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Handle the initial user setup."""
        errors: dict[str, str] = {}

        if user_input is not None:
            await self.async_set_unique_id(f"{DOMAIN}_{user_input[CONF_TS_ID]}")
            self._abort_if_unique_id_configured()

            return self.async_create_entry(
                title=user_input["name"],
                data=user_input,
                options={},
            )

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_DATA_SCHEMA,
            description_placeholders={},
            errors=errors,
        )


def _options_schema(config_entry: config_entries.ConfigEntry) -> vol.Schema:
    """Build the options schema from current config + options values."""
    data = config_entry.data
    opts = config_entry.options
    return vol.Schema(
        {
            vol.Required(
                CONF_TS_ID,
                default=opts.get(CONF_TS_ID, data.get(CONF_TS_ID, DEFAULT_TS_ID)),
            ): str,
            vol.Required(
                CONF_SCAN_INTERVAL,
                default=opts.get(
                    CONF_SCAN_INTERVAL,
                    data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MIN),
                ),
            ): vol.All(vol.Coerce(int), vol.Range(min=5, max=1440)),
            vol.Optional(
                CONF_FETCH_WINDOW,
                default=opts.get(
                    CONF_FETCH_WINDOW,
                    data.get(CONF_FETCH_WINDOW, DEFAULT_FETCH_WINDOW_HOURS),
                ),
            ): vol.All(vol.Coerce(int), vol.Range(min=6, max=168)),
            vol.Optional(
                CONF_TIMEZONE,
                default=opts.get(
                    CONF_TIMEZONE,
                    data.get(CONF_TIMEZONE, DEFAULT_TIMEZONE),
                ),
            ): str,
        }
    )


class WaterinfoOptionsFlowHandler(config_entries.OptionsFlow):
    """Handle options changes for Waterinfo Sensor."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self.config_entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=_options_schema(self.config_entry),
        )

"""Config flow for the Waterinfo Sensor integration."""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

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
    MAX_FETCH_WINDOW_HOURS,
    MIN_FETCH_WINDOW_HOURS,
)
from .waterinfo import WaterinfoClient, WaterinfoError

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required("name", default=DEFAULT_NAME): str,
        vol.Required(CONF_TS_ID, default=DEFAULT_TS_ID): str,
        vol.Required(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL_MIN): vol.All(
            vol.Coerce(int), vol.Range(min=5, max=1440)
        ),
        vol.Optional(CONF_FETCH_WINDOW, default=DEFAULT_FETCH_WINDOW_HOURS): vol.All(
            vol.Coerce(int), vol.Range(min=MIN_FETCH_WINDOW_HOURS, max=MAX_FETCH_WINDOW_HOURS)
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
        return WaterinfoOptionsFlowHandler()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Handle the initial user setup."""
        errors: dict[str, str] = {}

        if user_input is not None:
            ts_id = str(user_input[CONF_TS_ID]).strip()
            if not ts_id:
                errors["base"] = "invalid_ts_id"
            else:
                client = WaterinfoClient(async_get_clientsession(self.hass))
                try:
                    exists = await client.ts_id_exists(ts_id)
                except WaterinfoError as err:
                    _LOGGER.warning(
                        "Could not validate Waterinfo ts_id %s: %s", ts_id, err
                    )
                    errors["base"] = "cannot_connect"
                else:
                    if not exists:
                        errors["base"] = "invalid_ts_id"

            if not errors:
                await self.async_set_unique_id(f"{DOMAIN}_{ts_id}")
                self._abort_if_unique_id_configured()
                user_input[CONF_TS_ID] = ts_id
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
    """Build the options schema from current config + options values.

    The ts_id is fixed after setup: it is part of the entry's unique id and the
    long-term statistic id, so changing it would orphan the recorded history.
    """
    data = config_entry.data
    opts = config_entry.options
    return vol.Schema(
        {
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
            ): vol.All(
                vol.Coerce(int),
                vol.Range(min=MIN_FETCH_WINDOW_HOURS, max=MAX_FETCH_WINDOW_HOURS),
            ),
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

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Manage the options."""
        if user_input is not None:
            # Keep a ts_id set through options by an earlier version, otherwise
            # saving options would silently switch back to the original series.
            if CONF_TS_ID in self.config_entry.options:
                user_input = {
                    **user_input,
                    CONF_TS_ID: self.config_entry.options[CONF_TS_ID],
                }
            return self.async_create_entry(title="", data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=_options_schema(self.config_entry),
        )

"""Setup form for an ANWB Laadpas account."""

import logging
from collections.abc import Mapping
from typing import Any

import probatio
from homeassistant.config_entries import SOURCE_REAUTH, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_CODE, CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .auth import (
    InvalidCode,
    InvalidCredentials,
    LaadpasConnectionError,
    LaadpasError,
    LoginFlow,
    Tokens,
)
from .const import DOMAIN
from .coordinator import tokens_to_data

_LOGGER = logging.getLogger(__name__)

LOGIN_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_EMAIL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
        ),
        probatio.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(
                type=TextSelectorType.PASSWORD, autocomplete="current-password"
            )
        ),
    }
)
CODE_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_CODE): TextSelector(
            TextSelectorConfig(autocomplete="one-time-code")
        )
    }
)


class LaadpasConfigFlow(ConfigFlow, domain=DOMAIN):
    """Sign in once and keep only the tokens."""

    _email: str | None = None
    _login: LoginFlow

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the email address and the password."""
        return await self._async_login("user", user_input)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start again after the login expired."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the email address and the password again."""
        return await self._async_login("reauth_confirm", user_input)

    async def async_step_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the two-factor code."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                tokens = await self._login.submit_code(user_input[CONF_CODE].strip())
            except InvalidCode:
                errors["base"] = "invalid_code"
            except LaadpasError as err:
                # The code is used up, so the login must start again.
                step_id = "reauth_confirm" if self.source == SOURCE_REAUTH else "user"
                return self._show_login(step_id, _error_key(err))
            else:
                return await self._async_finish(tokens)
        return self.async_show_form(
            step_id="code", data_schema=CODE_SCHEMA, errors=errors
        )

    async def _async_login(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        if user_input is not None:
            self._email = user_input[CONF_EMAIL].strip()
            # A session of its own keeps the login cookies apart.
            self._login = LoginFlow(async_create_clientsession(self.hass))
            try:
                tokens = await self._login.start(self._email, user_input[CONF_PASSWORD])
            except LaadpasError as err:
                return self._show_login(step_id, _error_key(err))
            else:
                if tokens is None:
                    return await self.async_step_code()
                return await self._async_finish(tokens)
        return self._show_login(step_id)

    def _show_login(self, step_id: str, error: str | None = None) -> ConfigFlowResult:
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                LOGIN_SCHEMA, {CONF_EMAIL: self._email}
            ),
            errors={"base": error} if error else {},
        )

    async def _async_finish(self, tokens: Tokens) -> ConfigFlowResult:
        await self.async_set_unique_id(tokens.user_id)
        if self.source == SOURCE_REAUTH:
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data=tokens_to_data(tokens)
            )
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=self._email or DOMAIN, data=tokens_to_data(tokens)
        )


def _error_key(err: LaadpasError) -> str:
    if isinstance(err, InvalidCredentials):
        return "invalid_auth"
    # The messages of these errors contain no personal data.
    _LOGGER.warning("Login failed: %s: %s", type(err).__name__, err)
    if isinstance(err, LaadpasConnectionError):
        return "cannot_connect"
    return "login_page_changed"

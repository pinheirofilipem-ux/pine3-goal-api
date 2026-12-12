"""Config flow: API key and team search -> pick the team -> competitions and webhook."""

from __future__ import annotations

import secrets
from collections import Counter
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.components import webhook
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_API_KEY, CONF_WEBHOOK_ID
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import GoalApiAuthError, GoalApiClient, GoalApiError
from .const import (
    CONF_LEAGUES,
    CONF_SCORER_WAIT,
    CONF_TEAM_ID,
    CONF_TEAM_NAME,
    CONF_WEBHOOK_SECRET,
    DEFAULT_SCORER_WAIT,
    DEFAULT_TEAM_QUERY,
    DOMAIN,
)

CONF_QUERY = "team_query"
CONF_TEAM = "team"

PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def webhook_url(hass: HomeAssistant, webhook_id: str) -> str:
    """Full webhook URL (external URL preferred), or the path when HA has no URL set."""
    try:
        return webhook.async_generate_url(hass, webhook_id, allow_internal=False)
    except NoURLAvailableError:
        try:
            return webhook.async_generate_url(hass, webhook_id)
        except NoURLAvailableError:
            return f"/api/webhook/{webhook_id}"


async def team_leagues(client: GoalApiClient, team_id: str, team_name: str) -> dict[str, str]:
    """Competitions the team plays in (from its fixtures), most frequent first."""
    count: Counter[str] = Counter()
    names: dict[str, str] = {}
    target = team_name.casefold()
    for offset in (0, 50, 100, 150):
        page = await client.team_fixtures(team_id, 50, offset)
        for f in page:
            if target not in (str(f.get("homeTeamName") or "").casefold(), str(f.get("awayTeamName") or "").casefold()):
                continue
            lid = f.get("leagueId")
            if not lid:
                continue
            count[lid] += 1
            raw = str(f.get("leagueName") or lid)
            names[lid] = raw.split(" - ")[0]  # "Taça de Portugal - 1/8-finals" -> "Taça de Portugal"
        if len(page) < 50:
            break
    return {lid: names[lid] for lid, _ in count.most_common()}


class GoalApiConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for GOAL API."""

    VERSION = 1

    def __init__(self) -> None:
        self._api_key = ""
        self._teams: dict[str, str] = {}
        self._team_id = ""
        self._team_name = ""
        self._leagues: dict[str, str] = {}
        self._webhook_id = f"goal_api_{secrets.token_hex(12)}"

    def _client(self, key: str | None = None) -> GoalApiClient:
        return GoalApiClient(async_get_clientsession(self.hass), key or self._api_key)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """API key and the team to look for."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._api_key = user_input[CONF_API_KEY].strip()
            try:
                found = await self._client().search_teams(user_input[CONF_QUERY].strip())
            except GoalApiAuthError:
                errors["base"] = "invalid_auth"
            except GoalApiError:
                errors["base"] = "cannot_connect"
            else:
                self._teams = {
                    t["id"]: f"{t.get('name')}" + (f" ({t['country']})" if t.get("country") else "")
                    for t in found
                    if t.get("id") and t.get("name")
                }
                self._names = {t["id"]: t["name"] for t in found if t.get("id") and t.get("name")}
                if not self._teams:
                    errors["base"] = "no_teams"
                else:
                    return await self.async_step_team()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_API_KEY): PASSWORD,
                    vol.Required(CONF_QUERY, default=DEFAULT_TEAM_QUERY): str,
                }
            ),
            errors=errors,
        )

    async def async_step_team(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick the team among the search results."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._team_id = user_input[CONF_TEAM]
            self._team_name = self._names[self._team_id]
            await self.async_set_unique_id(self._team_id)
            self._abort_if_unique_id_configured()
            try:
                self._leagues = await team_leagues(self._client(), self._team_id, self._team_name)
            except GoalApiError:
                errors["base"] = "cannot_connect"
            else:
                return await self.async_step_finish()
        options = [SelectOptionDict(value=k, label=v) for k, v in self._teams.items()]
        return self.async_show_form(
            step_id="team",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_TEAM, default=options[0]["value"]): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                    )
                }
            ),
            errors=errors,
        )

    async def async_step_finish(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Competitions, webhook id (reuse one already open in a proxy) and signing secret."""
        if user_input is not None:
            wid = (user_input.get(CONF_WEBHOOK_ID) or self._webhook_id).strip()
            chosen = user_input.get(CONF_LEAGUES) or []
            return self.async_create_entry(
                title=self._team_name,
                data={
                    CONF_API_KEY: self._api_key,
                    CONF_TEAM_ID: self._team_id,
                    CONF_TEAM_NAME: self._team_name,
                    CONF_WEBHOOK_ID: wid,
                },
                options={
                    CONF_LEAGUES: {k: self._leagues.get(k, k) for k in chosen},
                    CONF_WEBHOOK_SECRET: (user_input.get(CONF_WEBHOOK_SECRET) or "").strip(),
                    CONF_SCORER_WAIT: DEFAULT_SCORER_WAIT,
                },
            )
        league_opts = [SelectOptionDict(value=k, label=v) for k, v in self._leagues.items()]
        return self.async_show_form(
            step_id="finish",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_LEAGUES, default=list(self._leagues)): SelectSelector(
                        SelectSelectorConfig(options=league_opts, multiple=True, mode=SelectSelectorMode.LIST)
                    ),
                    vol.Optional(CONF_WEBHOOK_ID, default=self._webhook_id): str,
                    vol.Optional(CONF_WEBHOOK_SECRET, default=""): PASSWORD,
                }
            ),
            description_placeholders={
                "team": self._team_name,
                "url": webhook_url(self.hass, self._webhook_id),
                "league_ids": ", ".join(self._leagues) or "-",
            },
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The key was refused (e.g. regenerated in the dashboard)."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            key = user_input[CONF_API_KEY].strip()
            try:
                await self._client(key).team_upcoming(entry.data[CONF_TEAM_ID], 1)
            except GoalApiAuthError:
                errors["base"] = "invalid_auth"
            except GoalApiError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_API_KEY: key})
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_API_KEY): PASSWORD}),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> GoalApiOptionsFlow:
        return GoalApiOptionsFlow()


class GoalApiOptionsFlow(OptionsFlow):
    """Change competitions, signing secret and scorer wait."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self.config_entry
        known: dict[str, str] = dict(entry.options.get(CONF_LEAGUES) or {})
        try:
            client = GoalApiClient(async_get_clientsession(self.hass), entry.data[CONF_API_KEY])
            known = {**await team_leagues(client, entry.data[CONF_TEAM_ID], entry.data[CONF_TEAM_NAME]), **known}
        except GoalApiError:
            pass
        if user_input is not None:
            return self.async_create_entry(
                data={
                    CONF_LEAGUES: {k: known.get(k, k) for k in user_input.get(CONF_LEAGUES) or []},
                    CONF_WEBHOOK_SECRET: (user_input.get(CONF_WEBHOOK_SECRET) or "").strip(),
                    CONF_SCORER_WAIT: int(user_input.get(CONF_SCORER_WAIT, DEFAULT_SCORER_WAIT)),
                }
            )
        opts = [SelectOptionDict(value=k, label=v) for k, v in known.items()]
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_LEAGUES, default=list(entry.options.get(CONF_LEAGUES) or {})): SelectSelector(
                        SelectSelectorConfig(options=opts, multiple=True, mode=SelectSelectorMode.LIST)
                    ),
                    vol.Optional(
                        CONF_WEBHOOK_SECRET, default=entry.options.get(CONF_WEBHOOK_SECRET, "")
                    ): PASSWORD,
                    vol.Optional(
                        CONF_SCORER_WAIT, default=entry.options.get(CONF_SCORER_WAIT, DEFAULT_SCORER_WAIT)
                    ): NumberSelector(
                        NumberSelectorConfig(min=0, max=30, step=1, unit_of_measurement="s", mode=NumberSelectorMode.BOX)
                    ),
                }
            ),
            description_placeholders={"url": webhook_url(self.hass, entry.data[CONF_WEBHOOK_ID])},
        )

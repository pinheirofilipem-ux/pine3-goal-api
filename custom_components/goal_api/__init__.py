"""GOAL API: real-time goals of one team, pushed by GOAL API webhooks.

GOAL API POSTs each goal to a Home Assistant webhook. This integration keeps only the
followed team's matches, tells goals for and against apart, looks up the scorer, and fires
events on the bus for automations (see const.EVENT_*). A light poll (every 30 min) keeps
the next-match sensor up to date.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import voluptuous as vol
from aiohttp import web

from homeassistant.components import webhook
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, CONF_WEBHOOK_ID, Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.typing import ConfigType
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import GoalApiAuthError, GoalApiClient, GoalApiError
from .const import (
    CONF_LEAGUES,
    CONF_SCORER_WAIT,
    CONF_TEAM_ID,
    CONF_TEAM_NAME,
    CONF_WEBHOOK_SECRET,
    DEFAULT_SCORER_WAIT,
    DOMAIN,
    EVENT_GOAL,
    EVENT_GOAL_AGAINST,
    EVENT_GOAL_CANCELLED,
    EVENT_GOAL_DETAILS,
    EVENT_MATCH_FINISHED,
    EVENT_MATCH_STARTED,
    SIGNAL_UPDATE,
    UPDATE_INTERVAL_MIN,
)
from .logic import MatchUpdate, SignatureError, find_goal, next_fixture, parse_update, verify_signature

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SERVICE_SIMULATE_GOAL = "simulate_goal"
SIMULATE_SCHEMA = vol.Schema(
    {
        vol.Optional("config_entry_id"): cv.string,
        vol.Optional("against", default=False): cv.boolean,
        vol.Optional("home", default=True): cv.boolean,
        vol.Optional("opponent", default="Teste FC"): cv.string,
        vol.Optional("team_score", default=1): vol.All(vol.Coerce(int), vol.Range(min=0, max=30)),
        vol.Optional("opponent_score", default=0): vol.All(vol.Coerce(int), vol.Range(min=0, max=30)),
        vol.Optional("fixture_id", default=""): cv.string,
    }
)


@dataclass
class GoalApiData:
    """Runtime state of one config entry."""

    client: GoalApiClient
    coordinator: DataUpdateCoordinator
    team_name: str
    league_ids: set[str]
    webhook_id: str
    secret: str
    scorer_wait: float
    seen: deque = field(default_factory=lambda: deque(maxlen=64))
    last_match: dict[str, Any] | None = None  # live score from webhooks
    last_goal: dict[str, Any] | None = None  # last goal of the team, with details
    tasks: set = field(default_factory=set)


type GoalApiConfigEntry = ConfigEntry[GoalApiData]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the test service (works on every configured team)."""

    async def simulate(call: ServiceCall) -> None:
        entries = [e for e in hass.config_entries.async_loaded_entries(DOMAIN)]
        if call.data.get("config_entry_id"):
            entries = [e for e in entries if e.entry_id == call.data["config_entry_id"]]
        if not entries:
            raise ServiceValidationError("No GOAL API team is configured")
        for entry in entries:
            rt: GoalApiData = entry.runtime_data
            ts, os_ = call.data["team_score"], call.data["opponent_score"]
            against = call.data["against"]
            prev_t, prev_o = (ts, max(os_ - 1, 0)) if against else (max(ts - 1, 0), os_)
            home = call.data["home"]
            payload = {
                "id": f"simulated-{dt_util.utcnow().timestamp()}",
                "event": "goal.scored",
                "data": {
                    "fixtureId": call.data["fixture_id"],
                    "homeTeam": rt.team_name if home else call.data["opponent"],
                    "awayTeam": call.data["opponent"] if home else rt.team_name,
                    "league": {"id": None, "name": "Simulação"},
                    "previousScore": {"home": prev_t if home else prev_o, "away": prev_o if home else prev_t},
                    "score": {"home": ts if home else os_, "away": os_ if home else ts},
                    "status": "LIVE",
                    "test": True,
                },
            }
            await _async_process(hass, entry, payload)

    hass.services.async_register(DOMAIN, SERVICE_SIMULATE_GOAL, simulate, schema=SIMULATE_SCHEMA)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: GoalApiConfigEntry) -> bool:
    """Set up one followed team."""
    client = GoalApiClient(async_get_clientsession(hass), entry.data[CONF_API_KEY])
    team_id, team_name = entry.data[CONF_TEAM_ID], entry.data[CONF_TEAM_NAME]
    opts = {**entry.data, **entry.options}

    async def _update() -> dict[str, Any]:
        try:
            fixtures = await client.team_upcoming(team_id)
        except GoalApiAuthError as err:
            raise ConfigEntryAuthFailed from err
        except GoalApiError as err:
            raise UpdateFailed(str(err)) from err
        now = (dt_util.utcnow() - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%S")
        return {"next": next_fixture(fixtures, team_name, now)}

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        config_entry=entry,
        name=f"{DOMAIN} {team_name}",
        update_method=_update,
        update_interval=timedelta(minutes=UPDATE_INTERVAL_MIN),
    )
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = GoalApiData(
        client=client,
        coordinator=coordinator,
        team_name=team_name,
        league_ids=set((opts.get(CONF_LEAGUES) or {}).keys()),
        webhook_id=entry.data[CONF_WEBHOOK_ID],
        secret=(opts.get(CONF_WEBHOOK_SECRET) or "").strip(),
        scorer_wait=float(opts.get(CONF_SCORER_WAIT, DEFAULT_SCORER_WAIT)),
    )

    async def handle_webhook(hass: HomeAssistant, webhook_id: str, request: web.Request) -> web.Response:
        raw = await request.text()
        rt: GoalApiData = entry.runtime_data
        if rt.secret:
            try:
                verify_signature(raw, request.headers.get("X-Goal-Signature"), rt.secret)
            except SignatureError as err:
                _LOGGER.warning("GOAL API webhook rejected: %s", err)
                return web.Response(status=401)
        try:
            payload = json.loads(raw)
        except ValueError:
            return web.Response(status=400)
        if not isinstance(payload, dict):
            return web.Response(status=400)
        delivery = request.headers.get("X-Goal-Delivery") or payload.get("id")
        if delivery:
            if delivery in rt.seen:  # retries of a delivery already handled
                return web.Response(status=200)
            rt.seen.append(delivery)
        # answer at once; the scorer lookup may take a few seconds
        task = hass.async_create_background_task(
            _async_process(hass, entry, payload), f"{DOMAIN} webhook {delivery}"
        )
        rt.tasks.add(task)
        task.add_done_callback(rt.tasks.discard)
        return web.Response(status=200)

    try:
        webhook.async_register(
            hass,
            DOMAIN,
            f"GOAL API {team_name}",
            entry.data[CONF_WEBHOOK_ID],
            handle_webhook,
            local_only=False,
            allowed_methods=["POST"],
        )
    except ValueError as err:  # an automation (webhook trigger) already uses this id
        raise ConfigEntryError(
            f"Webhook ID {entry.data[CONF_WEBHOOK_ID]} is already used by another automation or "
            "integration: delete or disable it, then reload GOAL API"
        ) from err
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: GoalApiConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: GoalApiConfigEntry) -> bool:
    """Unload a config entry."""
    webhook.async_unregister(hass, entry.data[CONF_WEBHOOK_ID])
    for task in list(entry.runtime_data.tasks):
        task.cancel()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_process(hass: HomeAssistant, entry: GoalApiConfigEntry, payload: dict[str, Any]) -> None:
    """Turn one webhook into bus events for the followed team."""
    rt: GoalApiData = entry.runtime_data
    upd = parse_update(payload, rt.team_name, rt.league_ids)
    if upd is None:
        _LOGGER.debug("GOAL API webhook not about %s: %s", rt.team_name, payload.get("event"))
        return
    base = upd.event_data()
    rt.last_match = {**base, "event": upd.event, "updated": dt_util.utcnow().isoformat()}
    async_dispatcher_send(hass, SIGNAL_UPDATE.format(entry.entry_id))

    if upd.event == "match.started":
        hass.bus.async_fire(EVENT_MATCH_STARTED, base)
    elif upd.event == "match.finished":
        hass.bus.async_fire(EVENT_MATCH_FINISHED, base)
    elif upd.event in ("goal.scored", "score.changed"):
        if upd.team_delta > 0:
            hass.bus.async_fire(EVENT_GOAL, base)
            await _async_details(hass, entry, upd, base)
        elif upd.team_delta < 0:
            hass.bus.async_fire(EVENT_GOAL_CANCELLED, base)
        if upd.opponent_delta > 0:
            hass.bus.async_fire(EVENT_GOAL_AGAINST, base)


async def _async_details(hass: HomeAssistant, entry: GoalApiConfigEntry, upd: MatchUpdate, base: dict) -> None:
    """Look up scorer and minute (the events list can trail the webhook), then fire details."""
    rt: GoalApiData = entry.runtime_data
    found = None
    if upd.fixture_id:
        tries = max(1, int(rt.scorer_wait // 3) + 1)  # 0 s, 3 s, 6 s, 9 s ...
        for i in range(tries):
            if i:
                await asyncio.sleep(3)
            try:
                found = find_goal(await rt.client.fixture_events(upd.fixture_id), upd)
            except GoalApiError as err:
                _LOGGER.debug("GOAL API events lookup failed: %s", err)
            if found and found["player"]:
                break
    details = {**base, "player": "", "assist": "", "minute": "", "own_goal": False, **(found or {})}
    rt.last_goal = {**details, "time": dt_util.utcnow().isoformat()}
    hass.bus.async_fire(EVENT_GOAL_DETAILS, details)
    async_dispatcher_send(hass, SIGNAL_UPDATE.format(entry.entry_id))

"""Sensors: next match, live score, last goal and the webhook URL."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import RestoreSensor, SensorDeviceClass, SensorEntity
from homeassistant.const import CONF_WEBHOOK_ID, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import GoalApiConfigEntry, GoalApiData
from .config_flow import webhook_url
from .const import CONF_TEAM_ID, DOMAIN, SIGNAL_UPDATE


async def async_setup_entry(
    hass: HomeAssistant, entry: GoalApiConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    rt = entry.runtime_data
    async_add_entities(
        [
            NextMatchSensor(entry, rt),
            ScoreSensor(entry, rt),
            LastGoalSensor(entry, rt),
            WebhookUrlSensor(entry, rt),
        ]
    )


class _Base:
    _attr_has_entity_name = True

    def _setup(self, entry: GoalApiConfigEntry, rt: GoalApiData, key: str) -> None:
        self._entry = entry
        self._rt = rt
        self._attr_unique_id = f"{entry.data[CONF_TEAM_ID]}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.data[CONF_TEAM_ID])},
            name=rt.team_name,
            manufacturer="GOAL API",
            model="Team",
            entry_type=DeviceEntryType.SERVICE,
        )


class NextMatchSensor(_Base, CoordinatorEntity, SensorEntity):
    """Kick-off of the next match (timestamp), with opponent and competition."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, entry: GoalApiConfigEntry, rt: GoalApiData) -> None:
        CoordinatorEntity.__init__(self, rt.coordinator)
        self._setup(entry, rt, "next_match")

    @property
    def _fixture(self) -> dict[str, Any] | None:
        return (self.coordinator.data or {}).get("next")

    @property
    def native_value(self) -> datetime | None:
        f = self._fixture
        return dt_util.parse_datetime(f["kickoffUtc"]) if f else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        f = self._fixture
        if not f:
            return None
        home = str(f.get("homeTeamName") or "").casefold() == self._rt.team_name.casefold()
        return {
            "opponent": f.get("awayTeamName") if home else f.get("homeTeamName"),
            "home": home,
            "competition": f.get("leagueName"),
            "stadium": f.get("matchStadium"),
            "fixture_id": f.get("id"),
        }


class _PushSensor(_Base, SensorEntity):
    """Updated by the webhook handler through the dispatcher."""

    _attr_should_poll = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_UPDATE.format(self._entry.entry_id), self._push)
        )

    @callback
    def _push(self) -> None:
        self.async_write_ha_state()


class ScoreSensor(_PushSensor):
    """Score of the current / last match seen by webhook, e.g. "Gil Vicente 0-4 Sporting CP"."""

    _attr_icon = "mdi:scoreboard"

    def __init__(self, entry: GoalApiConfigEntry, rt: GoalApiData) -> None:
        self._setup(entry, rt, "score")

    @property
    def native_value(self) -> str | None:
        m = self._rt.last_match
        if not m:
            return None
        return f"{m['home_team']} {m['home_score']}-{m['away_score']} {m['away_team']}"[:255]

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return self._rt.last_match


class LastGoalSensor(_PushSensor, RestoreSensor):
    """Scorer of the team's last goal (kept across restarts)."""

    _attr_icon = "mdi:soccer"

    def __init__(self, entry: GoalApiConfigEntry, rt: GoalApiData) -> None:
        self._setup(entry, rt, "last_goal")
        self._restored: tuple[Any, dict[str, Any]] | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._rt.last_goal is None and (last := await self.async_get_last_state()) is not None:
            self._restored = (last.state, dict(last.attributes))

    @property
    def native_value(self) -> str | None:
        g = self._rt.last_goal
        if g:
            return (g.get("player") or "?")[:255]
        return self._restored[0] if self._restored else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self._rt.last_goal:
            return self._rt.last_goal
        if self._restored:
            return {k: v for k, v in self._restored[1].items() if k not in ("icon", "friendly_name")}
        return None


class WebhookUrlSensor(_Base, SensorEntity):
    """The URL to paste in the GOAL API dashboard (Webhooks)."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:webhook"
    _attr_should_poll = False

    def __init__(self, entry: GoalApiConfigEntry, rt: GoalApiData) -> None:
        self._setup(entry, rt, "webhook_url")

    @property
    def native_value(self) -> str:
        return webhook_url(self.hass, self._entry.data[CONF_WEBHOOK_ID])[:255]

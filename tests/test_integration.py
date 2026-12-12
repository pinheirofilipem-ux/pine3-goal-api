"""The integration running in a test Home Assistant: config flow, webhook, bus events."""

import hashlib
import hmac
import json
import time
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_capture_events

from homeassistant import config_entries
from homeassistant.const import CONF_API_KEY, CONF_WEBHOOK_ID
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.goal_api.const import (
    CONF_LEAGUES,
    CONF_SCORER_WAIT,
    CONF_TEAM_ID,
    CONF_TEAM_NAME,
    CONF_WEBHOOK_SECRET,
    DOMAIN,
)

API = "https://api.goal-api.com/v1"
TEAM_ID = "cmr7upbvc8vorrx06s3awvvn9"
LIGA, TACA = "cmr77dvun00adrx06xz20yfxe", "cmr77dvun00aerx06p2kmt5nl"
WID = "golo_test_webhook"

FIXTURES = [
    {"id": "f1", "leagueId": LIGA, "leagueName": "Primeira Liga", "homeTeamName": "Gil Vicente", "awayTeamName": "Sporting CP", "kickoffUtc": "2026-12-12T20:30:00.000Z", "matchStatus": "FINISHED"},
    {"id": "f2", "leagueId": TACA, "leagueName": "Taça de Portugal - 1/8-finals", "homeTeamName": "Sporting CP", "awayTeamName": "Atletico CP", "kickoffUtc": "2030-12-16T20:45:00.000Z", "matchStatus": "SCHEDULED"},
    {"id": "f3", "leagueId": "aruba", "leagueName": "Division di Honor", "homeTeamName": "River Plate", "awayTeamName": "Sporting", "kickoffUtc": "2030-12-12T22:30:00.000Z", "matchStatus": "SCHEDULED"},
]
EVENTS = [{"time": "49", "type": "GOAL", "homeScorer": None, "awayScorer": "R. Zalazar", "awayAssist": "S. Andersen", "score": "0 - 1"}]


def mock_api(aioclient_mock):
    aioclient_mock.get(f"{API}/teams", json={"success": True, "data": [
        {"id": TEAM_ID, "name": "Sporting CP", "country": "Portugal"},
        {"id": "aruba", "name": "Sporting", "country": None},
    ]})
    aioclient_mock.get(f"{API}/teams/{TEAM_ID}/fixtures", json={"success": True, "data": FIXTURES})
    aioclient_mock.get(f"{API}/teams/{TEAM_ID}/upcoming", json={"success": True, "data": FIXTURES[1:]})
    aioclient_mock.get(f"{API}/fixtures/f1/events", json={"success": True, "data": EVENTS})


def body(home, away, prev, score, event="goal.scored", league=LIGA, fid="f1"):
    return {"id": f"d-{time.time_ns()}", "event": event, "data": {
        "fixtureId": fid, "homeTeam": home, "awayTeam": away, "league": {"id": league, "name": "x"},
        "previousScore": {"home": prev[0], "away": prev[1]}, "score": {"home": score[0], "away": score[1]},
        "status": "LIVE"}}


async def setup_entry(hass, aioclient_mock, secret=""):
    mock_api(aioclient_mock)
    assert await async_setup_component(hass, "http", {})
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=TEAM_ID, title="Sporting CP",
        data={CONF_API_KEY: "k", CONF_TEAM_ID: TEAM_ID, CONF_TEAM_NAME: "Sporting CP", CONF_WEBHOOK_ID: WID},
        options={CONF_LEAGUES: {LIGA: "Primeira Liga", TACA: "Taça de Portugal"}, CONF_WEBHOOK_SECRET: secret, CONF_SCORER_WAIT: 0},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_config_flow(hass: HomeAssistant, aioclient_mock):
    mock_api(aioclient_mock)
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert r["step_id"] == "user"
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_API_KEY: " k ", "team_query": "Sporting"})
    assert r["step_id"] == "team"
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"team": TEAM_ID})
    assert r["step_id"] == "finish"
    assert LIGA in r["description_placeholders"]["league_ids"] and "aruba" not in r["description_placeholders"]["league_ids"]
    with patch("custom_components.goal_api.async_setup_entry", return_value=True):
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_LEAGUES: [LIGA, TACA], CONF_WEBHOOK_ID: WID})
    assert r["type"] == "create_entry" and r["title"] == "Sporting CP"
    assert r["data"][CONF_API_KEY] == "k" and r["data"][CONF_WEBHOOK_ID] == WID
    assert r["options"][CONF_LEAGUES] == {LIGA: "Primeira Liga", TACA: "Taça de Portugal"}


async def test_config_flow_bad_key(hass: HomeAssistant, aioclient_mock):
    aioclient_mock.get(f"{API}/teams", status=401)
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_API_KEY: "bad", "team_query": "Sporting"})
    assert r["errors"] == {"base": "invalid_auth"}


async def post(hass_client_no_auth, data, headers=None):
    client = await hass_client_no_auth()
    raw = json.dumps(data)
    return await client.post(f"/api/webhook/{WID}", data=raw, headers={"Content-Type": "application/json", **(headers or {})})


async def test_goal_for_against_cancel_and_ignored(hass: HomeAssistant, aioclient_mock, hass_client_no_auth):
    await setup_entry(hass, aioclient_mock)
    goal = async_capture_events(hass, "goal_api_goal")
    details = async_capture_events(hass, "goal_api_goal_details")
    against = async_capture_events(hass, "goal_api_goal_against")
    cancelled = async_capture_events(hass, "goal_api_goal_cancelled")

    assert (await post(hass_client_no_auth, body("Gil Vicente", "Sporting CP", (0, 0), (0, 1)))).status == 200
    await hass.async_block_till_done()
    assert len(goal) == 1 and goal[0].data["team_score"] == 1 and goal[0].data["opponent"] == "Gil Vicente"
    assert len(details) == 1
    assert details[0].data["player"] == "R. Zalazar" and details[0].data["minute"] == "49"
    assert details[0].data["assist"] == "S. Andersen"
    st = hass.states.get("sensor.sporting_cp_last_goal")
    assert st and st.state == "R. Zalazar"
    assert hass.states.get("sensor.sporting_cp_score").state == "Gil Vicente 0-1 Sporting CP"

    await post(hass_client_no_auth, body("Gil Vicente", "Sporting CP", (0, 1), (1, 1)))
    await hass.async_block_till_done()
    assert len(against) == 1 and len(goal) == 1

    await post(hass_client_no_auth, body("Gil Vicente", "Sporting CP", (1, 1), (1, 0), "score.changed"))
    await hass.async_block_till_done()
    assert len(cancelled) == 1

    # namesake club, other competition, dashboard test: nothing fires
    await post(hass_client_no_auth, body("River Plate", "Sporting", (0, 0), (0, 1), league="aruba"))
    await post(hass_client_no_auth, body("Sporting CP", "X", (0, 0), (1, 0), league="friendly"))
    await post(hass_client_no_auth, body("Test FC", "Sample United", (0, 0), (1, 0), league=TACA))
    await hass.async_block_till_done()
    assert len(goal) == 1 and len(against) == 1


async def test_duplicate_delivery_fires_once(hass: HomeAssistant, aioclient_mock, hass_client_no_auth):
    await setup_entry(hass, aioclient_mock)
    goal = async_capture_events(hass, "goal_api_goal")
    b = body("Gil Vicente", "Sporting CP", (0, 0), (0, 1))
    await post(hass_client_no_auth, b)
    await post(hass_client_no_auth, b)  # GOAL API retry of the same delivery
    await hass.async_block_till_done()
    assert len(goal) == 1


async def test_signed_webhooks(hass: HomeAssistant, aioclient_mock, hass_client_no_auth):
    await setup_entry(hass, aioclient_mock, secret="whsec_test")
    goal = async_capture_events(hass, "goal_api_goal")
    b = body("Gil Vicente", "Sporting CP", (0, 0), (0, 1))
    raw = json.dumps(b)
    client = await hass_client_no_auth()
    unsigned = await client.post(f"/api/webhook/{WID}", data=raw)
    assert unsigned.status == 401
    t = int(time.time())
    sig = hmac.new(b"whsec_test", f"{t}.{raw}".encode(), hashlib.sha256).hexdigest()
    ok = await client.post(f"/api/webhook/{WID}", data=raw, headers={"X-Goal-Signature": f"t={t},v1={sig}"})
    assert ok.status == 200
    await hass.async_block_till_done()
    assert len(goal) == 1


async def test_simulate_service(hass: HomeAssistant, aioclient_mock):
    await setup_entry(hass, aioclient_mock)
    details = async_capture_events(hass, "goal_api_goal_details")
    against = async_capture_events(hass, "goal_api_goal_against")
    await hass.services.async_call(DOMAIN, "simulate_goal", {"home": False, "opponent": "Gil Vicente", "team_score": 1, "opponent_score": 0, "fixture_id": "f1"}, blocking=True)
    await hass.services.async_call(DOMAIN, "simulate_goal", {"against": True, "team_score": 1, "opponent_score": 1}, blocking=True)
    await hass.async_block_till_done()
    assert details[0].data["player"] == "R. Zalazar" and details[0].data["test"] is True
    assert len(against) == 1


async def test_next_match_sensor_and_unload(hass: HomeAssistant, aioclient_mock):
    entry = await setup_entry(hass, aioclient_mock)
    st = hass.states.get("sensor.sporting_cp_next_match")
    assert st.state.startswith("2030-12-16T20:45") and st.attributes["opponent"] == "Atletico CP"
    assert hass.states.get("sensor.sporting_cp_webhook_url").state.endswith(f"/api/webhook/{WID}")
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_webhook_id_taken_by_an_automation(hass: HomeAssistant, aioclient_mock):
    from homeassistant.components import webhook
    from homeassistant.config_entries import ConfigEntryState

    mock_api(aioclient_mock)
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "webhook", {})

    async def other(hass, wid, request):
        return None

    webhook.async_register(hass, "automation", "old capture", WID, other)
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=TEAM_ID, title="Sporting CP",
        data={CONF_API_KEY: "k", CONF_TEAM_ID: TEAM_ID, CONF_TEAM_NAME: "Sporting CP", CONF_WEBHOOK_ID: WID},
        options={CONF_LEAGUES: {}, CONF_WEBHOOK_SECRET: "", CONF_SCORER_WAIT: 0},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR

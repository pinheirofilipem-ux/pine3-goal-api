"""Constants for the GOAL API integration."""

from __future__ import annotations

DOMAIN = "goal_api"
API_BASE = "https://api.goal-api.com/v1"

CONF_TEAM_ID = "team_id"
CONF_TEAM_NAME = "team_name"
CONF_LEAGUES = "leagues"  # {league_id: league_name}
CONF_WEBHOOK_SECRET = "webhook_secret"
CONF_SCORER_WAIT = "scorer_wait"

DEFAULT_TEAM_QUERY = "Sporting CP"
DEFAULT_SCORER_WAIT = 9  # seconds spent looking for the scorer after a goal

# Events fired on the Home Assistant bus
EVENT_GOAL = f"{DOMAIN}_goal"  # the team scored (immediately)
EVENT_GOAL_DETAILS = f"{DOMAIN}_goal_details"  # the same goal, with scorer and minute
EVENT_GOAL_AGAINST = f"{DOMAIN}_goal_against"  # the opponent scored
EVENT_GOAL_CANCELLED = f"{DOMAIN}_goal_cancelled"  # the team's score went down (VAR)
EVENT_MATCH_STARTED = f"{DOMAIN}_match_started"
EVENT_MATCH_FINISHED = f"{DOMAIN}_match_finished"

SIGNAL_UPDATE = f"{DOMAIN}_update_{{}}"  # format with the config entry id

UPDATE_INTERVAL_MIN = 30  # next-match polling: 48 requests a day

"""Pure logic for GOAL API webhooks: no Home Assistant imports, unit-tested on its own.

A GOAL API webhook body looks like (captured from the dashboard's "Send test"):

    {"id": "...", "event": "goal.scored", "createdAt": "...",
     "data": {"fixtureId": "...", "homeTeam": "Test FC", "awayTeam": "Sample United",
              "league": {"id": "...", "name": "..."}, "matchDate": "2026-12-12",
              "previousScore": {"home": 0, "away": 0}, "score": {"home": 1, "away": 0},
              "status": "LIVE", "test": true}}

It carries no scorer: that comes from GET /fixtures/{id}/events, whose goal rows look like
    {"type": "GOAL", "time": "49", "score": "0 - 1", "homeScorer": null,
     "awayScorer": "R. Zalazar", "awayAssist": null, ...}
"""

from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass, field
from typing import Any


class SignatureError(Exception):
    """Webhook signature missing, malformed, wrong or too old."""


def verify_signature(raw: str, header: str | None, secret: str, tolerance: int = 300) -> None:
    """Check X-Goal-Signature ("t=<unix>,v1=<hex>", HMAC-SHA256 of "<t>.<raw body>").

    Same scheme as the official goal-api Python SDK (goal_api/webhooks.py).
    """
    if not header:
        raise SignatureError("missing signature header")
    ts: int | None = None
    sig: str | None = None
    for part in header.split(","):
        key, _, value = part.partition("=")
        key, value = key.strip(), value.strip()
        if key == "t":
            try:
                ts = int(value)
            except ValueError:
                ts = None
        elif key == "v1":
            sig = value
    if ts is None or not sig:
        raise SignatureError("malformed signature header")
    expected = hmac.new(secret.encode(), f"{ts}.{raw}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        raise SignatureError("signature does not match")
    if tolerance and abs(int(time.time()) - ts) > tolerance:
        raise SignatureError("signature timestamp outside tolerance")


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


@dataclass
class MatchUpdate:
    """A webhook seen from the followed team's side."""

    event: str
    fixture_id: str
    league_id: str | None
    league_name: str | None
    home_team: str
    away_team: str
    home_score: int
    away_score: int
    prev_home: int
    prev_away: int
    status: str | None
    test: bool
    is_home: bool
    team: str
    opponent: str
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def team_score(self) -> int:
        return self.home_score if self.is_home else self.away_score

    @property
    def opponent_score(self) -> int:
        return self.away_score if self.is_home else self.home_score

    @property
    def team_delta(self) -> int:
        return self.team_score - (self.prev_home if self.is_home else self.prev_away)

    @property
    def opponent_delta(self) -> int:
        return self.opponent_score - (self.prev_away if self.is_home else self.prev_home)

    @property
    def score_text(self) -> str:
        """Score as GOAL API writes it in fixture events: "home - away"."""
        return f"{self.home_score} - {self.away_score}"

    def event_data(self) -> dict[str, Any]:
        """Data attached to the Home Assistant bus events."""
        return {
            "fixture_id": self.fixture_id,
            "league_id": self.league_id,
            "league": self.league_name,
            "home_team": self.home_team,
            "away_team": self.away_team,
            "home_score": self.home_score,
            "away_score": self.away_score,
            "team": self.team,
            "opponent": self.opponent,
            "is_home": self.is_home,
            "team_score": self.team_score,
            "opponent_score": self.opponent_score,
            "status": self.status,
            "test": self.test,
        }


def parse_update(payload: dict[str, Any], team_name: str, league_ids: set[str] | None) -> MatchUpdate | None:
    """MatchUpdate for the followed team, or None when the webhook is about another match.

    The team is matched by its exact name: the same GOAL API team id also returns fixtures
    of other clubs with a similar name (e.g. "Sporting" of Aruba next to "Sporting CP").
    """
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    home, away = str(data.get("homeTeam") or ""), str(data.get("awayTeam") or "")
    target = team_name.strip().casefold()
    if home.strip().casefold() == target:
        is_home = True
    elif away.strip().casefold() == target:
        is_home = False
    else:
        return None
    league = data.get("league") if isinstance(data.get("league"), dict) else {}
    league_id = league.get("id")
    if league_ids and league_id and league_id not in league_ids:
        return None
    score = data.get("score") if isinstance(data.get("score"), dict) else {}
    prev = data.get("previousScore") if isinstance(data.get("previousScore"), dict) else score
    return MatchUpdate(
        event=str(payload.get("event") or ""),
        fixture_id=str(data.get("fixtureId") or ""),
        league_id=league_id,
        league_name=league.get("name"),
        home_team=home,
        away_team=away,
        home_score=_int(score.get("home")),
        away_score=_int(score.get("away")),
        prev_home=_int(prev.get("home")),
        prev_away=_int(prev.get("away")),
        status=data.get("status"),
        test=bool(data.get("test")),
        is_home=is_home,
        team=home if is_home else away,
        opponent=away if is_home else home,
    )


def find_goal(events: list[dict[str, Any]], update: MatchUpdate) -> dict[str, str] | None:
    """Scorer, assist and minute of the goal that made the current score, if listed yet.

    Goal rows carry the score after the goal ("0 - 1"), so the row is matched on it. For an
    own goal the scorer may sit on the other side's field, hence the fallback.
    """
    want = update.score_text.replace(" ", "")
    rows = [
        e
        for e in events or []
        if isinstance(e, dict)
        and "GOAL" in str(e.get("type") or "").upper()
        and str(e.get("score") or "").replace(" ", "") == want
    ]
    if not rows:
        return None
    row = rows[-1]
    side, other = ("home", "away") if update.is_home else ("away", "home")
    player = row.get(f"{side}Scorer") or row.get(f"{other}Scorer") or ""
    assist = row.get(f"{side}Assist") or ""
    return {
        "player": str(player),
        "assist": str(assist),
        "minute": str(row.get("time") or ""),
        "own_goal": not row.get(f"{side}Scorer") and bool(row.get(f"{other}Scorer")),
    }


def next_fixture(fixtures: list[dict[str, Any]], team_name: str, now_iso: str) -> dict[str, Any] | None:
    """Earliest not-finished fixture of the team (exact name), kicking off after now - 3 h."""
    target = team_name.strip().casefold()
    best = None
    for f in fixtures or []:
        if not isinstance(f, dict):
            continue
        names = {str(f.get("homeTeamName") or "").casefold(), str(f.get("awayTeamName") or "").casefold()}
        if target not in names:
            continue
        ko = str(f.get("kickoffUtc") or "")
        if not ko or str(f.get("matchStatus") or "").upper() in ("FINISHED", "CANCELLED", "POSTPONED"):
            continue
        if ko < now_iso:
            continue
        if best is None or ko < best["kickoffUtc"]:
            best = f
    return best

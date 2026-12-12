import hashlib
import hmac
import time

import pytest

from custom_components.goal_api.logic import (
    SignatureError,
    find_goal,
    next_fixture,
    parse_update,
    verify_signature,
)

TEAM = "Sporting CP"
TACA = "cmr77dvun00aerx06p2kmt5nl"


def payload(home, away, prev, score, event="goal.scored", league=TACA):
    return {
        "id": "x",
        "event": event,
        "data": {
            "fixtureId": "fx1",
            "homeTeam": home,
            "awayTeam": away,
            "league": {"id": league, "name": "Taça de Portugal"},
            "previousScore": {"home": prev[0], "away": prev[1]},
            "score": {"home": score[0], "away": score[1]},
            "status": "LIVE",
        },
    }


def test_dashboard_send_test_is_ignored():
    # the exact body GOAL API's "Send test" delivered
    p = {
        "createdAt": "2026-12-12T23:15:38.015Z",
        "data": {"awayTeam": "Sample United", "fixtureId": "000000", "homeTeam": "Test FC",
                 "league": {"id": TACA, "name": "Taça de Portugal"}, "matchDate": "2026-12-12",
                 "previousScore": {"away": 0, "home": 0}, "score": {"away": 0, "home": 1},
                 "status": "LIVE", "test": True},
        "event": "goal.scored", "id": "cmxl19go0dngjny06zdhuzcek",
    }
    assert parse_update(p, TEAM, {TACA}) is None


def test_away_goal_for_team():
    u = parse_update(payload("Gil Vicente", "Sporting CP", (0, 0), (0, 1)), TEAM, {TACA})
    assert u and not u.is_home and u.team_delta == 1 and u.opponent_delta == 0
    assert u.team == "Sporting CP" and u.opponent == "Gil Vicente" and u.score_text == "0 - 1"


def test_goal_against_and_correction():
    u = parse_update(payload("Sporting CP", "Benfica", (1, 0), (1, 1)), TEAM, {TACA})
    assert u.team_delta == 0 and u.opponent_delta == 1
    c = parse_update(payload("Sporting CP", "Benfica", (2, 1), (1, 1), "score.changed"), TEAM, {TACA})
    assert c.team_delta == -1


def test_similar_names_and_other_leagues_are_ignored():
    assert parse_update(payload("Sporting", "La Fama", (0, 0), (1, 0)), TEAM, None) is None  # Aruba
    assert parse_update(payload("Sporting Braga", "X", (0, 0), (1, 0)), TEAM, None) is None
    assert parse_update(payload("Sporting CP", "X", (0, 0), (1, 0), league="other"), TEAM, {TACA}) is None
    assert parse_update(payload("Sporting CP", "X", (0, 0), (1, 0), league="other"), TEAM, set()) is not None


EVENTS = [  # shape of GET /fixtures/{id}/events (Gil Vicente 0-4 Sporting CP, 12 Dec 2026)
    {"time": "49", "type": "GOAL", "homeScorer": None, "awayScorer": "R. Zalazar", "awayAssist": None, "score": "0 - 1"},
    {"time": "68", "type": "GOAL", "homeScorer": None, "awayScorer": "G. Inacio", "awayAssist": "E. Felicissimo", "score": "0 - 2"},
    {"time": "10", "type": "YELLOW_CARD", "score": None},
]


def test_find_goal_matches_score():
    u = parse_update(payload("Gil Vicente", "Sporting CP", (0, 1), (0, 2)), TEAM, None)
    g = find_goal(EVENTS, u)
    assert g == {"player": "G. Inacio", "assist": "E. Felicissimo", "minute": "68", "own_goal": False}
    late = parse_update(payload("Gil Vicente", "Sporting CP", (0, 2), (0, 3)), TEAM, None)
    assert find_goal(EVENTS, late) is None  # not listed yet


def test_own_goal_falls_back_to_other_side():
    u = parse_update(payload("Sporting CP", "Maritimo", (0, 0), (1, 0)), TEAM, None)
    g = find_goal([{"type": "GOAL", "time": "35", "homeScorer": None, "awayScorer": "X. Own", "score": "1 - 0"}], u)
    assert g["player"] == "X. Own" and g["own_goal"] is True


def test_signature():
    raw = '{"event":"goal.scored"}'
    t = int(time.time())
    sig = hmac.new(b"s3cret", f"{t}.{raw}".encode(), hashlib.sha256).hexdigest()
    verify_signature(raw, f"t={t},v1={sig}", "s3cret")
    with pytest.raises(SignatureError):
        verify_signature(raw, f"t={t},v1={sig}", "other")
    with pytest.raises(SignatureError):
        verify_signature(raw + " ", f"t={t},v1={sig}", "s3cret")
    with pytest.raises(SignatureError):
        verify_signature(raw, None, "s3cret")
    old = t - 3600
    sig_old = hmac.new(b"s3cret", f"{old}.{raw}".encode(), hashlib.sha256).hexdigest()
    with pytest.raises(SignatureError):
        verify_signature(raw, f"t={old},v1={sig_old}", "s3cret")


def test_next_fixture_skips_namesakes():
    fx = [
        {"id": "a", "kickoffUtc": "2026-12-12T22:30:00.000Z", "homeTeamName": "River Plate", "awayTeamName": "Sporting", "matchStatus": "SCHEDULED"},
        {"id": "b", "kickoffUtc": "2026-12-16T20:45:00.000Z", "homeTeamName": "Sporting CP", "awayTeamName": "Atletico CP", "matchStatus": "SCHEDULED"},
        {"id": "c", "kickoffUtc": "2026-12-22T20:45:00.000Z", "homeTeamName": "Estoril", "awayTeamName": "Sporting CP", "matchStatus": "SCHEDULED"},
    ]
    assert next_fixture(fx, TEAM, "2026-12-12T20:00:00")["id"] == "b"

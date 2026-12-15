"""Schedule normalization and last-known-good publication checks, entirely offline."""
from datetime import date
import json

import pytest

from app.sport_schedules import (collect_mlb, fixture, merge_game, mlb_game,
                                 nba_game, nhl_game, season_board)
from update_sports import SPORTS, TEAM_COUNTS, publish, season_year, validate


def baseball(detail, number=1):
    return {"gamePk": 88, "season": "2026", "officialDate": "2026-06-01",
            "gameDate": "2026-06-01T18:00:00Z", "gameNumber": number, "gameType": "R",
            "status": {"abstractGameState": "Final", "detailedState": detail, "startTimeTBD": number == 2},
            "teams": {"home": {"team": {"id": 10}, "score": 3},
                      "away": {"team": {"id": 20}, "score": 2}}}


def test_mlb_makeup_replaces_a_postponement_without_double_counting():
    def fetch(url):
        if "/teams?" in url:
            return {"teams": [{"id": i, "name": str(i), "abbreviation": str(i),
                               "division": {"name": "American League East"}} for i in [10, 20]]}
        return {"dates": [{"games": [baseball(status)]} for status in ["Postponed", "Final", "Postponed"]]}
    result = collect_mlb(2026, fetch)
    assert len(result["games"]) == 1
    assert result["games"][0]["status"] == "final"
    assert result["teams"][0]["group"] == "AL East"
    assert mlb_game(baseball("Cancelled"))["homeScore"] is None
    assert mlb_game(baseball("Suspended"))["status"] == "postponed"


def test_mlb_second_game_sorts_last_even_without_a_precise_start():
    games = [mlb_game(baseball("Final", n)) for n in [2, 1]]
    games[0]["id"] = "87"
    board = season_board("MLB", "2026", ("MLB", ""), [], games)
    assert [g["gameNumber"] for g in board["games"]] == [1, 2]
    assert board["games"][1]["start"] is None


@pytest.mark.parametrize("period", ["OT", "SO"])
def test_nhl_extra_periods_and_postponements(period):
    record = {"id": 400, "gameType": 2, "gameState": "OFF", "gameDate": "2026-11-30",
              "periodDescriptor": {"periodType": period}, "homeTeam": {"abbrev": "A", "score": 2},
              "awayTeam": {"abbrev": "B", "score": 1}}
    assert nhl_game(record)["overtime"]
    postponed = nhl_game({**record, "gameScheduleState": "PPD"})
    assert (postponed["status"], postponed["awayScore"]) == ("postponed", None)


def test_nba_cup_championship_is_separate_from_regular_games():
    comp = {"status": {"type": {"name": "STATUS_FINAL", "completed": True}, "period": 5},
            "notes": [{"headline": "NBA Cup Championship"}], "neutralSite": True,
            "date": "2026-12-16T01:00Z", "competitors": [
                {"id": "5", "homeAway": "away", "score": {"value": 117.0}},
                {"id": "6", "homeAway": "home", "score": {"value": 121.0}}]}
    event = {"id": "54", "seasonType": {"type": 2}, "competitions": [comp]}
    result = nba_game(event)
    assert (result["date"], result["homeScore"], result["phase"]) == ("2026-12-15", 121, "other")
    assert type(result["homeScore"]) is int
    assert result["overtime"] and result["neutralSite"]
    comp.update(notes=[{"headline": "NBA Cup Quarterfinal"}], timeValid=False)
    assert nba_game(event)["phase"] == "regular"
    assert nba_game(event)["start"] is None


def test_conflicting_results_are_rejected():
    game = fixture("A", None, 1, 2, "final", "regular", (4, 5), date="2026-12-01")
    by_id = {}
    merge_game(by_id, game)
    merge_game(by_id, {**game, "status": "live"})
    assert by_id["A"]["status"] == "final"
    for edit in [{"awayScore": 7}, {"home": "9"}]:
        with pytest.raises(ValueError, match="Conflicting"):
            merge_game(by_id, {**game, **edit})


@pytest.mark.parametrize("league,month", [("NBA", 10), ("NHL", 10), ("CFB", 8), ("MLB", 3)])
def test_rollover_and_published_snapshots(league, month):
    assert season_year(league, date(2027, month - 1, 28)) == 2026
    assert season_year(league, date(2027, month, 1)) == 2027
    board = json.loads((SPORTS / (league.lower() + ".json")).read_text(encoding="utf8"))
    assert sum(league != "CFB" or t["fbs"] or t["fcs"] for t in board["teams"]) == TEAM_COUNTS[league]
    validate(board, league)


def test_college_requires_both_subdivisions_and_complete_schedules():
    board = json.loads((SPORTS / "cfb.json").read_text(encoding="utf8"))
    fcs = next(t for t in board["teams"] if t["fcs"])
    missing = [g for g in board["games"] if fcs["id"] not in (g["home"], g["away"])]
    with pytest.raises(ValueError, match="Incomplete season schedule"):
        validate({**board, "games": missing}, "CFB")
    fcs["fcs"] = False
    with pytest.raises(ValueError, match="Incomplete FCS directory"):
        validate(board, "CFB")
    fcs["fbs"] = True
    with pytest.raises(ValueError, match="Incomplete FBS directory"):
        validate(board, "CFB")


def test_partial_or_regressing_results_leave_last_good_file_intact(tmp_path):
    board = json.loads((SPORTS / "nba.json").read_text(encoding="utf8"))
    game = board["games"][0]
    game.update(status="final", homeScore=101, awayScore=100)
    publish(board, "NBA", tmp_path)
    path = tmp_path / "nba.json"
    before = path.read_bytes()
    for changes in [{"status": "scheduled", "homeScore": None, "awayScore": None},
                    {"homeScore": 99.5}, {"homeScore": 100}, {"homeScore": True},
                    {"home": game["away"]}, {"status": "unconfirmed"}]:
        altered = {**board, "games": [{**game, **changes}, *board["games"][1:]]}
        with pytest.raises(ValueError):
            publish(altered, "NBA", tmp_path)
    for changes in [{"teams": board["teams"][1:]}, {"games": board["games"][:100]},
                    {"games": [game, *board["games"]]}, {"season": "2001"}]:
        with pytest.raises(ValueError):
            publish({**board, **changes}, "NBA", tmp_path)
    assert path.read_bytes() == before

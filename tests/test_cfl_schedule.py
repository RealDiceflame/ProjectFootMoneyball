import json
from types import SimpleNamespace

import pytest

from app.cfl_schedule import collect_cfl


def schedule_page(*games):
    """Small sample of the indexed JSON carried in the CFL schedule HTML."""
    clubs = [
        {"fields": {"pimsEntry": {"data": {
            "ID": 1, "abbreviation": "BC", "team_zone": "western",
            "region_label": "B.C.", "name": "Lions"}},
            "homeVenue": {"fields": {"pimsId": 13, "title": "BC Place"}}}},
        {"fields": {"pimsEntry": {"data": {
            "ID": 11, "abbreviation": "MTL", "team_zone": "eastern",
            "region_label": "MONTREAL", "name": "Alouettes"}}}},
    ]
    default = {"ID": 90, "season_id": 75, "kind": "regularSeason", "venue_id": 13,
               "home_team_id": 1, "away_team_id": 11,
               "start_at_local": "2026-08-13T19:30:00", "start_at": "2026-08-14T02:30:00+00:00"}
    data = {"teams-primary": {"teams": clubs},
            "page-schedule-primary": {"enrichedData": {"seasons": [{"year": 2026, "ID": 75}]}},
            "schedule-75-primary": {"fixtures": [default | game for game in games]}}
    values = [["ShallowReactive", 1], {"data": 2}, ["ShallowReactive", 3]]

    def add(value):
        index = len(values)
        values.append(value)
        if isinstance(value, dict):
            values[index] = {key: add(item) for key, item in value.items()}
        elif isinstance(value, list):
            values[index] = [add(item) for item in value]
        return index

    add(data)
    return f'<script id="__NUXT_DATA__" type="application/json">{json.dumps(values)}</script>'.encode()


def read(monkeypatch, *games, season=2026):
    def fetch(url, **kwargs):
        assert url == f"https://cfl.ca/schedule/{season}/"
        return SimpleNamespace(content=schedule_page(*games), raise_for_status=lambda: None)

    monkeypatch.setattr("app.cfl_schedule.requests.get", fetch)
    return collect_cfl(season)


def test_finals_preserve_local_date_scores_and_attribution(monkeypatch):
    board = read(monkeypatch, {"game_status": "Finished", "total_periods": 1,
                                "home_team_score": 30, "away_team_score": 27},
                 {"ID": 91, "kind": "greyCup", "game_status": "Finished",
                  "total_periods": 4, "home_team_score": 0, "away_team_score": 14})
    assert board["league"] == "CFL" and board["season"] == "2026"
    assert board["source"] == {"name": "CFL", "url": "https://cfl.ca/schedule/2026/"}
    assert board["teams"] == [
        {"id": "1", "abbr": "BC", "name": "BC Lions", "group": "West"},
        {"id": "11", "abbr": "MTL", "name": "Montreal Alouettes", "group": "East"}]
    regular, cup = board["games"]
    assert regular == {"id": "90", "date": "2026-08-13", "start": "2026-08-14T02:30:00+00:00",
                       "home": "1", "away": "11", "homeScore": 30, "awayScore": 27,
                       "status": "final", "phase": "regular", "overtime": True, "venue": "BC Place"}
    assert cup["phase"] == "playoffs" and not cup["overtime"] and cup["homeScore"] == 0


def test_future_live_and_playoff_placeholders(monkeypatch):
    board = read(monkeypatch, {}, {"ID": 91, "kind": "postSeason", "home_team_id": None,
                                  "start_at_local": None, "start_at": None},
                 {"ID": 92, "game_status": "InProgress", "total_periods": 1,
                  "home_team_score": 7, "away_team_score": 3},
                 {"ID": 93, "game_status": "Postponed", "home_team_score": 0, "away_team_score": 0})
    future, live, postponed = board["games"]
    assert future["status"] == "scheduled" and future["homeScore"] is future["awayScore"] is None
    assert live["status"] == "live" and not live["overtime"] and live["homeScore"] == 7
    assert postponed["status"] == "postponed" and postponed["awayScore"] is None


def test_missing_status_exception_is_specific_to_verified_opener(monkeypatch):
    opener = {"ID": 6582, "kind": "preseason", "home_team_id": 6, "away_team_id": 17,
              "start_at_local": "2026-05-18T13:00:00", "home_team_score": 20, "away_team_score": 15}
    assert read(monkeypatch, opener)["games"][0]["status"] == "final"
    with pytest.raises(ValueError, match="state"):
        read(monkeypatch, opener | {"ID": 6583})


@pytest.mark.parametrize("game,error", [
    ({"season_id": 74}, "season"),
    ({"home_team_id": None}, "participant"),
    ({"game_status": "Finished", "home_team_score": 31}, "score"),
    ({"game_status": "Unknown"}, "state"),
    ({"start_at": "2026-08-14T02:30:00"}, "zone"),
    ({"start_at": None, "start_at_local": None}, "date"),
])
def test_reject_invalid_results(monkeypatch, game, error):
    with pytest.raises(ValueError, match=error):
        read(monkeypatch, game)


def test_reject_unavailable_season(monkeypatch):
    with pytest.raises(ValueError, match="season"):
        read(monkeypatch, {}, season=2027)

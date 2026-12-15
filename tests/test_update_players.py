"""Offline player publication and archived NFL season checks."""
from copy import deepcopy
import json
import sys

import pytest

import update_players as publisher
from app import nfl_players, sport_spreads


NOW = "2026-12-15T20:00:00Z"
START = "2026-12-16T01:00:00Z"
SOURCE = {"name": "League", "url": "https://example.org/sports"}


def directory(league="NFL"):
    return {
        "schemaVersion": 1, "league": league, "season": "2026", "updatedAt": NOW,
        "source": SOURCE.copy(),
        "groups": [{"id": "defense", "label": "Defense",
                    "columns": [{"key": "sacks", "label": "SACK", "title": "Sacks"}]}],
        "players": [{"id": str(i), "name": "Same Name", "team": "SEA", "teamId": "SEA",
                     "position": "LB", "division": division,
                     "seasons": [{"season": "2026", "team": "SEA", "stats": {"defense": [0.5]}},
                                 {"season": "2025", "team": "LAR", "stats": {"defense": [None]}}]}
                    for i, division in enumerate(["fbs", "fcs"], 1)]}


def test_players_use_ids_and_require_both_college_subdivisions():
    players = directory("CFB")
    publisher.validate_players(players, "CFB")
    players["players"][0]["division"] = "fcs"
    with pytest.raises(ValueError):
        publisher.validate_players(players, "CFB")


@pytest.mark.parametrize("bad", [
    "id", "empty", "group", "column", "season", "future", "unknown", "length", "nan", "boolean",
    "timezone", "source", "credentials", "league",
])
def test_invalid_player_directories_are_rejected(bad):
    data = directory()
    people = data["players"]
    group = data["groups"][0]
    stats = people[0]["seasons"][0]["stats"]
    if bad == "id":
        people[0]["id"] = people[1]["id"]
    elif bad == "empty":
        people.clear()
    elif bad == "group":
        data["groups"].append(deepcopy(group))
    elif bad == "column":
        group["columns"].append(group["columns"][0].copy())
    elif bad == "season":
        people[0]["seasons"][1]["season"] = "2026"
    elif bad == "future":
        people[0]["seasons"][0]["season"] = "2027"
    elif bad == "unknown":
        stats["other"] = [0]
    elif bad == "length":
        stats["defense"].append(2)
    elif bad == "nan":
        stats["defense"] = [float("nan")]
    elif bad == "boolean":
        stats["defense"] = [True]
    elif bad == "timezone":
        data["updatedAt"] = NOW[:-1]
    elif bad == "source":
        data["source"]["url"] = "javascript:alert(0)"
    elif bad == "credentials":
        data["source"]["url"] = "https://user:password@example.org/stats"
    else:
        data["league"] = "MLB"
    with pytest.raises(ValueError):
        publisher.validate_players(data, "NFL")


@pytest.fixture
def nfl_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(publisher, "DATA", tmp_path)
    (tmp_path / "game_stats").mkdir()
    for year in ("2025", "2026"):
        publisher.save(tmp_path / "game_stats" / year / "summary.json", {
            "periods": {"all": {"leaders": {"passing_yards": [{"player_id": "1"}]}}}})


def test_featured_college_players_use_separate_leader_tables(tmp_path, monkeypatch):
    monkeypatch.setattr(publisher, "DATA", tmp_path)
    publisher.save(tmp_path / "sports/cfb.json", {
        "teams": [
            {"id": "a", "fbs": True, "fcs": False, "name": "FBS school"},
            {"id": "b", "fbs": False, "fcs": True, "name": "FCS school"},
            {"id": "c", "fbs": False, "fcs": False, "name": "Other opponent"}],
        "leaders": {"categories": [{"rows": [{"id": "1"}]}]},
        "fcsLeaders": {"categories": [{"rows": [{"id": "2"}]}]},
    })
    players = directory("CFB")
    publisher.add_directory_context(players)
    assert players["teams"] == {"a": "FBS school", "b": "FCS school"}
    assert players["featured"] == {"fbs": "1", "fcs": "2"}


@pytest.mark.parametrize("failure", ["coverage", "season", "nonfinite"])
def test_failed_player_refresh_preserves_last_valid_file(tmp_path, monkeypatch, nfl_directory, failure):
    path = tmp_path / "players/nfl.json"
    previous = directory()
    publisher.save(path, previous)
    original = path.read_bytes()
    replacement = deepcopy(previous)
    if failure == "coverage":
        replacement["players"].pop()
    elif failure == "season":
        replacement["season"] = "2025"
        for person in replacement["players"]:
            person["seasons"].pop(0)
    else:
        replacement["players"][0]["seasons"][0]["stats"]["defense"] = [float("inf")]
    monkeypatch.setattr(nfl_players, "collect_nfl_players", lambda: replacement)
    with pytest.raises(ValueError):
        publisher.refresh_players("NFL")
    assert path.read_bytes() == original
    assert not path.with_suffix(".json.tmp").exists()


def fixtures():
    boards = {league: {"games": []} for league in publisher.LEAGUES if league != "NFL"}
    boards["MLB"]["games"] = [
        {"id": "one", "home": "109", "away": "145", "start": START, "status": "scheduled"},
        {"id": "two", "home": "109", "away": "145", "start": "2026-12-16T05:00:00Z", "status": "scheduled"},
    ]
    nfl = {"games": [{"game_id": "2026_15_WAS_LA", "kickoff": "2026-12-15T20:00:00-05:00",
                      "home": "LA", "away": "WAS"}]}
    data = {"schemaVersion": 1, "updatedAt": NOW, "sources": [SOURCE.copy()],
            "leagues": {league: {} for league in publisher.LEAGUES}}
    data["leagues"]["NFL"]["2026_15_WAS_LA"] = {
        "home": "LA", "away": "WAS", "start": START, "homeSpread": -2.75,
        "books": [{"name": "Book One", "homeSpread": -2.5, "updatedAt": NOW},
                  {"name": "Book Two", "homeSpread": -3, "updatedAt": None}]}
    data["leagues"]["MLB"]["one"] = {
        "home": "109", "away": "145", "start": START, "homeSpread": 1.5,
        "books": [{"name": "Book One", "homeSpread": 1.5, "updatedAt": None}]}
    return data, boards, nfl


def test_spreads_support_nfl_offset_kickoffs_and_single_book_run_lines():
    data, boards, nfl = fixtures()
    publisher.validate_spreads(data, boards, nfl)
    nfl["games"][0]["kickoff"] = "2026-12-15T21:00:00-05:00"
    with pytest.raises(ValueError):
        publisher.validate_spreads(data, boards, nfl)


@pytest.mark.parametrize("bad", [
    "doubleheader", "reversed", "started", "status", "duplicate", "nan", "average",
    "empty", "timestamp", "source", "league", "future", "stale", "too far",
])
def test_invalid_spreads_are_rejected(bad):
    data, boards, nfl = fixtures()
    baseball = data["leagues"]["MLB"]
    line = data["leagues"]["NFL"]["2026_15_WAS_LA"]
    if bad == "doubleheader":
        baseball["two"] = baseball.pop("one")
    elif bad == "reversed":
        line.update(home="WAS", away="LA")
    elif bad == "started":
        data["updatedAt"] = START
    elif bad == "status":
        boards["MLB"]["games"][0]["status"] = "postponed"
    elif bad == "duplicate":
        line["books"][1]["name"] = "book ONE "
    elif bad == "nan":
        line["books"][0]["homeSpread"] = float("nan")
    elif bad == "average":
        line["homeSpread"] = -2.5
    elif bad == "empty":
        line["books"].clear()
    elif bad == "timestamp":
        line["books"][0]["updatedAt"] = NOW[:-1]
    elif bad == "stale":
        line["books"][0]["updatedAt"] = "2026-12-14T03:00:00Z"
    elif bad == "future":
        line["books"][0]["updatedAt"] = START
    elif bad == "too far":
        line["start"] = nfl["games"][0]["kickoff"] = "2026-12-22T20:00:01Z"
    elif bad == "source":
        data["sources"][0]["url"] = "http://example.org"
    else:
        del data["leagues"]["CFB"]
    with pytest.raises(ValueError):
        publisher.validate_spreads(data, boards, nfl)


def test_failed_spreads_preserve_file_do_not_leak_keys_and_allow_player_updates(tmp_path, monkeypatch, capsys, nfl_directory):
    monkeypatch.setenv("SPREADS_API_KEY", "example-private-value")
    data, boards, nfl = fixtures()
    path = tmp_path / "players/spreads.json"
    publisher.save(path, data)
    original = path.read_bytes()
    for key, board in boards.items():
        publisher.save(tmp_path / "sports" / (key.lower() + ".json"), board)
    publisher.save(tmp_path / "nfl_odds.json", nfl)
    calls = []

    def fail(boards, nfl, *, api_key):
        calls.append(api_key)
        raise ValueError("URL with " + api_key)

    monkeypatch.setattr(sport_spreads, "collect_spreads", fail)
    monkeypatch.setattr(nfl_players, "collect_nfl_players", directory)
    monkeypatch.setattr(sys, "argv", ["update_players.py", "spreads", "NFL", "spreads"])
    assert publisher.main() == 1
    assert calls == ["example-private-value"]
    output = capsys.readouterr()
    assert "example-private-value" not in output.err + output.out
    assert path.read_bytes() == original
    refreshed = json.loads((tmp_path / "players/nfl.json").read_bytes())
    assert refreshed["players"] == directory()["players"]
    assert refreshed["featured"] == {"nfl": "1"}
    assert refreshed["teams"]["OAK"] == "Oakland Raiders"


def archive(folder, games):
    seasons = {}
    for game_id, home, away, rows in games:
        year = int(game_id[:4])
        index = seasons.setdefault(year, {"season": year, "games": {}})
        index["games"][game_id] = {"home": home, "away": away, "player_rows": len(rows)}
        records = [{"game_id": game_id, "season_type": "REG", "season": year,
                    "team": home, "player_display_name": "Same Name", "player_name": "S.Name",
                    "position": "LB", **row} for row in rows]
        columns = sorted(set().union(*(record.keys() for record in records)))
        publisher.save(folder / str(year) / (game_id + ".json"), {
            "season": year, "game": {"game_id": game_id}, "player_columns": columns,
            "players": [[record.get(key) for key in columns] for record in records]})
    for year, index in seasons.items():
        publisher.save(folder / str(year) / "index.json", index)
    publisher.save(folder / "index.json", {"current_season": max(seasons), "seasons": sorted(seasons, reverse=True)})


def test_nfl_trades_season_history_defense_sums_and_longest_kicks(tmp_path):
    # Out-of-order fixtures also verify that the last club follows game order.
    archive(tmp_path, [
        ("2026_10_DEN_LA", "LA", "DEN", [
            {"player_id": "a", "def_sacks": 1, "def_tackles_solo": 6, "def_interceptions": 1, "def_tds": 1},
            {"player_id": "b", "position": "K", "fg_made": 1, "fg_att": 2, "fg_long": 33, "pt_long": 60},
        ]),
        ("2026_02_LA_SEA", "SEA", "LA", [
            {"player_id": "a", "def_sacks": 0.5, "def_tackles_solo": 3, "def_interceptions": 0, "def_tds": 0},
            {"player_id": "b", "team": "LA", "position": "K", "fg_made": 2, "fg_att": 2,
             "fg_long": 58, "fg_made_50_59": 1, "pt_long": 48},
            {"player_id": None, "def_tds": 1}, {"player_id": "inactive", "def_sacks": 0},
        ]),
        ("2025_01_SF_SEA", "SEA", "SF", [
            {"player_id": "a", "def_sacks": 3, "def_interceptions": 0},
        ]),
    ])
    data = nfl_players.collect_nfl_players(tmp_path)
    publisher.validate_players(data, "NFL")
    assert data["season"] == "2026"
    profiles = {p["id"]: p for p in data["players"]}
    assert set(profiles) == {"a", "b"}
    a, b = profiles["a"], profiles["b"]
    assert a["teamId"] == a["team"] == "LA"
    assert [(s["season"], s["team"]) for s in a["seasons"]] == [("2026", "SEA / LA"), ("2025", "SEA")]
    assert a["seasons"][0]["stats"] == {"defense": [9, None, None, 1.5, None, 1, None, None, 1]}
    assert a["seasons"][1]["stats"]["defense"][3] == 3
    assert b["seasons"][0]["stats"]["kicking"] == [3, 4, 58, 1, None, None]
    assert b["seasons"][0]["stats"]["punting"] == [None, None, None, 60]


@pytest.mark.parametrize("bad", [
    {"season_type": "POST"}, {"season": 2025}, {"game_id": "another"}, {"team": "NYJ"},
    {"player_id": "a"}, {"def_sacks": True}, {"def_sacks": "2"},
])
def test_nfl_rejects_wrong_game_or_bad_player_stat(tmp_path, bad):
    archive(tmp_path, [("2026_01_SF_SEA", "SEA", "SF", [
        {"player_id": "a", "def_sacks": 1}, {"player_id": "b", "def_sacks": 1, **bad}])])
    with pytest.raises(ValueError):
        nfl_players.collect_nfl_players(tmp_path)

import json
from urllib.parse import parse_qs, urlparse

import pytest

from app.mlb_cfl_leaders import collect_cfl_leaders, collect_mlb_leaders


def mlb_feed(url, **overrides):
    params = parse_qs(urlparse(url).query)
    assert params["season"] == ["2026"] and params["gameType"] == ["R"]
    assert params["sportId"] == ["1"] and params["hydrate"] == ["team"]
    group = params["statGroup"][0]
    assert ("strikeouts" in params["leaderCategories"][0]) == (group == "pitching")
    # MLB may return more than ten when the last players are tied.
    players = [{"person": {"id": i, "fullName": f"Player {i}"},
                "team": {"abbreviation": "MIL"}, "season": "2026",
                "sport": {"id": 1}, "value": str(max(10, 20 - i))}
               for i in range(1, 12)]
    sections = [{"season": "2026", "gameType": {"id": "R"}, "leaderCategory": field,
                 "statGroup": group, "leaders": players, **overrides}
                for field in reversed(params["leaderCategories"][0].split(","))]
    return json.dumps({"leagueLeaders": sections}).encode()


def test_mlb_leaders_preserve_source_ties_and_distinguish_pitching():
    board = collect_mlb_leaders(2026, fetch=mlb_feed)
    assert board["source"]["name"] == "MLB"
    assert [item["unit"] for item in board["categories"]] == ["HR", "RBI", "SB", "SO", "W"]
    for item in board["categories"]:
        assert [row["id"] for row in item["rows"]] == [str(i) for i in range(1, 11)]
        assert item["rows"][0] == {"id": "1", "name": "Player 1", "team": "MIL", "value": 19}


@pytest.mark.parametrize("change", [{"season": "2025"}, {"gameType": {"id": "P"}},
                                    {"statGroup": "pitching"}, {"leaders": []}])
def test_mlb_rejects_wrong_or_incomplete_feed(change):
    with pytest.raises(ValueError):
        collect_mlb_leaders(2026, fetch=lambda url: mlb_feed(url, **change))


def cfl_page(url, *, season=2026, duplicate=False):
    group = url.split("/")[-2]
    assert url == f"https://stats.cfl.ca/stats/players/{group}/2026"
    values = [["ShallowReactive", 1], {"data": 2}, ["ShallowReactive", 3],
              {f"player-stats-{group}-{season}-all": 4}, []]

    def add(value):
        values.append(value)
        return len(values) - 1

    for i in range(12):
        row = {"player_id": 42 if duplicate else i + 1, "team": "SSK",
               "firstname": "Trevor", "lastname": "HARRIS",
               "passesSucceededYards": 100 * i, "receptionsYards": i - 1,
               "rushingYards": 3 * i, "tackles": i, "tacklesSolo": i - 1}
        if i:
            row["sacks"] = i
        values[4].append(add({key: add(value) for key, value in row.items()}))
    return f'<script id="__NUXT_DATA__" type="application/json">{json.dumps(values)}</script>'.encode()


def test_cfl_sorts_full_tables_with_omitted_stats_and_negative_yards():
    board = collect_cfl_leaders(2026, fetch=cfl_page)
    assert board["source"]["name"] == "CFL"
    assert [c["rows"][0]["value"] for c in board["categories"]] == [1100, 33, 10, 11, 11]
    assert all(len(c["rows"]) == 10 for c in board["categories"])
    assert board["categories"][0]["rows"][0] == {
        "id": "12", "team": "SSK", "name": "Trevor Harris", "value": 1100}


@pytest.mark.parametrize("feed", [lambda url: cfl_page(url, season=2025),
                                  lambda url: cfl_page(url, duplicate=True),
                                  lambda url: b"<html>Unavailable</html>"])
def test_cfl_rejects_incomplete_season_and_duplicate_players(feed):
    with pytest.raises(ValueError):
        collect_cfl_leaders(2026, fetch=feed)

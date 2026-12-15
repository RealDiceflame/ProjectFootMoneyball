import json
from urllib.parse import parse_qs, urlparse

import pytest

from app.mlb_cfb_leaders import CFB_CATEGORIES, collect_cfb_leaders, collect_mlb_leaders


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


def college_feed(url, *, error=None, group=80):
    prefix = "https://sports.core.api.espn.com/v2/sports/football/leagues/college-football/seasons/2026"
    if "statistics?" in url:
        players = [{"athlete": {"id": str(i), "displayName": f"Player {i}"},
                    "team": {"id": "99" if error == "team" and i == 1 else "20", "abbreviation": "A"},
                    "value": 999} for i in range(11)]
        # The summary includes FCS and values from outside the selected phase.
        return json.dumps({"season": {"year": 2025 if error == "year" else 2026},
                           "stats": {"categories": [{"leaders": players}]}})
    path = prefix + f"/types/2/groups/{group}/leaders"
    assert url == path + "?limit=10"
    rows = [{"athlete": {"$ref": prefix + f"/athletes/{i}?lang=en"},
             "team": {"$ref": prefix + "/teams/20"}, "value": 16.5-i} for i in range(1, 11)]
    if error == "player":
        rows[0]["athlete"]["$ref"] = prefix.replace("2026", "2025") + "/athletes/1"
    if error == "duplicate":
        rows[1] = rows[0]
    return json.dumps({"$ref": path if error != "division" else path.replace("/80/", "/81/"),
                       "type": "season", "categories": [{"name": key, "leaders": rows} for key in CFB_CATEGORIES]})


@pytest.mark.parametrize("division,group", [("FBS", 80), ("FCS", 81)])
def test_college_uses_subdivision_totals_and_matches_names_by_team_and_player(division, group):
    leaders = collect_cfb_leaders(2026, lambda url: college_feed(url, group=group), division=division)["categories"]
    assert len(leaders) == 10
    assert all(len(category["rows"]) == 10 for category in leaders)
    assert leaders[0]["rows"][0] == {"id": "1", "team": "A", "teamId": "20", "name": "Player 1", "value": 15.5}


@pytest.mark.parametrize("error", ["year", "team", "player", "division", "duplicate"])
def test_college_rejects_inconsistent_feeds(error):
    with pytest.raises((KeyError, ValueError)):
        collect_cfb_leaders(2026, lambda url: college_feed(url, error=error))

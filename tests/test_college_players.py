"""College player feed checks with disconnected season and athlete fixtures."""
from copy import deepcopy
from urllib.parse import parse_qs, urlsplit

import pytest

from app import college_players as source


BOARD = {"league": "CFB", "season": "2026",
         "games": [{"status": "final", "home": "11", "away": "22"} for _ in range(12)], "teams": [
    {"id": "11", "name": "State", "abbr": "ST", "fbs": True, "fcs": False},
    {"id": "22", "name": "College", "abbr": "CO", "fbs": False, "fcs": True},
]}


def totals(pid, year=2026, phase=2):
    root = f"https://sports.core.api.espn.com{source._ROWS}/{year}"
    return {
        "$ref": f"{root}/types/{phase}/athletes/{pid}/statistics/0?lang=en",
        "athlete": {"$ref": f"{root}/athletes/{pid}?lang=en"},
        "splits": {"categories": [
            {"name": "general", "stats": [{"name": "gamesPlayed", "value": 12.0}]},
            {"name": "passing", "stats": [{"name": "passingYards", "value": 80.0},
                                           {"name": "interceptions", "value": 0.0}]},
            {"name": "receiving", "stats": [{"name": "receptions", "value": 0.0}]},
            {"name": "rushing", "stats": [{"name": "rushingYards", "value": -5.0}]},
            {"name": "defensive", "stats": [{"name": "sacks", "value": 2.5}]},
            {"name": "defensiveInterceptions", "stats": [{"name": "interceptions", "value": 3.0}]},
        ]},
    }


def fetch(url):
    parsed = urlsplit(url)
    q = {k: v[0] for k, v in parse_qs(parsed.query).items()}
    division = q.get("conference") or q.get("groupId") or q["group"]
    club = BOARD["teams"][int(division) - 80]
    year = int(q.get("season") or parsed.path.split("/seasons/")[1].split("/")[0])
    if parsed.path.endswith("/standings"):
        team = {"id": club["id"], "displayName": club["name"], "abbreviation": club["abbr"]}
        return {"season": {"year": year}, "children": [
            {"name": "East", "standings": {"entries": [{"team": team}]}}]}
    # Player 1 transferred from FCS to FBS, while 2 and 3 remained with their schools.
    ids = ["2" if division == "80" else "3"]
    if (division == "80") == (year == 2026):
        ids.append("1")
    if year == 2024:
        ids.append("4" if division == "80" else "5")
    pages = (len(ids) + source._LIMIT - 1) // source._LIMIT
    page = int(q["page"])
    start = (page - 1) * source._LIMIT
    part = ids[start:start + source._LIMIT]
    phase = 2 if year == 2026 else 3
    if "conference" in q:
        assert q["isqualified"] == "false" and int(q["seasontype"]) == phase
        return {"requestedSeason": {"year": year}, "pagination": {
            "count": len(ids), "page": page, "pages": pages, "limit": source._LIMIT},
            "athletes": [{"athlete": {"id": pid, "displayName": "Same Name", "teamId": club["id"],
                                      "position": {"abbreviation": "QB"}}} for pid in part]}
    assert f"/types/{phase}/" in parsed.path
    return {"count": len(ids), "pageIndex": page, "pageCount": pages, "pageSize": source._LIMIT,
            "items": [totals(pid, year, phase) for pid in reversed(part)]}


def test_transfers_follow_ids_not_names_and_keep_prior_subdivision(monkeypatch):
    monkeypatch.setattr(source, "_LIMIT", 2)
    result = source.collect_college_players(BOARD, fetch=fetch)
    players = {p["id"]: p for p in result["players"]}
    assert len(players) == 5
    assert players["1"]["team"] == "ST" and players["1"]["division"] == "fbs"
    assert [(s["season"], s["teamId"], s["division"]) for s in players["1"]["seasons"]] == [
        ("2026", "11", "fbs"), ("2025", "22", "fcs"), ("2024", "22", "fcs")]
    assert players["5"]["seasons"][0]["season"] == "2024"
    assert result["teams"] == {"11": "State", "22": "College"}


def test_refresh_reuses_complete_years_without_mutating_previous_data():
    prior = source.collect_college_players(BOARD, fetch=fetch)
    saved = deepcopy(prior)
    calls = []

    def live(url):
        assert "2026" in url
        calls.append(url)
        return fetch(url)

    new = source.collect_college_players(BOARD, previous=prior, fetch=live)
    assert len(calls) == 4
    assert new["players"] == prior["players"] and prior == saved


def test_partial_lines_preserve_zero_negative_and_fractional_values():
    _, stats = source._totals(totals(1), 2026, 2)
    assert stats["defensive"] == [None, None, None, 2.5, 3, None]
    assert stats["passing"] == [None, None, 80, None, 0, None]
    assert stats["rushing"][1] == -5
    assert "receiving" not in stats


def test_inconsistent_appearance_count_cannot_be_credited_to_one_school():
    def merged(url):
        data = fetch(url)
        if "items" in data and "/2026/" in url:
            for row in data["items"]:
                if "/athletes/1/" in row["$ref"]:
                    row["splits"]["categories"][0]["stats"][0]["value"] = 13
        return data

    result = source.collect_college_players(BOARD, fetch=merged)
    player = next(p for p in result["players"] if p["id"] == "1")
    assert [s["season"] for s in player["seasons"]] == ["2025", "2024"]
    assert player["teamId"] == "22"


@pytest.mark.parametrize("error", ["year", "phase", "athlete", "nan", "duplicate", "missing", "school", "wrongid"])
def test_rejects_inconsistent_pages_before_replacing_both_subdivisions(error):
    def broken(url):
        data = fetch(url)
        if "items" in data:
            sample = data["items"][0]
            if error == "year":
                sample["$ref"] = sample["$ref"].replace("/2024/", "/2022/")
            if error == "phase":
                sample["$ref"] = sample["$ref"].replace("/types/3/", "/types/1/")
            if error == "athlete":
                sample["athlete"] = totals("999")["athlete"]
            if error == "nan":
                sample["splits"]["categories"][1]["stats"][0]["value"] = float("nan")
            if error == "missing":
                data["items"].pop()
            if error == "duplicate":
                data["items"][0] = data["items"][-1]
        elif "athletes" in data:
            if error == "school":
                for row in data["athletes"]:
                    row["athlete"]["teamId"] = "unknown"
            if error == "wrongid":
                data["athletes"][0]["athlete"]["id"] = "998"
        return data

    with pytest.raises(ValueError):
        source.collect_college_players(BOARD, fetch=broken)

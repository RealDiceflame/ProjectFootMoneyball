"""Offline checks for regular-season pro profiles and history."""
from urllib.parse import parse_qs, urlsplit

import pytest

from app.pro_players import collect_pro_players


def board(league):
    codes = ("AAA", "BBB")
    teams = [{"id": code if league == "NHL" else str(i), "abbr": code, "abbreviation": code}
             for i, code in enumerate(codes, 1)]
    return {"league": league, "season": "2026" if league == "MLB" else "2026–27", "teams": teams}


def sample_stats(data, profile, year=0):
    season = profile["seasons"][year]
    return {column["key"]: value for group in data["groups"] if group["id"] in season["stats"]
            for column, value in zip(group["columns"], season["stats"][group["id"]], strict=True)}


def nba(url):
    q = parse_qs(urlsplit(url).query)
    end = int(q["season"][0])
    assert q["seasontype"] == ["2"] and q["sort"] == ["general.gamesPlayed:desc"]
    assert q["isqualified"] == ["false"]
    # The source can reorder categories and fields independently.
    fields = {"general": {"avgMinutes": "21.1", "gamesPlayed": "15", "avgRebounds": "4.5"},
              "offensive": {"avgAssists": "4.1", "avgPoints": "12.3", "avgTurnovers": "1.4",
                            "points": "185", "fieldGoalsMade": "65", "fieldGoalPct": "50.0",
                            "fieldGoalsAttempted": "130", "threePointFieldGoalsMade": "0",
                            "threePointFieldGoalPct": "0.0", "threePointFieldGoalsAttempted": "0",
                            "freeThrowsMade": "55", "freeThrowPct": "91.7", "freeThrowsAttempted": "60"},
              "defensive": {"avgBlocks": "1.1", "avgSteals": "2.4"}}
    ids = (3, 4) if end == 2025 else (3,)
    players = [{"athlete": {"id": str(i), "displayName": "Same Name", "position": {"abbreviation": "G"},
                            "debutYear": 2024, "teamId": "2" if end == 2027 else "1",
                            "teams": board("NBA")["teams"] if end == 2027 else board("NBA")["teams"][:1]},
                "categories": [{"name": key, "totals": list(values.values())}
                               for key, values in reversed(fields.items())]} for i in ids]
    return {"requestedSeason": {"year": end, "type": {"type": 2}},
            "pagination": {"pages": 1, "count": len(players)},
            "categories": [{"name": k, "names": list(v)} for k, v in fields.items()], "athletes": players}


def test_basketball_seasons_use_ending_year_and_identity_survives_trade_and_same_names():
    data = collect_pro_players(board("NBA"), fetch=nba)
    player, other = data["players"]
    assert player["id"] == "3" and other["id"] == "4" and len(other["seasons"]) == 1
    assert player["position"] == "G" and player["bio"] == "NBA debut 2024"
    assert (player["teamId"], player["team"]) == ("2", "BBB")
    assert [(s["season"], s["team"]) for s in player["seasons"]] == [
        ("2026–27", "AAA / BBB"), ("2025–26", "AAA"), ("2024–25", "AAA")]
    stats = sample_stats(data, player)
    assert stats["avgAssists"] == 4.1 and stats["avgPoints"] == 12.3
    assert stats["threePointFieldGoalPct"] is None and stats["threePointFieldGoalsMade"] == 0


def mlb(url):
    q = parse_qs(urlsplit(url).query)
    assert q["gameType"] == ["R"] and q["playerPool"] == ["All"]
    role = q["group"][0]
    if role == "hitting":
        team = board("MLB")["teams"][0]
        stats = {"gamesPlayed": 120, "atBats": 400, "hits": 135, "runs": 80, "homeRuns": 19,
                 "rbi": 44, "stolenBases": 6, "avg": ".338", "ops": ".958"}
    else:
        team = board("MLB")["teams"][1]
        stats = {"gamesPlayed": 1, "wins": 0, "losses": 0, "saves": 0, "inningsPitched": "0.0",
                 "outs": 0, "strikeOuts": 0, "era": "-.--", "whip": "-.--"}
    row = {"season": q["season"][0], "sport": {"id": 1}, "numTeams": 1, "team": team, "stat": stats,
           "player": {"id": 1234, "fullName": "Two Way", "primaryPosition": {"abbreviation": "TWP"},
                      "batSide": {"description": "Left"}, "pitchHand": {"description": "Right"}}}
    return {"stats": [{"type": {"displayName": "season"}, "group": {"displayName": role},
                       "playerPool": "ALL", "totalSplits": 1, "splits": [row]}]}


def test_two_way_player_has_one_profile_and_two_stat_groups_without_invented_rates():
    data = collect_pro_players(board("MLB"), fetch=mlb)
    player, = data["players"]
    assert player["id"] == "1234" and player["position"] == "TWP"
    assert player["team"] == "AAA" and player["seasons"][0]["team"] == "AAA / BBB"
    assert player["bio"] == "Bats left · Throws right"
    assert [s["season"] for s in player["seasons"]] == ["2026", "2025", "2024"]
    stats = sample_stats(data, player)
    assert stats["avg"] == .338 and stats["homeRuns"] == 19
    assert stats["era"] is None and stats["whip"] is None and stats["wins"] == 0


def nhl(url):
    q = parse_qs(urlsplit(url).query)
    assert q["sort"] == ["playerId"]
    exp = q["cayenneExp"][0]
    assert exp.endswith("and gameTypeId=2")
    year = int(exp.split("=")[1].split()[0])
    offset = int(q["start"][0])
    if "/skater/" in url:
        return {"total": 2, "data": [{"seasonId": year, "playerId": 41 + offset, "skaterFullName": "Skater",
                                     "positionCode": "D", "teamAbbrevs": "AAA,BBB", "gamesPlayed": 35,
                                     "goals": 4, "assists": 11, "points": 15, "ppGoals": 1, "gameWinningGoals": 1,
                                     "shots": 81, "plusMinus": -2, "penaltyMinutes": 10, "shootsCatches": "L"}]}
    return {"total": 1, "data": [{"seasonId": year, "playerId": 44, "goalieFullName": "Goalie",
                                 "teamAbbrevs": "AAA", "gamesPlayed": 20, "wins": 10, "losses": 6, "otLosses": 4,
                                 "saves": 570, "savePct": .91913, "goalsAgainstAverage": 2.5155, "shutouts": 3}]}


def test_hockey_reads_all_pages_keeps_signed_stats_and_separates_goalies():
    data = collect_pro_players(board("NHL"), fetch=nhl)
    players = {p["id"]: p for p in data["players"]}
    assert set(players) == {"41", "42", "44"}
    skater = players["42"]
    assert skater["team"] == "BBB" and skater["teamId"] == "BBB"
    assert sample_stats(data, skater)["plusMinus"] == -2 and skater["bio"] == "Shoots left"
    goalie = players["44"]
    stats = sample_stats(data, goalie)
    assert goalie["position"] == "G" and "plusMinus" not in stats
    assert stats["savePct"] == .919 and stats["goalsAgainstAverage"] == 2.52


@pytest.mark.parametrize("league,feed,corrupt", [
    ("NBA", nba, lambda d: d["pagination"].update(pages=2)),
    ("NBA", nba, lambda d: d["requestedSeason"].update(year=1998)),
    ("NBA", nba, lambda d: d["athletes"][0]["categories"][0]["totals"].append("5")),
    ("MLB", mlb, lambda d: d["stats"][0].update(totalSplits=12)),
    ("MLB", mlb, lambda d: d["stats"][0]["splits"][0].update(season="1984")),
    ("MLB", mlb, lambda d: d["stats"][0]["splits"][0]["stat"].update(rbi="NaN")),
    ("NHL", nhl, lambda d: d["data"].clear()),
    ("NHL", nhl, lambda d: d["data"][0].update(playerId=41)),
    ("NHL", nhl, lambda d: d["data"][0].update(seasonId=20252026)),
    ("NHL", nhl, lambda d: d["data"][0].update(teamAbbrevs="UNKNOWN")),
])
def test_profile_collection_rejects_partial_or_inconsistent_feeds(league, feed, corrupt):
    def invalid(url):
        data = feed(url)
        corrupt(data)
        return data

    with pytest.raises(ValueError):
        collect_pro_players(board(league), fetch=invalid)

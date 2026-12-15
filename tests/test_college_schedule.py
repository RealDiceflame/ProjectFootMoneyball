from urllib.parse import parse_qs, urlsplit

import pytest

from app.college_schedule import _game, _schools, _without_replaced_postponements, collect_cfb


def team(key):
    return {"id": str(key), "abbreviation": f"T{key}", "displayName": f"School {key}"}


def standings(group_id="80"):
    def group(*keys):
        return {"standings": {"entries": [{"team": team(key)} for key in keys]}}

    if group_id == "81":
        return {"season": {"year": 2026}, "children": [
            {"name": "Southwestern Athletic Conference", "children": [group(99), group(98)]},
        ]}
    return {"season": {"year": 2026}, "children": [
        {"name": "Sun Belt Conference", "children": [group(1), group(2)]},
        {"name": "American Conference", **group(349, 2426)},
    ]}


def event(game_id, home, away, *, week=1, period=2, title="", final=True):
    status = {"name": "STATUS_FINAL" if final else "STATUS_SCHEDULED",
              "state": "post" if final else "pre", "completed": final}
    return {
        "id": game_id, "date": "2027-01-02T01:30Z" if period == 3 else "2026-09-02T00:30Z",
        "season": {"year": 2026, "type": period}, "week": {"number": week},
        "competitions": [{
            "competitors": [
                {"team": team(away), "homeAway": "away", "score": "0"},
                {"team": team(home), "homeAway": "home", "score": "19" if final else "0"},
            ],
            "neutralSite": bool(title), "conferenceCompetition": True,
            "status": {"type": status, "period": 5 if final else 0},
            "notes": [{"type": "event", "headline": title}] if title else [],
            "venue": {"fullName": "University Field"},
        }],
    }


def feed(url):
    query = parse_qs(urlsplit(url).query)
    if "/standings" in url:
        assert query["season"] == ["2026"] and query["group"][0] in ("80", "81")
        return standings(query["group"][0])
    assert query["groups"][0] in ("80", "81") and query["dates"] == ["2026"]
    week, period = int(query["week"][0]), int(query["seasontype"][0])
    non_fbs = event(10, 1, 99)
    non_fbs["competitions"][0]["conferenceCompetition"] = False
    events = {
        (2, 1): [non_fbs, event(11, 1, 2)],
        (2, 2): [event(12, 349, 2426, week=2), event(13, 1, 2, week=2, title="Sun Belt Championship")],
        (3, 1): [event(14, 1, 349, period=3, title="January Bowl", final=False),
                 event(15, 1, -2, period=3, final=False)],
    }
    if query["groups"] == ["81"]:
        championship = event(25, 98, 112351, period=3, title="FCS Championship", final=False)
        championship["competitions"][0]["competitors"][0]["team"]["abbreviation"] = "TBA"
        lower_division = event(21, 98, 100)
        lower_division["competitions"][0]["conferenceCompetition"] = False
        events = {
            (2, 1): [non_fbs, lower_division],
            (2, 2): [event(22, 99, 98, week=2, title="FCS Championship - First Round"),
                     event(23, 98, 99, week=2, title="SWAC Championship")],
            (3, 1): [event(24, 98, 99, period=3, title="Cricket Celebration Bowl"), championship],
        }
    return {"season": {"year": 2026, "type": period},
            "leagues": [{"calendar": [{"value": "2", "entries": [{"value": "1"}, {"value": "2"}]},
                                      {"value": "3", "entries": [{"value": "1"}, {"value": "999"}]}]}],
            "events": events[(period, week)]}


def test_collect_includes_both_subdivisions_and_skips_unknown_playoff_teams():
    board = collect_cfb(2026, fetch=feed)
    assert (board["league"], board["season"], board["source"]["name"]) == ("CFB", "2026", "ESPN")
    teams = {team["id"]: team for team in board["teams"]}
    assert {key for key, entry in teams.items() if entry["fbs"]} == {"1", "2", "349", "2426"}
    assert teams["1"]["group"] == teams["2"]["group"] == "Sun Belt Conference"
    assert {key for key, entry in teams.items() if entry["fcs"]} == {"98", "99"}
    assert teams["98"]["group"] == teams["99"]["group"] == "Southwestern Athletic Conference"
    assert not teams["100"]["fbs"] and not teams["100"]["fcs"]
    assert not {"-2", "112351"} & teams.keys()
    games = {game["id"]: game for game in board["games"]}
    assert len(board["games"]) == len(games) == 9  # Cross-subdivision matchup 10 appears in both feeds.
    assert set(games) == {"10", "11", "12", "13", "14", "21", "22", "23", "24"}
    assert games["10"]["away"] == "99" and not games["10"]["conferenceGame"]
    assert games["10"]["date"] == "2026-09-01" and games["10"]["overtime"]
    assert (games["10"]["homeScore"], games["10"]["awayScore"]) == (19, 0)
    assert games["11"]["conferenceGame"] and games["11"]["phase"] == "regular"
    assert not games["12"]["conferenceGame"]  # Army–Navy rivalry
    assert games["13"]["phase"] == "other" and not games["13"]["conferenceGame"]
    bowl = games["14"]
    assert bowl["eventName"] == "January Bowl" and bowl["phase"] == "playoffs"
    assert bowl["date"] == "2027-01-01" and bowl["neutralSite"] and not bowl["conferenceGame"]
    assert bowl["homeScore"] is bowl["awayScore"] is None
    assert games["22"]["phase"] == "playoffs" and not games["22"]["conferenceGame"]
    assert games["23"]["phase"] == "other" and not games["23"]["conferenceGame"]
    assert games["24"]["phase"] == "playoffs" and not games["24"]["conferenceGame"]


def test_same_league_nonconference_game_and_unconfirmed_start():
    item = event(10, 1, 2, final=False)
    item["competitions"][0].update(conferenceCompetition=False, timeValid=False)
    game = _game(item, _schools(standings(), 2026, "fbs"), 2026, 2, "fbs")
    assert not game["conferenceGame"] and game["start"] is None


@pytest.mark.parametrize("change,reason", [
    (lambda x: x["season"].update(year=2025), "season"),
    (lambda x: x["events"][0]["week"].update(number=99), "week"),
    (lambda x: x["events"][0]["competitions"][0]["competitors"][0].pop("score"), "score"),
    (lambda x: x["leagues"][0]["calendar"][0]["entries"].pop(0), "calendar"),
])
def test_rejects_wrong_or_incomplete_feed(change, reason):
    def bad_feed(url):
        data = feed(url)
        if "/scoreboard" in url:
            change(data)
        return data

    with pytest.raises(ValueError, match=reason):
        collect_cfb(2026, fetch=bad_feed)


def test_cannot_add_unrelated_fixture_or_count_unresolved_final():
    teams = _schools(standings(), 2026, "fbs")
    with pytest.raises(ValueError, match="FBS"):
        _game(event(12, 100, 200), teams, 2026, 2, "fbs")
    with pytest.raises(ValueError, match="opponent"):
        _game(event(13, 1, -2, period=3), teams, 2026, 3, "fbs")


def test_reject_schools_listed_in_both_subdivisions():
    with pytest.raises(ValueError, match="membership"):
        collect_cfb(2026, fetch=lambda _: standings())


def test_postponement_requires_matching_final_on_published_makeup_date():
    postponed = {"id": "10", "home": "98", "away": "99", "status": "postponed",
                 "phase": "regular", "date": "2026-09-05", "eventName": "Game postponed to 9/6"}
    final = {**postponed, "id": "20", "status": "final", "date": "2026-09-06"}
    assert list(_without_replaced_postponements([postponed, final])) == [final]
    for wrong in [{"home": "90"}, {"phase": "playoffs"}, {"date": "2026-09-07"}, {"status": "scheduled"}]:
        games = [postponed, {**final, **wrong}]
        assert list(_without_replaced_postponements(games)) == games

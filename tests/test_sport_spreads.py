"""Offline pregame spread collection, game matching and averaging checks."""
from copy import deepcopy
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

import pytest

from app.sport_spreads import collect_spreads


NOW = datetime(2026, 12, 15, 20, tzinfo=timezone.utc)
START = "2026-12-16T01:00:00Z"
FRESH = "2026-12-15T19:55:00Z"
STALE = "2026-12-14T19:55:00Z"


def board(division="NBA"):
    return {"teams": [
        {"id": "1", "abbr": "HOME", "name": "Home Team", "fbs": division == "FBS"},
        {"id": "2", "abbr": "AWAY", "name": "Away Team", "fbs": division == "FBS"},
    ], "games": [{"id": "game", "home": "1", "away": "2", "status": "scheduled", "start": START}]}


def nfl_data():
    return {"games": [{"game_id": "nfl-game", "home": "LA", "away": "WAS",
                       "home_name": "Home Team", "away_name": "Away Team",
                       "kickoff": START, "rows": []}],
            "source_health": {"sportsbooks": {"freshness": "current"}}}


def espn_event(codes=("HOME", "AWAY"), value=-3):
    home = {"id": "1", "abbreviation": codes[0]}
    away = {"id": "2", "abbreviation": codes[1]}
    odds = {"provider": {"name": "DraftKings"}, "spread": value,
            "homeTeamOdds": {"team": home}, "awayTeamOdds": {"team": away},
            "pointSpread": {"home": {"close": {"line": str(value), "odds": "-106"}},
                            "away": {"close": {"line": str(-value), "odds": "+104"}}}}
    return {"id": "game", "competitions": [{"id": "game", "date": START,
            "status": {"type": {"name": "STATUS_SCHEDULED"}},
            "competitors": [{"homeAway": "away", "team": away}, {"homeAway": "home", "team": home}],
            "odds": [odds]}]}


def book(name, spread=-3.5, *, stamp=FRESH, market="spreads"):
    return {"title": name, "markets": [{"key": market, "last_update": stamp,
            "outcomes": [{"name": "Away Team", "point": -spread},
                         {"name": "Home Team", "point": spread}]}]}


def sportsbook(books, key="basketball_nba", start=START):
    return {"sport_key": key, "commence_time": start, "home_team": "Home Team",
            "away_team": "Away Team", "bookmakers": books}


def test_one_named_book_and_no_implicit_metered_requests(monkeypatch):
    monkeypatch.setenv("SPREADS_API_KEY", "unused")
    urls = []

    def fetch(url):
        urls.append(url)
        return {"events": [espn_event()]}

    result = collect_spreads({"NBA": board()}, {}, now=NOW, fetch=fetch)
    assert len(urls) == 1 and "dates=20261215" in urls[0] and "apiKey" not in urls[0]
    assert result["leagues"]["NBA"]["game"] == {
        "home": "1", "away": "2", "start": START, "homeSpread": -3,
        "books": [{"name": "DraftKings", "homeSpread": -3, "updatedAt": None}]}
    assert result["updatedAt"] == "2026-12-15T20:00:00Z"


def test_average_each_book_once_take_newest_and_skip_invalid_sources():
    books = [book("DraftKings Sportsbook", -3.5), book("FanDuel", -3),
             book("DraftKings", -5, stamp="2026-12-15T18:00:00Z"),
             book("Bogus", stamp=STALE), book("Too Early", stamp=START), book("No stamp", stamp=None),
             book("Kalshi"), book("Market consensus"), book("Alternate", market="alternate_spreads"),
             book("Conflicting", -5), book("Conflicting", -6), book("No mirror", -5),
             book("Nonfinite", float("nan")), book("Single side"), book("Boolean")]
    books[-4]["markets"][0]["outcomes"][0]["point"] = 3
    books[-2]["markets"][0]["outcomes"].pop()
    books[-1]["markets"][0]["outcomes"][0]["point"] = True

    def fetch(url):
        if "apiKey=" not in url:
            return {"events": [espn_event()]}
        return [sportsbook(books), sportsbook([book("Wrong league")], "icehockey_nhl"),
                sportsbook([book("Wrong date")], start="2026-12-17T01:00:00Z")]

    result = collect_spreads({"NBA": board()}, {}, now=NOW, api_key="fake", fetch=fetch)
    line = result["leagues"]["NBA"]["game"]
    assert line["homeSpread"] == -3.25
    assert line["books"] == [
        {"name": "DraftKings Sportsbook", "homeSpread": -3.5, "updatedAt": FRESH},
        {"name": "FanDuel", "homeSpread": -3, "updatedAt": FRESH}]


def test_metered_requests_bounded_by_sport_and_subdivision():
    books = {"NBA": board(), "MLB": board(), "NHL": board(), "CFB": board("FBS")}
    cfb = books["CFB"]
    for key in ["3", "4"]:
        cfb["teams"].append({"id": key, "name": "Team " + key, "abbr": key, "fbs": False, "fcs": True})
    cfb["games"].append({**cfb["games"][0], "id": "fcs", "home": "3", "away": "4"})
    books["NHL"]["games"].append({**books["NHL"]["games"][0], "id": "next", "start": "2026-12-17T00:00:00Z"})
    urls = []

    def fetch(url):
        urls.append(url)
        return [] if "apiKey=" in url else {"events": []}

    result = collect_spreads(books, nfl_data(), api_key="fake", now=NOW, fetch=fetch)
    assert all(not lines for lines in result["leagues"].values())
    assert any("groups=80" in url for url in urls) and any("groups=81" in url for url in urls)
    licensed = [urlsplit(url) for url in urls if "apiKey=" in url]
    assert len(licensed) == 6
    assert {url.path.split("/")[3] for url in licensed} == {
        "americanfootball_ncaaf", "americanfootball_ncaaf_fcs", "americanfootball_nfl",
        "baseball_mlb", "basketball_nba", "icehockey_nhl"}
    for url in licensed:
        assert parse_qs(url.query)["markets"] == ["spreads"]
        assert parse_qs(url.query)["regions"] == ["us"]


def test_nfl_existing_bookmaker_rows_only_and_espn_team_aliases():
    nfl = nfl_data()
    rows = nfl["games"][0]["rows"]
    for selection, value in (("LA", 2), ("WAS", -2)):
        row = {"provider": "BetMGM", "provider_kind": "sportsbook", "market": "Spread",
               "selection": selection, "line": value, "updated_at": FRESH}
        rows.extend([row, {**row, "provider": "Market consensus", "provider_kind": "reference"},
                     {**row, "provider": "A", "provider_kind": "exchange"},
                     {**row, "provider": "B", "market": "Moneyline"}])

    def run():
        return collect_spreads({}, nfl, now=NOW,
            fetch=lambda _: {"events": [espn_event(("LAR", "WSH"), 1.5)]})["leagues"]["NFL"]["nfl-game"]

    assert run()["homeSpread"] == 1.75
    assert len(run()["books"]) == 2
    nfl["source_health"]["sportsbooks"]["freshness"] = "stale"
    assert run()["homeSpread"] == 1.5


@pytest.mark.parametrize("league,codes,provider", [
    ("MLB", ("AZ", "CWS"), ("ARI", "CHW")), ("NHL", ("TBL", "SJS"), ("TB", "SJ"))])
def test_run_and_puck_lines_use_correct_teams_and_starts(league, codes, provider):
    data = board()
    for team, code in zip(data["teams"], codes):
        team["abbr"] = code
    data["games"].append({**data["games"][0], "id": "later", "start": "2026-12-16T03:00:00Z"})
    event = espn_event(provider, 1.5)
    event["competitions"][0]["odds"][0]["details"] = "AWAY -182"
    out = collect_spreads({league: data}, {}, now=NOW, fetch=lambda _: {"events": [event]})
    assert list(out["leagues"][league]) == ["game"]
    assert out["leagues"][league]["game"]["homeSpread"] == 1.5


@pytest.mark.parametrize("bad", ["wrong-id", "opposite", "postponed", "opening", "suspended", "reversed"])
def test_discard_mismatches_and_unavailable_lines(bad):
    event = espn_event()
    comp = event["competitions"][0]
    odds = comp["odds"][0]
    if bad == "wrong-id":
        comp["id"] = event["id"] = "another"
    elif bad == "opposite":
        odds["pointSpread"]["home"]["close"]["line"] = "+3"
    elif bad == "postponed":
        comp["status"]["type"]["name"] = "STATUS_POSTPONED"
    elif bad == "opening":
        side = odds["pointSpread"]["home"]
        side["open"] = side.pop("close")
    elif bad == "suspended":
        odds["suspended"] = True
    else:
        odds["homeTeamOdds"]["team"] = deepcopy(odds["awayTeamOdds"]["team"])
    result = collect_spreads({"CFB": board("FCS")}, {}, now=NOW, fetch=lambda _: {"events": [event]})
    assert result["leagues"]["CFB"] == {}


def test_no_network_for_offseason_or_past_games():
    data = board()
    data["games"] = [{**data["games"][0], "status": status, "start": date} for status, date in [
        ("live", START), ("final", START), ("canceled", START), ("scheduled", None),
        ("scheduled", "2026-12-15T20:00:00Z"), ("scheduled", "2026-12-22T20:00:01Z")]]
    out = collect_spreads({"MLB": data}, {}, now=NOW, api_key="unused", fetch=lambda _: pytest.fail())
    assert out["sources"] == []


def test_failures_do_not_disclose_api_key_or_block_available_lines(capsys):
    def fetch(url):
        if "apiKey" in url:
            raise RuntimeError(url)
        return {"events": [espn_event(value=0)]}

    result = collect_spreads({"NBA": board()}, {}, api_key="unused-key", now=NOW, fetch=fetch)
    assert result["leagues"]["NBA"]["game"]["homeSpread"] == 0
    assert "unused-key" not in capsys.readouterr().err
    with pytest.raises(ValueError, match="No spread feed responded"):
        collect_spreads({"NBA": board()}, {}, now=NOW, fetch=lambda _: None)

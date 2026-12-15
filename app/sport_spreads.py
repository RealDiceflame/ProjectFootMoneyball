"""Upcoming full-game spreads, always from the home team's perspective."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import math
import re
import sys
from unicodedata import normalize
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests

from app.sport_schedules import fetch_json

# ESPN sport / league, The Odds API sport key.
SPORTS = {
    "FBS": ("football/college-football", "americanfootball_ncaaf"),
    "FCS": ("football/college-football", "americanfootball_ncaaf_fcs"),
    "NFL": ("football/nfl", "americanfootball_nfl"),
    "NBA": ("basketball/nba", "basketball_nba"),
    "MLB": ("baseball/mlb", "baseball_mlb"),
    "NHL": ("hockey/nhl", "icehockey_nhl"),
}
ESPN_CODES = {
    "NFL": {"LAR": "LA", "WSH": "WAS"},
    "MLB": {"ARI": "AZ", "CHW": "CWS"},
    "NHL": {"LA": "LAK", "NJ": "NJD", "SJ": "SJS", "TB": "TBL"},
}
ESPN = ("ESPN", "https://www.espn.com/")
ODDS = ("The Odds API", "https://the-odds-api.com/")
NFL = ("NFL odds board", "https://outlierbaseline.com/odds.html")
WINDOW = timedelta(days=7)
MAX_AGE = timedelta(hours=12)


def _time(value):
    if not isinstance(value, str):
        return None
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return date.astimezone(timezone.utc) if date.tzinfo else None
    except (ValueError, OverflowError):
        return None


def _iso(value):
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


def _name(value):
    if not isinstance(value, str):
        return ""
    text = normalize("NFKD", value.casefold()).encode("ascii", "ignore").decode()
    text = re.sub(r"^la ", "los angeles ", text)
    text = re.sub(r"(?<= )st\.? ", "state ", text)
    return re.sub("[^a-z0-9]", "", text)


def _number(value):
    if isinstance(value, str):
        if value.upper() in {"PK", "PICK", "PICK'EM"}:
            return 0.0
        if not re.fullmatch(r"[+-]?\d{1,3}(?:\.\d{1,3})?", value):
            return None
        value = float(value)
    if type(value) in (int, float) and -100 <= value <= 100 and math.isfinite(value):
        return value
    return None


@dataclass(frozen=True)
class _Game:
    division: str
    id: str
    start: datetime
    ids: tuple
    codes: tuple
    names: tuple

    @property
    def league(self):
        return "CFB" if self.division in ("FBS", "FCS") else self.division


def _upcoming(boards, nfl_odds, now):
    for league, board in {**boards, "NFL": nfl_odds}.items():
        if not board:
            continue
        teams = {team["id"]: team for team in board.get("teams", [])}
        for game in board["games"]:
            if game.get("status", "scheduled" if league == "NFL" else "") != "scheduled":
                continue
            start = _time(game.get("kickoff" if league == "NFL" else "start"))
            if start is None or not now < start <= now + WINDOW:
                continue
            ids = game["home"], game["away"]
            if league == "NFL":
                names = tuple(_name(game.get(side + "_name")) for side in ("home", "away"))
                yield _Game(league, game["game_id"], start, ids, ids, names)
            else:
                division = league
                if league == "CFB":
                    division = "FBS" if any(teams[key]["fbs"] for key in ids) else "FCS"
                yield _Game(division, game["id"], start, ids,
                            tuple(teams[key]["abbr"] for key in ids),
                            tuple(_name(teams[key]["name"]) for key in ids))


def _match(games, start, field, pair, tolerance=timedelta(0)):
    if not start or not all(pair) or pair[0] == pair[1]:
        return None
    matches = [g for g in games if getattr(g, field) == pair and abs(g.start - start) <= tolerance]
    # A doubleheader without precise, unique start times is not safe to match.
    return matches[0] if len(matches) == 1 else None


def _espn_lines(data, games):
    for event in data["events"]:
        comp = event["competitions"][0]
        if comp["status"]["type"]["name"] != "STATUS_SCHEDULED" or comp["id"] != event["id"]:
            continue
        division = games[0].division
        sides = {c["homeAway"]: c["team"] for c in comp["competitors"]}
        teams = sides["home"], sides["away"]
        ids = tuple(str(t["id"]) for t in teams)
        start = _time(comp["date"])
        if division in ESPN_CODES:
            codes = tuple(ESPN_CODES[division].get(t["abbreviation"], t["abbreviation"]) for t in teams)
            game = _match(games, start, "codes", codes)
        else:
            game = _match(games, start, "ids", ids)
            if game and game.id != str(event["id"]):
                continue
        if not game:
            continue
        for offer in comp.get("odds") or []:
            if offer.get("suspended") or offer.get("isLive"):
                continue
            name = (offer.get("provider") or {}).get("name")
            if any(str((offer.get(side + "TeamOdds") or {}).get("team", {}).get("id")) != key
                   for side, key in zip(("home", "away"), ids)):
                continue
            # The details text can be a moneyline, especially for hockey. Never
            # infer a puck line from the moneyline favorite or an opening quote.
            market = offer.get("pointSpread") or {}
            home, away = [(market.get(side) or {}).get("close") or {} for side in ("home", "away")]
            if not all(re.fullmatch(r"[+-]?\d{3,5}|EVEN", str(side.get("odds"))) for side in (home, away)):
                continue
            if _number(offer.get("spread")) != _number(home.get("line")):
                continue
            yield game, name, home.get("line"), away.get("line"), offer.get("lastUpdated"), ESPN


def _licensed_lines(data, games):
    if not isinstance(data, list):
        raise ValueError("Invalid sportsbook response")
    for event in data:
        if event.get("sport_key") != SPORTS[games[0].division][1] or event.get("completed"):
            continue
        pair = tuple(_name(event.get(side + "_team")) for side in ("home", "away"))
        game = _match(games, _time(event.get("commence_time")), "names", pair, timedelta(minutes=15))
        if not game:
            continue
        for book in event.get("bookmakers", []):
            for market in book.get("markets", []):
                if market.get("key") != "spreads" or len(market.get("outcomes", [])) != 2:
                    continue
                by_team = {_name(row.get("name")): row.get("point") for row in market["outcomes"]}
                stamp = market.get("last_update") or book.get("last_update")
                if stamp and set(by_team) == set(pair):
                    yield game, book.get("title"), by_team[pair[0]], by_team[pair[1]], stamp, ODDS


def _saved_nfl_lines(data, games):
    health = data.get("source_health", {}).get("sportsbooks", {})
    if health.get("freshness") != "current":
        return
    by_id = {g.id: g for g in games}
    for event in data["games"]:
        game = by_id.get(event["game_id"])
        if not game:
            continue
        by_book = defaultdict(dict)
        for row in event.get("rows", []):
            if (row.get("provider_kind") != "sportsbook" or row.get("market") != "Spread"
                    or row.get("selection") not in game.ids or not row.get("updated_at")):
                continue
            key = row["provider"], row["updated_at"]
            by_book[key].setdefault(row["selection"], []).append(row.get("line"))
        for (name, stamp), sides in by_book.items():
            if all(len(sides.get(team, [])) == 1 for team in game.ids):
                yield game, name, sides[game.ids[0]][0], sides[game.ids[1]][0], stamp, NFL


def _average(game, offers, now):
    # A sportsbook appearing in multiple feeds gets one vote. Resolve duplicates
    # by update time and omit incompatible quotes with the same timestamp.
    books = defaultdict(list)
    for name, home, away, raw_stamp, source in offers:
        key = _name(name)
        if not key or len(name) > 72 or key in {"consensus", "marketconsensus", "average", "sportsbook", "kalshi", "polymarket"}:
            continue
        home, away = _number(home), _number(away)
        if home is None or away is None or home != -away:
            continue
        stamp = _time(raw_stamp)
        if raw_stamp is not None and (not stamp or stamp > now or now - stamp > MAX_AGE):
            continue
        if raw_stamp is None and source != ESPN:
            continue
        if stamp is not None and stamp >= game.start:
            continue
        key = {"williamhillus": "caesars", "caesarssportsbook": "caesars",
               "draftkingssportsbook": "draftkings", "fanduelsportsbook": "fanduel"}.get(key, key)
        books[key].append((stamp, name.strip(), home, source))
    rows, sources = [], set()
    for key in sorted(books):
        stamp = max((row[0] for row in books[key] if row[0]), default=None)
        latest = [row for row in books[key] if row[0] == stamp]
        if len({row[2] for row in latest}) != 1:
            continue
        _, name, home, source = latest[0]
        sources.add(source)
        rows.append({"name": name, "homeSpread": home, "updatedAt": _iso(stamp) if stamp else None})
    if not rows:
        return None, sources
    mean = sum(Decimal(str(row["homeSpread"])) for row in rows) / len(rows)
    return {"home": game.ids[0], "away": game.ids[1], "start": _iso(game.start),
            "homeSpread": float(mean.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)), "books": rows}, sources


def collect_spreads(boards, nfl_odds, *, api_key=None, now=None, fetch=fetch_json):
    """Collect seven days of main lines. Never read credentials implicitly."""
    now = now or datetime.now(timezone.utc)
    if not now.tzinfo:
        raise ValueError("A timezone-aware collection time is required")
    now = now.astimezone(timezone.utc)
    upcoming, daily = defaultdict(list), defaultdict(list)
    for game in _upcoming(boards, nfl_odds, now):
        upcoming[game.division].append(game)
        day = game.start.astimezone(ZoneInfo("America/New_York")).strftime("%Y%m%d")
        daily[game.division, day].append(game)

    def read(task):
        (division, day), games = task
        path, sport = SPORTS[division]
        try:
            if day:
                group = {"FBS": "&groups=80", "FCS": "&groups=81"}.get(division, "")
                url = f"https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard?dates={day}{group}&limit=200"
                return list(_espn_lines(fetch(url), games))
            query = urlencode({"apiKey": api_key, "regions": "us", "markets": "spreads",
                               "commenceTimeFrom": _iso(now), "commenceTimeTo": _iso(now + WINDOW)})
            url = f"https://api.the-odds-api.com/v4/sports/{sport}/odds?{query}"
            # A single request per active sport, never retry a metered endpoint.
            if fetch is fetch_json:
                response = requests.get(url, timeout=(6, 25))
                response.raise_for_status()
                data = response.json()
            else:
                data = fetch(url)
            return list(_licensed_lines(data, games))
        except Exception:
            # Request exceptions can contain the API key.
            print(f"{division} {day or 'licensed'} spread feed unavailable.", file=sys.stderr)
            return None

    tasks = list(daily.items())
    if api_key:
        tasks.extend(((division, None), games) for division, games in upcoming.items())
    grouped = defaultdict(list)
    for game, *offer in _saved_nfl_lines(nfl_odds or {}, upcoming.get("NFL", [])):
        grouped[game].append(offer)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(read, tasks))
    if tasks and not grouped and all(batch is None for batch in results):
        raise ValueError("No spread feed responded")
    for batch in results:
        for game, *offer in batch or []:
            grouped[game].append(offer)
    leagues = {league: {} for league in ("NBA", "MLB", "NHL", "CFB", "NFL")}
    sources = set()
    for game, offers in grouped.items():
        line, used = _average(game, offers, now)
        if line:
            leagues[game.league][game.id] = line
            sources.update(used)
    return {"schemaVersion": 1, "updatedAt": _iso(now),
            "sources": [{"name": name, "url": url} for name, url in sorted(sources)], "leagues": leagues}

import unittest
from urllib.parse import parse_qs, urlparse

from app.nba_nhl_leaders import collect_nba_leaders, collect_nhl_leaders


def nba_feed(url):
    query = parse_qs(urlparse(url).query)
    group, stat = query["sort"][0].removesuffix(":desc").split(".")
    return {
        "requestedSeason": {"year": 2027, "type": {"type": 2}},
        "categories": [{"name": group, "names": ["other", stat]}],
        "athletes": [{
            "athlete": {
                "id": str(i + 1), "displayName": f"Player {i}", "teamId": "2",
                "teams": [{"id": "1", "abbreviation": "OLD"}, {"id": "2", "abbreviation": "BOS"}],
            },
            "categories": [{"name": group, "values": [17, 10.25 - i], "totals": ["17", str(10.3 - i)]}],
        } for i in range(10)],
    }


def nhl_feed(url):
    return {stat: [{
        "id": i + 100, "firstName": {"default": "René"}, "lastName": {"default": str(i)},
        "teamAbbrev": "MTL", "value": 20 - i,
    } for i in range(10)] for stat in ("goals", "points", "assists", "goalsPp")}


class TestSeasonLeaders(unittest.TestCase):
    def test_nba_regular_season_specific_sort_columns_and_display_precision(self):
        calls = []

        def fetch(url):
            calls.append(parse_qs(urlparse(url).query))
            return nba_feed(url)

        data = collect_nba_leaders(2026, fetch)
        self.assertEqual(len(calls), 5)
        self.assertEqual({q["sort"][0] for q in calls}, {
            "offensive.avgPoints:desc", "offensive.avgAssists:desc", "general.avgRebounds:desc",
            "defensive.avgSteals:desc", "defensive.avgBlocks:desc",
        })
        for query in calls:
            self.assertEqual((query["season"], query["seasontype"], query["limit"]), (["2027"], ["2"], ["10"]))
        self.assertEqual([c["unit"] for c in data["categories"]], ["PPG", "APG", "RPG", "SPG", "BPG"])
        for category in data["categories"]:
            self.assertIn("per game", category["label"])
            self.assertEqual(len(category["rows"]), 10)
            self.assertEqual(category["rows"][0], {"id": "1", "name": "Player 0", "team": "BOS", "value": 10.3})

    def test_nba_rejects_wrong_year_postseason_missing_averages_and_mixed_columns(self):
        for problem in ("year", "phase", "null", "column", "display", "team"):
            def fetch(url):
                data = nba_feed(url)
                row = data["athletes"][0]
                if problem == "year":
                    data["requestedSeason"]["year"] = 2026
                elif problem == "phase":
                    data["requestedSeason"]["type"]["type"] = 3
                elif problem == "null":
                    row["categories"][0]["values"][1] = None
                elif problem == "column":
                    data["categories"][0]["names"][1] = "points"
                elif problem == "display":
                    row["categories"][0]["totals"][1] = "10.8"
                else:
                    row["athlete"]["teamId"] = "4"
                return data

            with self.subTest(problem=problem), self.assertRaises(ValueError):
                collect_nba_leaders(2026, fetch)

    def test_nhl_regular_season_totals_use_one_call_and_preserve_tied_players(self):
        calls = []

        def fetch(url):
            calls.append(url)
            data = nhl_feed(url)
            data["points"][1]["value"] = 20
            return data

        data = collect_nhl_leaders(2026, fetch)
        self.assertEqual(len(calls), 1)
        self.assertIn("/20262027/2?", calls[0])
        self.assertEqual([c["unit"] for c in data["categories"]], ["PTS", "G", "A", "PPG"])
        for category in data["categories"]:
            self.assertIn("Total", category["label"])
            self.assertEqual(len(category["rows"]), 10)
            self.assertEqual(category["rows"][0], {"id": "100", "name": "René 0", "team": "MTL", "value": 20})

    def test_nhl_incomplete_duplicate_or_invalid_results_fail_the_whole_snapshot(self):
        for patch in ({"id": 100}, {"id": None}, {"value": 51}, {"value": None}, {"value": 1.3},
                      {"value": False}, {"teamAbbrev": ""}, {}):
            def fetch(url):
                data = nhl_feed(url)
                if patch:
                    data["goalsPp"][-1].update(patch)
                else:
                    data["goalsPp"].pop()
                return data

            with self.subTest(patch=patch), self.assertRaises(ValueError):
                collect_nhl_leaders(2026, fetch)

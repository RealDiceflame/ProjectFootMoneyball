# NBA, MLB, NHL and college football

Use the league links below the site header. [NBA](https://outlierbaseline.com/sports.html?league=nba), [MLB](https://outlierbaseline.com/sports.html?league=mlb), [NHL](https://outlierbaseline.com/sports.html?league=nhl) and College Football share a scoreboard, schedule, team views and standings. Select any team to see its record, splits, recent results and games. Share the URL to preserve filters.

College Football opens to the [Football Bowl Subdivision (FBS)](https://outlierbaseline.com/sports.html?league=cfb). Select [Football Championship Subdivision (FCS)](https://outlierbaseline.com/sports.html?league=cfb&division=fcs) to switch schedules, conference standings and player leaders together. A game between subdivisions is stored once and appears in both views. Select a school in the other subdivision to open its full schedule.

## Updates

The [league update](../.github/workflows/update-sports.yml) runs every two hours and when its collection code changes on main. Each open page checks for a newer file every five minutes. The displayed time records when the schedule was collected. A game marked in progress can already be over. After eight hours without a successful update the page flags a delay.

The site reads a separate file per league from `docs/data/sports/`. Readers never need a key or a direct connection to a sports provider. This feature uses no Supabase storage.

| League | Schedule source | Season switch | Standings |
| --- | --- | --- | --- |
| NBA | [ESPN](https://www.espn.com/nba/schedule) club schedules | October | Winning percentage. The Cup championship is excluded. Neutral games count in the overall record only. |
| MLB | [MLB](https://www.mlb.com/schedule) season schedule | March | Winning percentage. Both games in a doubleheader count. |
| NHL | [NHL](https://www.nhl.com/schedule) club schedules | October | Two points per win and one per overtime or shootout loss. |
| College football | [ESPN](https://www.espn.com/college-football/scoreboard) FBS and FCS schedules | August | Overall wins and losses, with conference records shown separately. |

Until each switch the page shows the previous season, including its postseason results. Playoff games with unknown participants are omitted. Unknown start times and venues remain unspecified. NBA, MLB and NHL standings count regular-season finals. College football overall records include conference championships, bowls, playoff games and games against opponents outside Division I. Only conference games count toward conference records. The [American Conference](https://theamerican.org/news/2024/6/28/football-welcoming-army-to-the-american.aspx) treats Army–Navy as a nonconference game. Schools outside Division I appear as opponents only. Tiebreaks are estimates. Use the league links for official playoff seeding.

## Player leaders

Each league has a **Leaders** link once statistics are available. The tables show up to ten players per category across all teams in the selected league or subdivision. The team and date filters apply to game results. Tied values share a rank, with source order deciding the last spot when a tie extends past tenth.

| League | Categories |
| --- | --- |
| [NBA](https://www.espn.com/nba/stats/player) | Points, assists, rebounds, steals and blocks per game, using ESPN's qualifying players and displayed precision |
| [MLB](https://www.mlb.com/stats/) | Home runs, runs batted in, stolen bases, pitcher strikeouts and wins |
| [NHL](https://www.nhl.com/stats/skaters) | Points, goals, assists and power-play goals |
| [College football](https://www.espn.com/college-football/stats/player) | Separate FBS and FCS totals for passing, rushing and receiving yards and touchdowns, receptions, tackles, sacks and defensive interceptions |

College leaderboards use ESPN season totals for each subdivision. These can include conference championships and early FCS playoff rounds that ESPN groups with regular-season games. Each table refreshes independently. School links use numeric team IDs because abbreviations can be shared.

The updater checks these sources alongside scores. Each league's player table has its own timestamp. A failed player update preserves the same season's last verified table while publishing newer scores. The job signals the failure even when the scoreboard succeeds. A new season never inherits the previous season's leaders.

## Recovery and verification

1. Check the failed league in the **Update NBA, MLB, NHL and college football** run. If the provider changed its format, update its reader in `app/sport_schedules.py` or `app/college_schedule.py`.
2. Run `python update_sports.py --league CFB` to refresh both college subdivisions, or omit the flag to check all four sports. The command requires Python 3.12, requests and beautifulsoup4. The college collector checks the 2026 field of 138 FBS and 128 FCS schools. Verify the field and update counts in the collector and public monitor if membership changes. Install tzdata on systems without an IANA time zone database.
3. Check the team and game counts and compare records against the official standings. The updater rejects duplicate IDs, unknown teams, invalid final scores, incomplete seasons, missing finals and season reversals before replacing a file. Other valid leagues can still be published. Rerun the workflow on main after a temporary outage.
4. Run `python -m pytest tests/test_sport_schedules.py tests/test_college_schedule.py`, `node --test tests/sport_standings.test.mjs` and the browser tests in `tests/sports.browser.mjs`. After deployment use `node scripts/check-live-site.mjs` to check the public files.

## Player profiles and history

Open [Player profiles](https://outlierbaseline.com/players.html) from the home page or choose a name in any league leaderboard. On this page the league bar switches directories. Search by name or team, then select a statistic to compare seasons. A profile URL includes the player ID, so two people with the same name keep separate records. The directory uses the latest recorded team. A trade or transfer keeps earlier statistics under the same provider ID. Team changes can affect how a provider credits season totals.

| Directory | History and coverage |
| --- | --- |
| [NFL](https://outlierbaseline.com/players.html?league=nfl) | Available regular-season [nflverse](https://github.com/nflverse/nflverse-data/releases/tag/stats_player) box scores from 2016 onward. Nonzero categories include offense, defense, special teams and recorded fantasy scoring. Longest kicks and punts use the maximum. |
| [NBA](https://outlierbaseline.com/players.html?league=nba) | Three seasons of ESPN regular-season per-game and shooting statistics, including players below the leaderboard qualifying threshold. |
| [MLB](https://outlierbaseline.com/players.html?league=mlb) | Three regular seasons of MLB batting and pitching statistics. IP uses baseball innings notation. |
| [NHL](https://outlierbaseline.com/players.html?league=nhl) | Three regular seasons of NHL skater and goalie statistics. |
| [FBS](https://outlierbaseline.com/players.html?league=cfb) and [FCS](https://outlierbaseline.com/players.html?league=cfb&division=fcs) | Three ESPN seasons. Prior totals can include postseason games. The current year follows ESPN season totals as described above. Players transferring between subdivisions appear under the most recent one. |

Only players with published statistics appear. A blank season or a dash means there is no usable record. Missing values are never filled with estimates. The [player and line updater](../.github/workflows/update-players.yml) runs the profiles daily at 10:47 UTC. To refresh a single directory, run `python update_players.py CFB` or substitute NFL, NBA, MLB or NHL. The college collector reuses the last two seasons in the current file. For a historical correction, rebuild it with `collect_college_players(schedule, previous=None)` and validate the result before publication.

## Pregame spreads

Game cards and the [NFL odds page](https://outlierbaseline.com/odds.html) show a seven-day window. The full-game line is a sportsbook estimate, independent of the NFL prediction tools. Baseball uses the run line and hockey the puck line. The collector pairs both sides of a game and takes the arithmetic mean of the home handicap across distinct books, rounding once to two decimals. A home line of −3 and another of −3.5 yield a displayed favorite of −3.25. Expand the line to inspect each quote. One book is named directly. Missing, expired or unmatched quotes show as unavailable. Games stop showing a pregame quote when they start. Reference lines and prediction exchanges are excluded.

Without a private key, ESPN and any usable sportsbook rows from the existing NFL odds file are checked every two hours. Some providers supply no publication time. The displayed check time is when the site collected the data. The browser checks for updates every five minutes and hides stale quotes after 14 hours.

### Optional free multi-book coverage

1. Request the [free Starter plan](https://the-odds-api.com/) from The Odds API. Confirm the current credit limit, coverage and [display terms](https://the-odds-api.com/terms-and-conditions.html).
2. Store the issued key as `SPREADS_API_KEY` in [the repository’s Actions secrets](https://github.com/RealDiceflame/ProjectFootMoneyball/settings/secrets/actions/new). Keep the key out of the website, chat and repository files. This setting is separate from the existing NFL odds provider.
3. The next scheduled run at 10:47 or 22:47 UTC will include this feed. Look for the average counts in [Refresh player history and pregame spreads](https://github.com/RealDiceflame/ProjectFootMoneyball/actions/workflows/update-players.yml). A manual run also checks all available feeds.

Only one US region and the spreads market are requested. [Current quota rules](https://the-odds-api.com/liveapi/guides/v4/#usage-quota-costs) allow at most six scheduled credits per check, including separate FBS and FCS sport keys. Two daily checks over 31 days use up to 372 credits. Manual runs, code-triggered refreshes and other uses of the same key can consume more. Adding the key does not guarantee multiple books for every game. Removing it returns to public checks on the next scheduled run.

The player directories and line summaries are saved separately from schedules. Each validated file can publish if another feed fails. Run `python update_players.py spreads` for the lines alone. The result contains normalized spreads and source names. The key and raw provider responses stay out of the published files.

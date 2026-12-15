# NBA, MLB, NHL and CFL

Use the league links below the site header. [NBA](https://outlierbaseline.com/sports.html?league=nba), [MLB](https://outlierbaseline.com/sports.html?league=mlb), [NHL](https://outlierbaseline.com/sports.html?league=nhl) and [CFL](https://outlierbaseline.com/sports.html?league=cfl) share a scoreboard, schedule, team views and regular-season standings. Select any team to see its record, splits, recent results and games. Share the URL to preserve filters.

## Updates

The [league update](../.github/workflows/update-sports.yml) runs every two hours and when its collection code changes on main. Each open page checks for a newer file every five minutes. The displayed time records when the schedule was collected. A game marked in progress can already be over. After eight hours without a successful update the page flags a delay.

The site reads a separate file per league from `docs/data/sports/`. Readers never need a key or a direct connection to a sports provider. This feature uses no Supabase storage.

| League | Schedule source | Season switch | Standings |
| --- | --- | --- | --- |
| NBA | [ESPN](https://www.espn.com/nba/schedule) club schedules | October | Winning percentage. The Cup championship is excluded. Neutral games count in the overall record only. |
| MLB | [MLB](https://www.mlb.com/schedule) season schedule | March | Winning percentage. Both games in a doubleheader count. |
| NHL | [NHL](https://www.nhl.com/schedule) club schedules | October | Two points per win and one per overtime or shootout loss. |
| CFL | [CFL](https://cfl.ca/schedule/) season schedule | May | Two points per win and one per tie. |

Until each switch the page shows the previous season, including its postseason results. Playoff games with unknown participants are omitted. Unknown start times and venues remain unspecified. Only regular-season finals count toward standings. Tiebreaks are estimates. Use the league links for official playoff seeding.

## Player leaders

Each league has a **Leaders** link once regular-season statistics are available. The tables show up to ten players per category across all teams. The team and date filters apply to game results. Tied values share a rank, with source order deciding the last spot when a tie extends past tenth.

| League | Categories |
| --- | --- |
| [NBA](https://www.espn.com/nba/stats/player) | Points, assists, rebounds, steals and blocks per game, using ESPN's qualifying players and displayed precision |
| [MLB](https://www.mlb.com/stats/) | Home runs, runs batted in, stolen bases, pitcher strikeouts and wins |
| [NHL](https://www.nhl.com/stats/skaters) | Points, goals, assists and power-play goals |
| [CFL](https://stats.cfl.ca/stats/leaders) | Passing, rushing and receiving yards, sacks and tackles including special teams |

The updater checks these sources alongside scores. Each league's player table has its own timestamp. A failed player update preserves the same season's last verified table while publishing newer scores. The job signals the failure even when the scoreboard succeeds. A new season never inherits the previous season's leaders.

## Recovery and verification

1. Check the failed league in the **Update NBA, MLB, NHL and CFL** run. If the provider changed its format, update its reader in `app/sport_schedules.py` or `app/cfl_schedule.py`.
2. Run `python update_sports.py --league NHL` to refresh one league locally, or omit the flag to check all four. The command requires Python 3.12, requests and beautifulsoup4. Install tzdata on systems without an IANA time zone database.
3. Check the team and game counts and compare records against the official standings. The updater rejects duplicate IDs, unknown teams, invalid final scores, incomplete seasons, missing finals and season reversals before replacing a file. Other valid leagues can still be published. Rerun the workflow on main after a temporary outage.
4. Run `python -m pytest tests/test_sport_schedules.py tests/test_cfl_schedule.py`, `node --test tests/sport_standings.test.mjs` and the browser tests in `tests/sports.browser.mjs`. After deployment use `node scripts/check-live-site.mjs` to check the public files.

## Next steps toward the NFL tools

Expand from season leaders to full rosters, verified box scores and availability reports. Evaluate draft, weekly and remaining-season projections against completed games using scoring rules for each sport. Player values, trade and draft calculators depend on those projections. Odds need a suitable data source for each league. The new league menus omit Labs.

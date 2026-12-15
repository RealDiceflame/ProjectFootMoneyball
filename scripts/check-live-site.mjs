// Read-only checks of public pages and their first-party assets. No provider APIs.
import {validateSimulationForecasts} from '../docs/simulation-rankings.mjs';
import {SIMULATION_VALUE_VERSION} from '../docs/simulation-values.mjs';
import {validDirectory} from '../docs/player-directory.mjs';
import {pregameMarket} from '../docs/sportsbook-lines.mjs';

const origin = new URL(process.env.SITE_URL || 'https://outlierbaseline.com/');
// [club count, minimum regular-season games per club] as in update_sports.py.
const leagues = {NBA: [30, 75], MLB: [30, 150], NHL: [32, 75], CFB: [266, 11]};
const sports = new Map(Object.keys(leagues).map(league => [`/data/sports/${league.toLowerCase()}.json`, league]));
const profiles = new Map(['NFL',...Object.keys(leagues)].map(league => [`/data/players/${league.toLowerCase()}.json`, league]));
const pending = new Set([
  '/', '/stats.html', '/stats.html?view=leaders', '/game.html',
  '/rankings.html', '/special-teams.html', '/values.html', '/projection.html',
  '/matchup.html', '/trade.html', '/draft.html', '/sports.html', ...sports.keys(),
  '/players.html', ...profiles.keys(), '/data/players/spreads.json',
  '/survivor.html', '/league.html', '/odds.html', '/data/update_status.json',
  '/data/ranking_inputs.json', '/data/ranking_forecasts.json',
  '/data/simulation_forecasts.json', '/data/simulation_values/index.json',
]);

function requireFresh(timestamp, hours, name) {
  const age = Date.now() - Date.parse(timestamp);
  if (typeof timestamp !== 'string' || !Number.isFinite(age) || age > hours * 3600000 || age < -300000)
    throw new Error(`${name} is stale, undated or future-dated`);
}

function checkLeague(data, league) {
  const [teamCount, minimum] = leagues[league];
  if (data.schemaVersion !== 1 || data.league !== league || !data.season ||
      !Array.isArray(data.teams) || !Array.isArray(data.games))
    throw new Error(`Incomplete ${league} publication`);
  requireFresh(data.updatedAt, 8, league);
  // Schools outside Division I appear on schedules as opponents only.
  const members = data.teams.filter(t => league !== 'CFB' || t.fbs || t.fcs);
  if (league === 'CFB' && (data.teams.some(t => typeof t.fbs !== 'boolean' || typeof t.fcs !== 'boolean' || (t.fbs && t.fcs)) ||
      members.filter(t => t.fbs).length !== 138 || members.filter(t => t.fcs).length !== 128))
    throw new Error('Invalid college football subdivisions');
  const clubs = new Map(data.teams.map(team => [team.id, 0]));
  if (members.length !== teamCount) throw new Error(`Incomplete ${league} publication`);
  if (clubs.size !== data.teams.length || data.teams.some(team => !team.id || !team.name || !team.abbr))
    throw new Error(`Invalid ${league} team directory`);
  const ids = new Set();
  for (const game of data.games) {
    if (!game.id || ids.has(game.id) || game.home === game.away || !clubs.has(game.home) || !clubs.has(game.away)
        || !Number.isFinite(Date.parse(game.date)) || !['scheduled', 'live', 'final', 'postponed', 'canceled'].includes(game.status)
        || !['regular', 'playoffs', 'preseason', 'other'].includes(game.phase)
        || (game.status === 'final' && [game.homeScore, game.awayScore].some(score => !Number.isInteger(score) || score < 0)))
      throw new Error(`Invalid ${league} game ${game.id}`);
    ids.add(game.id);
    if (game.phase === 'regular')
      for (const club of [game.home, game.away]) clubs.set(club, clubs.get(club) + 1);
  }
  if (members.some(t => clubs.get(t.id) < (league === 'CFB' && t.fcs ? 10 : minimum)))
    throw new Error(`Incomplete ${league} schedule`);
  if (league === 'CFB') {
    checkLeaders(data.leaders, data, 'FBS');
    checkLeaders(data.fcsLeaders, data, 'FCS');
  } else checkLeaders(data.leaders, data, league);
}

function checkLeaders(leaders, data, league) {
  // Early-season schedules can precede the first qualifying player results.
  const college = data.league === 'CFB';
  if (college && !leaders && data.games.some(game => game.status === 'final' && game.phase === 'regular'))
    throw new Error(`Missing ${league} player leaders`);
  if (leaders != null) {
    requireFresh(leaders.updatedAt, 8, league + ' leaderboard');
    if (college) {
      const teams = new Map(data.teams.filter(t => t[league.toLowerCase()]).map(t => [t.id, t.abbr]));
      if (leaders.categories?.length !== 10 || leaders.categories.some(c => !Array.isArray(c.rows) ||
          c.rows.some(row => teams.get(row.teamId) !== row.team)))
        throw new Error(`Invalid ${league} school or leaderboard`);
    }
    if (leaders.season !== data.season || !Array.isArray(leaders.categories) || leaders.categories.length < 3 ||
        !leaders.categories.every(c => c.label && c.unit && Array.isArray(c.rows) && c.rows.length === 10 &&
          new Set(c.rows.map(row => row.id)).size === 10 &&
          c.rows.every((r, i) => r.id && r.name && r.team && Number.isFinite(r.value) && r.value >= 0 &&
            (!i || r.value <= c.rows[i - 1].value))))
      throw new Error(`Incomplete ${league} player leaders`);
  }
}

function checkSnapshot(path, data) {
  if (!data || typeof data !== 'object') throw new Error('Expected JSON object or array');
  if (sports.has(path)) checkLeague(data, sports.get(path));
  if (profiles.has(path)) {
    const league = profiles.get(path);
    requireFresh(data.updatedAt, 48, league + " player history");
    if (!validDirectory(data, league) || (league === 'CFB' &&
        new Set(data.players.map(p => p.division)).size !== 2)) throw new Error("Incomplete player directory for " + league);
  }
  if (path === '/data/players/spreads.json') {
    requireFresh(data.updatedAt, 16, 'Pregame lines');
    for (const league of profiles.values()) {
      const games = data.leagues?.[league];
      if (!games || typeof games !== 'object' || Array.isArray(games)) throw new Error('Missing markets for ' + league);
      for (const [id, quote] of Object.entries(games)) {
        const game = {id, start:quote.start, home:quote.home, away:quote.away};
        if (!pregameMarket(data,league,game,Date.parse(data.updatedAt))) throw new Error('Invalid spread for ' + league + ' ' + id);
      }
    }
  }
  // Rankings, simulation forecasts and simulated value history publish together.
  if (path === '/data/ranking_forecasts.json') {
    if (data.schema_version !== 1 || Object.keys(data.formats || {}).length !== 12 || data.coverage?.teams !== 32)
      throw new Error('Incomplete published ranking forecasts');
    requireFresh(data.generated_at, 36, 'Ranking publication');
    for (const key of ['archive_checked_at', 'schedule_checked_at', 'defender_roster_checked_at'])
      requireFresh(data.source_health?.[key], 36, `Ranking source ${key}`);
  }
  if (path === '/data/simulation_forecasts.json') {
    // The offseason can have zero upcoming games. Draft coverage stays complete.
    if (!validateSimulationForecasts(data) || !Array.isArray(data.stat_columns) || !data.stat_columns.length ||
        new Set(data.draft.filter(p => p.pos === 'DST' && p.games === 17).map(p => p.team)).size !== 32)
      throw new Error('Incomplete simulation forecasts');
    requireFresh(data.generated_at, 36, 'Simulation publication');
    requireFresh(data.evidence_generated_at, 36, 'Simulation input snapshot');
  }
  if (path === '/data/simulation_values/index.json') {
    const latest = Array.isArray(data.snapshots) && data.snapshots.at(-1);
    if (data.schema_version !== 1 || data.model_version !== SIMULATION_VALUE_VERSION || latest?.model_version !== data.model_version ||
        !/^\d{4}-\d\d-\d\d$/.test(latest.date) || latest.path !== `${latest.date}.json` || latest.as_of !== data.updated_at)
      throw new Error('Incomplete simulated player value history');
    requireFresh(data.updated_at, 36, 'Simulation value publication');
  }
}

const checked = new Set();
const failures = [];
for (const path of pending) {
  const url = new URL(path, origin);
  if (checked.has(url.href)) continue;
  checked.add(url.href);
  try {
    let response;
    for (let attempt = 0; attempt < 3; attempt++) {
      try {
        response = await fetch(url, { signal: AbortSignal.timeout(15000), cache: 'no-store' });
        if (response.ok) break;
        throw new Error(`HTTP ${response.status}`);
      } catch (error) {
        if (attempt === 2) throw error;
        await new Promise(resolve => setTimeout(resolve, 1000 * (attempt + 1)));
      }
    }
    const body = await response.text();
    if (!body.trim()) throw new Error('Empty response');
    if (url.pathname.endsWith('.json')) checkSnapshot(url.pathname, JSON.parse(body));
    const page = url.pathname === '/' || url.pathname.endsWith('.html');
    if (page && (!/<html\b/i.test(body) || !/<main\b/i.test(body))) throw new Error('Expected website HTML with main content');
    if (!page && /^\s*<(?:!doctype|html)\b/i.test(body)) throw new Error('Expected asset, received HTML');
    if (page || /\.m?js$/.test(url.pathname)) {
      // Follow versioned module imports and new URL(..., import.meta.url) workers.
      // Do not execute downloaded scripts or follow their data/provider URLs.
      const references = page ? /<(?:script|link)\b[^>]*(?:src|href)=["']([^"']+)["']/gi
        : /\b(?:from\s*|import\s*\(?\s*|new\s+URL\s*\(\s*)["'](\.{0,2}\/[^"']+\.m?js(?:\?[^"']*)?)["']/g;
      for (const match of body.matchAll(references)) {
        const asset = new URL(match[1], url);
        if (asset.origin === origin.origin && /\.(?:css|m?js)$/.test(asset.pathname)) pending.add(asset.href);
      }
    }
    console.log(`PASS ${url.href}`);
  } catch (error) {
    failures.push(`${url.href}: ${error.message}`);
    console.error(`FAIL ${failures.at(-1)}`);
  }
}
console.log(`Checked ${checked.size} public URLs; ${failures.length} failure(s).`);
if (failures.length) process.exitCode = 1;

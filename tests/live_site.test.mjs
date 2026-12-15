import test from 'node:test';
import assert from 'node:assert/strict';
import {execFile} from 'node:child_process';
import {readFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';

const monitor = fileURLToPath(new URL('../scripts/check-live-site.mjs', import.meta.url));
const hoursAgo = hours => new Date(Date.now() - hours * 3600000).toISOString();

// Exercise the CLI against the actual site, keeping fixture dates independent
// of checkout age and injecting bad publications only into HTTP responses.
async function runMonitor(t, change = () => {}) {
  const requests = new Set();
  const server = createServer(async (req, res) => {
    const path = new URL(req.url, 'http://localhost').pathname;
    requests.add(path);
    try {
      const file = new URL('../docs' + (path === '/' ? '/index.html' : path), import.meta.url);
      const body = await readFile(file);
      if (!path.endsWith('.json')) return res.end(body);
      const data = JSON.parse(body);
      if (path.startsWith('/data/players/')) {
        // Keep the relative dates of saved market quotes when aging the fixture.
        const shift = Date.now() - 3600000 - Date.parse(data.updatedAt);
        if (data.leagues) for (const games of Object.values(data.leagues)) for (const game of Object.values(games)) {
          game.start = new Date(Date.parse(game.start) + shift).toISOString();
          for (const book of game.books) if (book.updatedAt) book.updatedAt = new Date(Date.parse(book.updatedAt) + shift).toISOString();
        }
        data.updatedAt = new Date(Date.parse(data.updatedAt) + shift).toISOString();
      }
      if (path.startsWith('/data/sports/')) {
        data.updatedAt = hoursAgo(1);
        if (data.leaders) data.leaders.updatedAt = hoursAgo(1);
        if (data.fcsLeaders) data.fcsLeaders.updatedAt = hoursAgo(1);
      }
      if (path === '/data/ranking_forecasts.json') {
        data.generated_at = hoursAgo(1);
        for (const key of ['archive_checked_at', 'schedule_checked_at', 'defender_roster_checked_at'])
          data.source_health[key] = hoursAgo(1);
      }
      if (path === '/data/simulation_forecasts.json') {
        data.generated_at = data.evidence_generated_at = hoursAgo(1);
        data.games = []; // The offseason has no pending regular-season games.
      }
      if (path === '/data/simulation_values/index.json')
        data.updated_at = data.snapshots.at(-1).as_of = hoursAgo(1);
      change(path, data);
      res.end(JSON.stringify(data));
    } catch {
      res.writeHead(404).end();
    }
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => server.close());
  const SITE_URL = `http://127.0.0.1:${server.address().port}/`;
  const {stdout} = await promisify(execFile)(process.execPath, [monitor], {env: {...process.env, SITE_URL}});
  return {stdout, requests};
}

test('monitor checks public calculators, workers, models and league files without fetching raw simulation inputs', async t => {
  const {requests, stdout} = await runMonitor(t);
  for (const path of ['matchup.html', 'trade.html', 'draft.html', 'sports.html', 'matchup-worker.mjs',
    'matchup-simulation.mjs', 'trade-calculator.mjs', 'draft-calculator.mjs', 'sport-standings.mjs',
    'forecast-fixtures.mjs', 'ranking-model.mjs', 'defender-model.mjs', 'simulation-rankings.mjs',
    'simulation-values.mjs', 'data/simulation_forecasts.json', 'data/simulation_values/index.json',
    ...['nba', 'nhl', 'mlb', 'cfb'].map(league => `data/sports/${league}.json`)])
    assert.ok(requests.has('/' + path), path);
  assert.ok(!requests.has('/data/simulation_inputs.json'));
  assert.match(stdout, /0 failure\(s\)/);
});

test('monitor alerts on stale player results even when game results are fresh', async t => {
  await assert.rejects(runMonitor(t, (path, data) => {
    if (data.league === 'NHL') data.leaders = {updatedAt: hoursAgo(9)};
    if (path === '/data/players/nba.json') data.updatedAt = hoursAgo(50);
    if (path === '/data/players/spreads.json') data.updatedAt = hoursAgo(17);
    if (data.league === 'CFB') data.fcsLeaders = {updatedAt: hoursAgo(9)};
    if (data.league === 'MLB') data.leaders = {updatedAt: hoursAgo(1), season: data.season, categories: []};
  }), error => {
    assert.match(error.stderr, /NHL leaderboard is stale/);
    assert.match(error.stderr, /NBA player history is stale/);
    assert.match(error.stderr, /Pregame lines is stale/);
    assert.match(error.stderr, /FCS leaderboard is stale/);
    assert.match(error.stderr, /Incomplete MLB player leaders/);
    return true;
  });
});

test('monitor reports independent schedule and simulation publication failures together', async t => {
  await assert.rejects(runMonitor(t, (path, data) => {
    if (data.league === 'NBA') data.updatedAt = hoursAgo(9);
    if (data.league === 'MLB') data.league = 'NBA';
    if (data.league === 'NHL') data.teams.pop();
    if (data.league === 'CFB') data.games = [];
    if (path === '/data/simulation_forecasts.json') data.evidence_generated_at = hoursAgo(37);
    if (path === '/data/simulation_values/index.json') data.snapshots.at(-1).as_of = hoursAgo(37);
  }), error => {
    assert.equal(error.code, 1);
    for (const reason of ['NBA is stale', 'Incomplete MLB publication', 'Incomplete NHL publication',
      'Incomplete CFB schedule', 'Simulation input snapshot is stale', 'Incomplete simulated player value history'])
      assert.ok(error.stderr.includes(reason), error.stderr);
    return true;
  });
});

function validId(id) {
  return typeof id === 'string' ? id.trim().length > 0 : Number.isSafeInteger(id);
}

function validScore(score) {
  return Number.isSafeInteger(score) && score >= 0;
}

function regularFinals(league, games, records) {
  // A game may come from both clubs' feeds. Keep a final over lagging updates.
  const finals = new Map();
  for (const game of games) {
    if (!validId(game?.id) || finals.has(game.id)) continue;
    if (game.status !== 'final' || game.phase !== 'regular') continue;
    if (!records.has(game.home) || !records.has(game.away) || game.home === game.away) continue;
    if (!validScore(game.homeScore) || !validScore(game.awayScore)) continue;
    if (game.homeScore === game.awayScore && league !== 'CFL') continue;
    const start = game.start ?? game.date;
    const time = typeof start === 'string' ? Date.parse(start) : NaN;
    if (!Number.isFinite(time)) continue;
    // In MLB, game two can have a known official date and no announced start.
    // Keep both games in series order without inventing a time for game two.
    const day = league === 'MLB' ? game.date ?? new Date(time).toISOString().slice(0, 10) : '';
    const number = league === 'MLB' && Number.isInteger(game.gameNumber) ? game.gameNumber : 1;
    finals.set(game.id, {game, time, day, number});
  }
  return [...finals.values()].sort((a, b) => a.day.localeCompare(b.day) || a.number - b.number || a.time - b.time ||
    String(a.game.id).localeCompare(String(b.game.id), 'en', {numeric:true}));
}

function addResult(team, game, home, league) {
  const scored = home ? game.homeScore : game.awayScore;
  const allowed = home ? game.awayScore : game.homeScore;
  const overtime = game.overtime === true;
  let result;
  if (scored > allowed) {
    result = 'W';
    team.wins++;
    if (!overtime) team.regulationWins++;
  } else if (scored === allowed) {
    result = 'T';
    team.ties++;
  } else if (league === 'NHL' && overtime) {
    result = 'OTL';
    team.overtimeLosses++;
  } else {
    result = 'L';
    team.losses++;
  }
  team.scored += scored;
  team.allowed += allowed;
  team.results.push(result);
  if (!game.neutralSite) (home ? team.homeResults : team.awayResults).push(result);
}

function recordText(results, league) {
  if (!results.length) return '—';
  const count = {W:0, L:0, T:0, OTL:0};
  for (const result of results) count[result]++;
  const record = [count.W, count.L];
  if (league === 'NHL') record.push(count.OTL);
  if (league === 'CFL') record.push(count.T);
  return record.join('-');
}

function streak(results) {
  if (!results.length) return '—';
  const last = results.at(-1);
  let count = 1;
  while (results[results.length - count - 1] === last) count++;
  return last + count;
}

// Display order for calculated records only. The feed lacks shootout and other
// details needed to reproduce every league's official playoff tiebreakers.
function compareTeams(league, a, b) {
  if (Boolean(a.played) !== Boolean(b.played)) return b.played - a.played;
  let order;
  if (league === 'NHL') {
    order = b.points - a.points || a.played - b.played || b.regulationWins - a.regulationWins;
  } else if (league === 'CFL') {
    order = b.points - a.points || b.wins - a.wins;
  } else {
    order = b.pct - a.pct;
  }
  return order || b.differential - a.differential ||
    String(a.name).localeCompare(String(b.name), 'en') || String(a.id).localeCompare(String(b.id), 'en');
}

// Compare results against the other tied clubs in the same CFL division or
// NBA conference. Keep other groups' display slots unchanged.
function compareHeadToHead(league, rows, finals) {
  const groups = new Map();
  rows.forEach((team, index) => {
    if (!team.played || !team.group) return;
    const key = JSON.stringify(league === 'CFL'
      ? [team.group, team.points, team.wins] : [team.group, team.pct]);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(index);
  });
  for (const slots of groups.values()) {
    if (slots.length < 2) continue;
    const tied = new Map(slots.map(index => [rows[index].id, {
      team: rows[index], played: 0, wins: 0, differential: 0,
    }]));
    for (const {game} of finals) {
      const home = tied.get(game.home), away = tied.get(game.away);
      if (!home || !away) continue;
      const margin = game.homeScore - game.awayScore;
      home.played++;
      away.played++;
      home.wins += margin > 0 ? 1 : margin === 0 ? .5 : 0;
      away.wins += margin < 0 ? 1 : margin === 0 ? .5 : 0;
      home.differential += margin;
      away.differential -= margin;
    }
    const results = [...tied.values()];
    if (results.some(result => !result.played)) continue;
    results.sort((a, b) => b.wins / b.played - a.wins / a.played ||
      (league === 'CFL' ? b.differential - a.differential : 0));
    slots.forEach((index, i) => {rows[index] = results[i].team;});
  }
}

/** Calculate league-wide standings from one season's regular-season final scores. */
export function standings(league, games, teams) {
  if (!['NBA', 'MLB', 'NHL', 'CFL'].includes(league)) {
    throw new RangeError(`Unknown league: ${league}`);
  }
  const records = new Map();
  for (const team of teams) {
    if (!validId(team?.id)) continue;
    records.set(team.id, {
      id: team.id, name: team.name, abbr: team.abbr, group: team.group,
      wins: 0, losses: 0, ties: 0, overtimeLosses: 0, regulationWins: 0, scored: 0, allowed: 0,
      results: [], homeResults: [], awayResults: [],
    });
  }
  const finals = regularFinals(league, games, records);
  for (const {game} of finals) {
    addResult(records.get(game.home), game, true, league);
    addResult(records.get(game.away), game, false, league);
  }

  const usePoints = league === 'NHL' || league === 'CFL';
  const rows = [...records.values()].map(({results, homeResults, awayResults, ...team}) => {
    const played = results.length;
    const points = usePoints ? 2 * team.wins + team.ties + team.overtimeLosses : null;
    const pct = !played ? null : usePoints ? points / (2 * played) : team.wins / played;
    return {
      ...team, played, points, pct, differential: team.scored - team.allowed,
      homeRecord: recordText(homeResults, league), awayRecord: recordText(awayResults, league),
      lastTen: recordText(results.slice(-10), league), streak: streak(results), gamesBehind: null,
    };
  }).sort((a, b) => compareTeams(league, a, b));
  if (league === 'CFL' || league === 'NBA') compareHeadToHead(league, rows, finals);
  if (!usePoints) {
    const leader = rows[0];
    for (const team of rows) {
      if (team.played) team.gamesBehind = (leader.wins - team.wins + team.losses - leader.losses) / 2;
    }
  }
  return rows;
}

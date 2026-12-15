function validId(id) {
  return typeof id === 'string' ? id.trim().length > 0 : Number.isSafeInteger(id);
}

function validScore(score) {
  return Number.isSafeInteger(score) && score >= 0;
}

function seasonFinals(league, games, records) {
  // College football's overall record also includes conference championships
  // ("other"), bowls and playoff games. Pro records end at the regular season.
  const phases = league === 'CFB' ? ['regular', 'other', 'playoffs'] : ['regular'];
  // A game may come from both clubs' feeds. Keep a final over lagging updates.
  const finals = new Map();
  for (const game of games) {
    if (!validId(game?.id) || finals.has(game.id)) continue;
    if (game.status !== 'final' || !phases.includes(game.phase)) continue;
    if (!records.has(game.home) || !records.has(game.away) || game.home === game.away) continue;
    if (!validScore(game.homeScore) || !validScore(game.awayScore)) continue;
    if (game.homeScore === game.awayScore) continue;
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
  } else if (league === 'NHL' && overtime) {
    result = 'OTL';
    team.overtimeLosses++;
  } else {
    result = 'L';
    team.losses++;
  }
  // A championship game can pair two conference members without counting
  // toward conference records. Other same-conference games can be exhibitions.
  if (league === 'CFB' && game.phase === 'regular' && game.conferenceGame === true) {
    if (result === 'W') team.conferenceWins++;
    else team.conferenceLosses++;
  }
  team.scored += scored;
  team.allowed += allowed;
  team.results.push(result);
  if (!game.neutralSite) (home ? team.homeResults : team.awayResults).push(result);
}

function recordText(results, league) {
  if (!results.length) return '—';
  const count = {W:0, L:0, OTL:0};
  for (const result of results) count[result]++;
  const record = [count.W, count.L];
  if (league === 'NHL') record.push(count.OTL);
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
function compareTeams(league, group, a, b) {
  if (Boolean(a.played) !== Boolean(b.played)) return b.played - a.played;
  let order;
  if (league === 'NHL') {
    order = b.points - a.points || a.played - b.played || b.regulationWins - a.regulationWins;
  } else if (league === 'CFB' && group) {
    order = (b.conferencePct ?? -1) - (a.conferencePct ?? -1) || b.pct - a.pct;
  } else {
    order = b.pct - a.pct;
  }
  return order || b.differential - a.differential ||
    String(a.name).localeCompare(String(b.name), 'en') || String(a.id).localeCompare(String(b.id), 'en');
}

// Compare tied NBA teams' head-to-head records within their own conference.
function compareHeadToHead(rows, finals) {
  const groups = new Map();
  rows.forEach((team, index) => {
    if (!team.played || !team.group) return;
    const key = JSON.stringify([team.group, team.pct]);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(index);
  });
  for (const slots of groups.values()) {
    if (slots.length < 2) continue;
    const tied = new Map(slots.map(index => [rows[index].id, {
      team: rows[index], played: 0, wins: 0,
    }]));
    for (const {game} of finals) {
      const home = tied.get(game.home), away = tied.get(game.away);
      if (!home || !away) continue;
      home.played++;
      away.played++;
      if (game.homeScore > game.awayScore) home.wins++;
      else away.wins++;
    }
    const results = [...tied.values()];
    if (results.some(result => !result.played)) continue;
    results.sort((a, b) => b.wins / b.played - a.wins / a.played);
    slots.forEach((index, i) => {rows[index] = results[i].team;});
  }
}

/** Calculate one season's standings. College football defaults to FBS. */
export function standings(league, games, teams, group = '', division = 'fbs') {
  if (!['NBA', 'MLB', 'NHL', 'CFB'].includes(league)) {
    throw new RangeError(`Unknown league: ${league}`);
  }
  if (league === 'CFB' && division !== 'fbs' && division !== 'fcs') {
    throw new RangeError(`Unknown college football subdivision: ${division}`);
  }
  const records = new Map();
  for (const team of teams) {
    if (!validId(team?.id)) continue;
    if (league === 'CFB' && team.fbs === true && team.fcs === true) {
      throw new Error(`Conflicting college football subdivisions for ${team.id}`);
    }
    records.set(team.id, {
      id: team.id, name: team.name, abbr: team.abbr, group: team.group,
      ...(league === 'CFB' ? {
        fbs: team.fbs === true, fcs: team.fcs === true, conferenceWins: 0, conferenceLosses: 0,
      } : {}),
      wins: 0, losses: 0, ties: 0, overtimeLosses: 0, regulationWins: 0, scored: 0, allowed: 0,
      results: [], homeResults: [], awayResults: [],
    });
  }
  const finals = seasonFinals(league, games, records);
  for (const {game} of finals) {
    addResult(records.get(game.home), game, true, league);
    addResult(records.get(game.away), game, false, league);
  }

  // A cross-subdivision game counts on each team's schedule. Non-Division I
  // opponents affect those records without appearing in either table.
  const included = [...records.values()].filter(team =>
    (league !== 'CFB' || team[division]) && (!group || team.group === group));
  const rows = included.map(({results, homeResults, awayResults, ...team}) => {
    const played = results.length;
    const points = league === 'NHL' ? 2 * team.wins + team.overtimeLosses : null;
    const pct = !played ? null : league === 'NHL' ? points / (2 * played) : team.wins / played;
    if (league === 'CFB') {
      const conferenceGames = team.conferenceWins + team.conferenceLosses;
      team.conferencePct = conferenceGames ? team.conferenceWins / conferenceGames : null;
    }
    return {
      ...team, played, points, pct, differential: team.scored - team.allowed,
      homeRecord: recordText(homeResults, league), awayRecord: recordText(awayResults, league),
      lastTen: recordText(results.slice(-10), league), streak: streak(results), gamesBehind: null,
    };
  }).sort((a, b) => compareTeams(league, group, a, b));
  if (league === 'NBA') compareHeadToHead(rows, finals);
  if (league === 'NBA' || league === 'MLB') {
    const leader = rows[0];
    for (const team of rows) {
      if (team.played) team.gamesBehind = (leader.wins - team.wins + team.losses - leader.losses) / 2;
    }
  }
  return rows;
}

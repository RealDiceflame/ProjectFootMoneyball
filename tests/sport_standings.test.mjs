import test from 'node:test';
import assert from 'node:assert/strict';
import {standings} from '../docs/sport-standings.mjs';

const teams = ['A', 'B', 'C', 'D'].map(id => ({
  id, name: 'Team ' + id, abbr: id, group: id <= 'B' ? 'East' : 'West',
}));
function game(day, home, away, homeScore, awayScore, extra = {}) {
  return {
    id: String(day), start: new Date(Date.UTC(2026, 5, day, 19)).toISOString(),
    home, away, homeScore, awayScore, status: 'final', phase: 'regular', overtime: false, ...extra,
  };
}

for (const league of ['NBA', 'MLB']) {
  test(`${league} orders by win rate before differential and keeps teams without a result`, () => {
    const rows = standings(league, [
      game(1, 'B', 'A', 4, 5, {overtime:true}), game(2, 'C', 'B', 0, 10),
      game(3, 'C', 'A', 3, 3), // Tied scores do not enter these league records.
    ], teams);
    assert.deepEqual(rows.map(r => [r.id, r.pct, r.gamesBehind, r.differential]), [
      ['A', 1, 0, 1], ['B', .5, .5, 9], ['C', 0, 1, -10], ['D', null, null, 0],
    ]);
    assert.ok(rows.every(r => r.points === null && !r.overtimeLosses && !r.ties));
    const b = rows[1];
    assert.equal(b.group, 'East');
    assert.deepEqual([b.played, b.wins, b.losses, b.homeRecord, b.awayRecord], [2, 1, 1, '0-1', '1-0']);
    assert.equal(rows[3].streak, '—');
    assert.equal(rows[3].lastTen, '—');
  });
}

test('Neutral-site games count in the standings and recent form but neither home nor away splits', () => {
  const [a, b] = standings('NBA', [
    game(1, 'A', 'B', 100, 98), game(2, 'B', 'A', 102, 114, {neutralSite:true}),
  ], teams);
  assert.deepEqual([a.played, a.streak, a.homeRecord, a.awayRecord], [2, 'W2', '1-0', '—']);
  assert.deepEqual([b.played, b.lastTen, b.homeRecord, b.awayRecord], [2, '0-2', '—', '0-1']);
});

test('NBA ties compare results within the conference, even with different games played', () => {
  const rows = standings('NBA', [
    game(1, 'A', 'B', 104, 101), game(2, 'B', 'C', 130, 90), game(3, 'C', 'A', 128, 100),
    game(4, 'B', 'D', 100, 90), game(5, 'D', 'B', 120, 117),
  ], teams);
  assert.deepEqual(rows.filter(r => r.group === 'East').map(r => r.id), ['A', 'B']);
});

test('NHL records overtime and shootout losses separately, with one point each', () => {
  const rows = standings('NHL', [
    game(1, 'A', 'B', 1, 0),
    game(2, 'B', 'A', 3, 4, {overtime:true}),
    game(3, 'C', 'B', 1, 2),
    game(4, 'A', 'B', 3, 2, {overtime:true}),
    game(5, 'C', 'A', 2, 2, {overtime:true}),
  ], teams);
  const [a, b, c] = rows;
  assert.deepEqual([a.id, a.wins, a.points, a.regulationWins, a.streak], ['A', 3, 6, 1, 'W3']);
  assert.deepEqual([b.id, b.played, b.losses, b.overtimeLosses, b.points, b.pct], ['B', 4, 1, 2, 4, .5]);
  assert.deepEqual([b.homeRecord, b.awayRecord, b.lastTen, b.streak], ['0-0-1', '1-1-1', '1-1-2', 'OTL1']);
  assert.deepEqual([c.id, c.losses, c.points, c.streak], ['C', 1, 0, 'L1']);
});

test('NHL points ties prioritize fewer games, then regulation wins', () => {
  const rows = standings('NHL', [
    game(1, 'A', 'D', 3, 2, {overtime:true}), game(2, 'C', 'D', 1, 0),
    game(3, 'B', 'D', 10, 0), game(4, 'D', 'B', 1, 0),
  ], teams);
  assert.deepEqual(rows.map(t => t.id), ['D', 'C', 'A', 'B']);
});

const colleges = [
  ...teams.map(t => ({...t, fbs: t.id !== 'D'})),
  {id: 'E', name: 'Independent', abbr: 'E', group: 'FBS Independents', fbs: true},
  {id: 'F', name: 'Other', abbr: 'F', group: 'Other'},
];

test('CFB shows FBS teams only but includes games against non-FBS opponents', () => {
  const rows = standings('CFB', [
    game(1, 'A', 'D', 21, 17), game(2, 'D', 'E', 30, 28, {overtime:true}),
    game(3, 'F', 'B', 14, 7), game(4, 'A', 'C', 21, 19),
  ], colleges);
  assert.deepEqual(rows.map(r => r.id).sort(), ['A', 'B', 'C', 'E']);
  assert.ok(rows.every(r => r.fbs && r.gamesBehind === null && r.points === null && r.conferencePct === null));
  const independent = rows.find(t => t.id === 'E');
  assert.deepEqual([independent.losses, independent.overtimeLosses, independent.awayRecord], [1, 0, '0-1']);
  assert.deepEqual([rows[0].wins, rows[0].scored, rows[0].allowed], [2, 42, 36]);
});

test('CFB conference titles, bowls and playoffs count overall without changing conference records', () => {
  const rows = standings('CFB', [
    game(1, 'A', 'B', 31, 21, {conferenceGame:true}),
    game(2, 'B', 'A', 34, 30, {conferenceGame:false}),
    game(3, 'A', 'B', 10, 24, {phase:'other', conferenceGame:true, neutralSite:true}),
    game(4, 'A', 'C', 21, 16, {phase:'playoffs', neutralSite:true}),
    game(5, 'B', 'A', 28, 20, {phase:'playoffs', conferenceGame:true}),
    game(6, 'C', 'A', 18, 20, {phase:'playoffs', status:'scheduled'}),
    game(7, 'A', 'B', 59, 0, {phase:'preseason', conferenceGame:true}),
  ], colleges);
  const a = rows.find(team => team.id === 'A');
  assert.deepEqual([a.played, a.wins, a.losses, a.streak, a.lastTen], [5, 2, 3, 'L1', '2-3']);
  assert.deepEqual([a.homeRecord, a.awayRecord], ['1-0', '0-2']);
  assert.deepEqual([a.conferenceWins, a.conferenceLosses, a.conferencePct], [1, 0, 1]);
});

test('CFB conference view orders by conference win rate while national view uses overall results', () => {
  const games = [
    game(1, 'A', 'B', 23, 20, {conferenceGame:true}), game(2, 'C', 'A', 31, 14),
    game(3, 'A', 'D', 10, 14), game(4, 'B', 'C', 27, 24), game(5, 'B', 'D', 41, 10),
  ];
  assert.deepEqual(standings('CFB', games, colleges).map(t => t.id), ['B', 'C', 'A', 'E']);
  assert.deepEqual(standings('CFB', games, colleges, 'East').map(t => [t.id, t.conferencePct, t.pct]),
    [['A', 1, 1/3], ['B', 0, 2/3]]);
  assert.deepEqual(standings('CFB', games, colleges, 'FBS Independents').map(t => [t.id, t.pct]), [['E', null]]);
  assert.deepEqual(standings('CFB', games, colleges, 'Unknown'), []);
});

const mixedColleges = [
  ...teams.map(t => ({...t, fbs: t.id === 'A', fcs: t.id !== 'A'})),
  {id:'X', name:'Opponent', abbr:'X', group:'Other opponents', fbs:false, fcs:false},
];

test('FBS-FCS games count once in both tables and non-Division I opponents stay out', () => {
  const cross = game(1, 'A', 'B', 20, 27, {conferenceGame:false});
  const schedule = [cross, {...cross}, game(2, 'X', 'B', 3, 14), game(3, 'C', 'A', 20, 23)];
  const fbs = standings('CFB', schedule, mixedColleges);
  const fcs = standings('CFB', schedule, mixedColleges, '', 'fcs');
  assert.deepEqual(fbs, standings('CFB', schedule, mixedColleges, '', 'fbs'));
  assert.deepEqual(fbs.map(t => [t.id, t.wins, t.losses, t.conferencePct]), [['A', 1, 1, null]]);
  assert.deepEqual(fcs.map(t => [t.id, t.wins, t.losses, t.conferencePct]), [
    ['B', 2, 0, null], ['C', 0, 1, null], ['D', 0, 0, null],
  ]);
  assert.ok(fcs.every(t => t.fcs && !t.fbs));
  assert.deepEqual(standings('CFB', schedule, mixedColleges, 'East', 'fcs').map(t => t.id), ['B']);
});

test('FCS championship and playoff rematches change overall results without altering conference order', () => {
  const schedule = [
    game(1, 'C', 'D', 35, 14, {conferenceGame:true}),
    game(2, 'C', 'B', 10, 14),
    game(3, 'D', 'C', 34, 28, {phase:'other', conferenceGame:true, neutralSite:true}),
    game(4, 'D', 'C', 21, 20, {phase:'playoffs', conferenceGame:true, overtime:true}),
    game(5, 'B', 'D', 10, 0, {phase:'playoffs', status:'live'}),
    game(6, 'D', 'B', null, null, {phase:'playoffs', status:'scheduled'}),
  ];
  const rows = standings('CFB', schedule, mixedColleges, 'West', 'fcs');
  assert.deepEqual(rows.map(t => [t.id, t.conferenceWins, t.conferenceLosses, t.wins, t.losses]), [
    ['C', 1, 0, 1, 3], ['D', 0, 1, 2, 1],
  ]);
  assert.deepEqual([rows[1].streak, rows[1].homeRecord, rows[1].awayRecord], ['W2', '1-0', '0-1']);
  assert.deepEqual(standings('CFB', schedule, mixedColleges, '', 'fcs').map(t => t.id), ['B', 'D', 'C']);
});

test('College football fails on ambiguous subdivisions', () => {
  assert.throws(() => standings('CFB', [], mixedColleges, '', 'all'), RangeError);
  assert.throws(() => standings('CFB', [], [{id:'A', fbs:true, fcs:true}]), /Conflicting/);
});

test('Only known opponents and complete regular-season finals count once per game id', () => {
  const invalid = [
    ...['preseason', 'playoffs', 'other', null].map(phase => ({phase})),
    ...['postponed', 'canceled', 'live', 'scheduled', null].map(status => ({status})),
    ...[null, undefined, -1, 0.5, '1', false, Infinity, NaN].map(homeScore => ({homeScore})),
    {awayScore:null}, {id:''}, {id:null}, {away:'A'}, {home:'Z'}, {away:'Z'}, {start:'invalid'}, {start:null},
  ];
  const final = game(30, 'A', 'B', 0, 1, {start:null, date:'2026-06-30'});
  const rows = standings('MLB', [
    ...invalid.map((patch, i) => game(i + 1, 'A', 'B', 3, 4, patch)),
    final, {...final}, {...final, status:'live'},
  ], teams);
  assert.equal(rows.reduce((sum, row) => sum + row.played, 0), 2);
  assert.deepEqual([rows[0].id, rows[0].wins, rows[0].scored, rows[0].allowed], ['B', 1, 1, 0]);
});

test('Streaks and last ten use game times, preserve doubleheaders and leave the source unchanged', () => {
  const games = Array.from({length:12}, (_,i) => game(i+1, 'A', 'B', i === 1 ? 0 : 4, 1));
  games.push(game(12, 'A', 'B', 0, 3, {id:'second', start:'2026-06-12T22:00:00Z'}));
  games.reverse();
  const original = structuredClone({teams, games});
  const [a, b] = standings('MLB', games, teams);
  assert.deepEqual([a.played, a.wins, a.streak, a.lastTen], [13, 11, 'L1', '9-1']);
  assert.deepEqual([b.played, b.wins, b.streak, b.lastTen], [13, 2, 'W1', '1-9']);
  assert.deepEqual({teams, games}, original);
});

test('MLB doubleheaders respect game number when the second start is unknown', () => {
  const date = '2026-09-25';
  const rows = standings('MLB', [
    game(25, 'A', 'B', 6, 3, {id:'1', date, gameNumber:2, start:null}),
    game(25, 'A', 'B', 0, 2, {id:'2', date, gameNumber:1, start:date + 'T20:05:00Z'}),
  ], teams);
  assert.deepEqual(rows.slice(0, 2).map(r => [r.id, r.streak, r.lastTen]), [['A', 'W1', '1-1'], ['B', 'L1', '1-1']]);
});

test('Tied records fall back to differential then name, with empty schedules supported', () => {
  const rows = standings('NBA', [game(1, 'B', 'C', 4, 2), game(2, 'A', 'D', 4, 3)], teams);
  assert.deepEqual(rows.map(t => t.id), ['B', 'A', 'D', 'C']);
  assert.deepEqual(standings('NBA', [], [...teams].reverse()).map(t => t.id), ['A', 'B', 'C', 'D']);
  assert.deepEqual(standings('MLB', [], []), []);
  assert.throws(() => standings('unknown', [], []), RangeError);
});

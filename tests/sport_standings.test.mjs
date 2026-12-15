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

test('CFL awards both teams one point for a draw and treats overtime losses as ordinary losses', () => {
  const rows = standings('CFL', [
    game(1, 'A', 'C', 23, 20, {overtime:true}),
    game(2, 'B', 'C', 24, 24, {overtime:true}), game(3, 'C', 'B', 9, 9, {overtime:true}),
  ], teams);
  assert.deepEqual(rows.map(t => [t.id, t.points, t.lastTen]), [
    ['A', 2, '1-0-0'], ['B', 2, '0-0-2'], ['C', 2, '0-1-2'], ['D', 0, '—'],
  ]);
  const c = rows[2];
  assert.deepEqual([c.ties, c.streak, c.overtimeLosses, c.pct, c.scored, c.allowed], [2, 'T2', 0, 1/3, 53, 56]);
});

test('CFL ties on points and wins favor the division series over full-season differential', () => {
  const rows = standings('CFL', [
    game(1, 'A', 'B', 21, 20), game(2, 'B', 'C', 34, 0), game(3, 'C', 'A', 40, 0),
  ], teams);
  assert.deepEqual(rows.filter(r => r.group === 'East').map(r => r.id), ['A', 'B']);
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

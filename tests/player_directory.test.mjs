import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import test from "node:test";
import {chartPoints, directoryRoute, fold, statSeries, statText, validDirectory} from "../docs/player-directory.mjs";

test("league and subdivision routing excludes query values from other sports", () => {
  assert.deepEqual(directoryRoute("?league=CFB&division=fcs&player=8"),
    {league:"cfb", division:"fcs", query:"league=cfb&division=fcs"});
  assert.deepEqual(directoryRoute("?league=cfb"), {league:"cfb", division:"fbs", query:"league=cfb"});
  assert.deepEqual(directoryRoute("?league=NBA&division=fcs"), {league:"nba", division:"", query:"league=nba"});
  for (const unknown of ["", "?league=invalid", "?league=constructor"])
    assert.deepEqual(directoryRoute(unknown), {league:"nfl", division:"", query:"league=nfl"});
});

test("name search ignores common accents, hyphens and apostrophes", () => {
  assert.equal(fold("  José O’Neal-Jr. "), "jose onealjr");
  assert.equal(fold("D'Angelo"), "dangelo");
  assert.equal(fold("Dončić"), fold("Doncic"));
});

test("sport-specific rates and zeroes retain precision while unavailable data stays blank", () => {
  for (const key of ["avg", "ops", "savePct"]) assert.equal(statText(key, .9), "0.900");
  for (const key of ["goalsAgainstAverage", "era", "whip"]) assert.equal(statText(key, 2), "2.00");
  for (const key of ["avgPoints", "inningsPitched", "fieldGoalPct"]) assert.equal(statText(key, 7), "7.0");
  assert.equal(statText("goals", 0), "0");
  assert.equal(statText("passingYards", 1024), "1,024");
  for (const value of [NaN, null, undefined]) assert.equal(statText("goals", value), "—");
});

test("history preserves team changes, missing groups, negative values and actual zeroes", () => {
  const p = {seasons: [
    {season:"2026", team:"ABC", stats:{hitting:[21, 0]}},
    {season:"2025", team:"XYZ", stats:{pitching:[3, 2]}},
    {season:"2024", team:"XYZ", stats:{hitting:[41, 9]}},
  ]};
  assert.deepEqual(statSeries(p, "hitting", 1), [
    {season:"2026", team:"ABC", value:0},
    {season:"2025", team:"XYZ", value:null},
    {season:"2024", team:"XYZ", value:9},
  ]);
  assert.deepEqual(chartPoints("plusMinus", [-2, 0, 6, null].map(value => ({value}))), [
    {offset:0, length:25}, {offset:25, length:0}, {offset:25, length:75}, {offset:25, length:0},
  ]);
  assert.deepEqual(chartPoints("goals", [{value:0}, {value:null}]), [
    {offset:0, length:0}, {offset:0, length:0},
  ]);
});

test("innings comparisons interpret one or two outs as thirds", () => {
  const rows = [{value:1.1}, {value:2.2}];
  const points = chartPoints("inningsPitched", rows);
  assert.equal(points[0].length, 50);
  assert.equal(points[1].length, 100);
  assert.equal(statText("inningsPitched", rows[0].value), "1.1");
  const fractional = chartPoints("inningsPitched", [{value:1.2},{value:5}]);
  assert.ok(Math.abs(fractional[0].length - 100 / 3) < 1e-8);
});

test("each league has distinct profiles and an unambiguous history of recorded seasons", async () => {
  for (const key of ["nfl", "nba", "mlb", "nhl", "cfb"]) {
    const file = new URL("../docs/data/players/" + key + ".json", import.meta.url);
    const data = JSON.parse(await readFile(file, "utf8"));
    assert.equal(validDirectory(data, key), true, key);
    assert.ok(data.players.some(p => p.seasons.length > 1), key);
    if (key === "cfb") assert.deepEqual(new Set(data.players.map(p => p.division)), new Set(["fbs", "fcs"]));
    for (const p of data.players) {
      assert.ok(p.seasons.every((s, i, all) => i === 0 || all[i-1].season > s.season), key + " " + p.id);
    }
  }
});

test("directories reject duplicate identities, incorrect leagues, unknown groups and bad numbers", () => {
  const player = {id:"1", name:"Example", team:"A", division:"fbs",
    seasons:[{season:"2026", team:"A", stats:{offense:[0]}}]};
  const team = {schemaVersion:1, league:"CFB", season:"2026", updatedAt:"2026-12-01T12:00:00Z",
    source:{name:"Fixture", url:"https://example.test/players"}, groups:[{id:"offense", label:"Offense",
      columns:[{key:"yards", label:"YDS", title:"Yards"}]}], players:[player]};
  assert.equal(validDirectory(team, "cfb"), true);
  assert.equal(validDirectory(team, "nba"), false);
  assert.equal(validDirectory({...team, players:[player, player]}, "cfb"), false);
  assert.equal(validDirectory({...team, players:[{...player, division:"invalid"}]}, "cfb"), false);
  for (const stats of [{}, {defense:[2]}, {offense:[]}, {offense:[1,2]}, {offense:[Infinity]}, {offense:["2"]}]) {
    const bad = {...player, seasons:[{...player.seasons[0], stats}]};
    assert.equal(validDirectory({...team, players:[bad]}, "cfb"), false);
  }
});

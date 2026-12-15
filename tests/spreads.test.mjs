import test from "node:test";
import assert from "node:assert/strict";
import {pregameMarket, spreadText} from "../docs/sportsbook-lines.mjs";

const now = Date.parse("2026-12-15T20:00:00Z");
const at = hours => new Date(now + 3600000 * hours).toISOString();
const game = {id:"match", home:"a", away:"b", status:"scheduled", start:at(4)};

function lines() {
  const books = [{name:"Book One", homeSpread:-3, updatedAt:at(-1)},
                 {name:"Book Two", homeSpread:-3.5, updatedAt:null}];
  const quote = {home:"a", away:"b", start:game.start, homeSpread:-3.25, books};
  const data = {schemaVersion:1, updatedAt:at(0), leagues:{NBA:{match:quote}}};
  return {data, quote, books};
}

test("a valid two-book mean, a single-book line and an even game remain distinguishable", () => {
  const {data, quote, books} = lines();
  assert.equal(pregameMarket(data, "NBA", game, now), quote);
  assert.equal(spreadText("HOME", "AWAY", quote.homeSpread), "HOME -3.25");
  assert.equal(spreadText("HOME", "AWAY", 1.5), "AWAY -1.5");
  books.pop();
  quote.homeSpread = books[0].homeSpread = 0;
  assert.equal(pregameMarket(data, "NBA", game, now).books.length, 1);
  assert.equal(spreadText("HOME", "AWAY", quote.homeSpread), "Pick’em");
  assert.equal(spreadText("HOME", "AWAY", -0), "Pick’em");
  assert.equal(pregameMarket(undefined, "NBA", game, now), null);
});

test("pregame matching uses the league, event ID, teams and exact start, including NFL time zones", () => {
  const {data, quote} = lines();
  const nfl = {game_id:"nfl", home:"a", away:"b", kickoff:"2026-12-15T19:00:00-05:00"};
  data.leagues.NFL = {nfl:quote};
  assert.equal(pregameMarket(data, "NFL", nfl, now), quote);
  assert.equal(pregameMarket(data, "CFB", game, now), null);
  for (const change of [{id:"different"}, {home:"b",away:"a"}, {start:at(5)}, {start:null},
    {status:"live"}, {status:"postponed"}, {status:"canceled"}, {status:"final"}]) {
    assert.equal(pregameMarket(data, "NBA", {...game, ...change}, now), null, JSON.stringify(change));
  }
  assert.equal(pregameMarket(data, "NBA", game, Date.parse(game.start)), null);
  quote.start = at(169);
  assert.equal(pregameMarket(data, "NBA", {...game, start:quote.start}, now), null);
});

test("malformed, duplicate, stale and incorrectly averaged quotes are excluded", () => {
  for (const change of [
    ({data}) => data.schemaVersion = 2,
    ({data}) => data.updatedAt = at(-15),
    ({data}) => data.updatedAt = at(1),
    ({data}) => data.updatedAt = "unknown",
    ({quote}) => quote.books = [],
    ({quote}) => quote.homeSpread = -3.26,
    ({quote}) => quote.homeSpread = "3.25",
    ({books}) => books[0].name = " ",
    ({books}) => books[0].name = "book TWO",
    ({books}) => books[0].homeSpread = Infinity,
    ({books}) => books[0].updatedAt = at(-15),
    ({books}) => books[0].updatedAt = at(1),
    ({books}) => books[0].updatedAt = "unknown",
  ]) {
    const fixture = lines();
    change(fixture);
    assert.equal(pregameMarket(fixture.data, "NBA", game, now), null, String(change));
  }
});

test("round a sportsbook mean only at the final hundredth", () => {
  const {data, quote, books} = lines();
  books.push({name:"Third book", homeSpread:-3});
  quote.homeSpread = -3.17;
  assert.equal(pregameMarket(data, "NBA", game, now), quote);
  quote.homeSpread = -3.16;
  assert.equal(pregameMarket(data, "NBA", game, now), null);
});

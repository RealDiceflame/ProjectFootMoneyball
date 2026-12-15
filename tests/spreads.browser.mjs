import {test, before, after} from "node:test";
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import {readFile} from "node:fs/promises";

const engines = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || "playwright");
const origin = "https://outlierbaseline.test";
const now = Date.parse("2026-12-15T16:00:00Z");
const at = minutes => new Date(now + minutes * 60000).toISOString();
let browser;
before(async () => {
  const engine = process.env.BROWSER_ENGINE || "chromium", channel = process.env.BROWSER_CHANNEL || "msedge";
  browser = await engines[engine].launch({headless:true,
    ...(engine === "chromium" && channel !== "chromium" ? {channel} : {})});
});
after(async () => { await browser?.close(); });

function fixture(league, division) {
  const first = {id:"first", date:"2026-12-15", start:at(60), home:"a", away:"b", status:"scheduled",
    homeScore:null, awayScore:null, phase:"regular", overtime:false, conferenceGame:false};
  const teams = [{id:"a", name:"Home Team", abbr:"HOM"}, {id:"b", name:"Away Team", abbr:"AWY"}]
    .map(team => ({...team, group:"Sample", fbs:division === "fbs", fcs:division === "fcs"}));
  const schedule = {schemaVersion:1, season:"2026", league, source:{name:"Schedule",url:"https://example.org/"},
    updatedAt:at(0), teams, games:[first, {...first,id:"second",start:at(120),gameNumber:2},
      {...first,id:"third",start:at(180)}, {...first,id:"completed",start:at(-200),status:"final",homeScore:7,awayScore:3}]};
  const lines = {
    first:{home:"a",away:"b",start:first.start,homeSpread:-3.25,books:[
      {name:"First Book",homeSpread:-3,updatedAt:at(-10)}, {name:"Second Book",homeSpread:-3.5,updatedAt:null}]},
    second:{home:"a",away:"b",start:at(120),homeSpread:1.5,books:[
      {name:"Second Book",homeSpread:1.5,updatedAt:null}]},
  };
  const spreads = {schemaVersion:1, updatedAt:at(0), sources:[{name:"Market feed",url:"https://example.org/"}],
    leagues:{[league]:lines}};
  return {schedule, spreads, lines};
}

async function open(t, league, {division, setup} = {}) {
  const context = await browser.newContext({viewport:{width:320,height:800}, locale:"en-US", reducedMotion:"reduce"});
  const page = await context.newPage(), errors = [];
  t.after(async () => { await context.close(); assert.deepEqual(errors, []); });
  page.on("pageerror", error => errors.push(error.message));
  page.setDefaultTimeout(10000);
  const state = fixture(league, division);
  setup?.(state);
  await context.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) {
      errors.push("Unexpected provider request " + url.hostname);
      return route.abort();
    }
    if (url.pathname === "/data/players/spreads.json") {
      return state.unavailable ? route.fulfill({status:503,body:"Unavailable"}) : route.fulfill({json:state.spreads});
    }
    if (url.pathname === "/data/update_status.json") {
      return route.fulfill({json:{status:"success",completed_at:at(0),sources:{}}});
    }
    if (url.pathname === "/data/nfl_odds.json" || url.pathname === "/data/sports/" + league.toLowerCase() + ".json") {
      return route.fulfill({json:state.schedule});
    }
    const asset = /^\/[a-z0-9-]+\.(css|html|m?js)$/.exec(url.pathname);
    if (asset) return route.fulfill({
      contentType: {html:"text/html",css:"text/css",js:"text/javascript",mjs:"text/javascript"}[asset[1]] + "; charset=utf-8",
      body:await readFile(new URL("../docs" + url.pathname, import.meta.url)),
    });
    return route.abort();
  });
  await page.clock.install({time:new Date(now)});
  const path = league === "NFL" ? "/odds.html" : "/sports.html?league=" + league.toLowerCase() +
      (division === "fcs" ? "&division=fcs" : "");
  await page.goto(origin + path);
  await page.locator(".pregame-line").first().waitFor();
  return {page,state};
}

async function checkWidth(page) {
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth &&
    [...document.querySelectorAll(".pregame-line summary")].every(node => {
      const box = node.getBoundingClientRect();
      return box.height >= 44 && box.left >= 0 && box.right <= innerWidth;
    })), "Expandable pregame quotes fit the phone with full-height tap targets");
}

for (const [league, division, label] of [["NBA",null,"Spread"],["MLB",null,"Run line"],["NHL",null,"Puck line"],
  ["CFB","fbs","Spread"],["CFB","fcs","Spread"]]) {
  test((division || league) + " game cards distinguish averages, single books and no market", async t => {
    const {page} = await open(t, league, {division});
    const line = id => page.locator('[data-game="' + id + '"] .pregame-line');
    const first = line("first"), second = line("second");
    await first.locator("summary").click();
    assert.equal(await first.locator("summary span").textContent(), label + " avg · 2 books");
    assert.equal(await first.locator("summary strong").textContent(), "HOM -3.25");
    assert.deepEqual(await first.locator("details > div b").allTextContents(),
      ["AWY +3 / HOM -3","AWY +3.5 / HOM -3.5"]);
    assert.match(await first.locator("small").textContent(), /Market feed.*Checked.*ET/);
    assert.equal(await second.locator("summary span").textContent(), label + " · Second Book");
    assert.equal(await second.locator("summary strong").textContent(), "AWY -1.5");
    assert.equal(await line("third").textContent(), label + " unavailable");
    assert.equal(await line("completed").count(), 0);
    await checkWidth(page);
    await page.setViewportSize({width:1366,height:800});
    await checkWidth(page);
  });
}

test("a refreshed start drops the old quote and kickoff hides a newly matched quote", async t => {
  const {page,state} = await open(t, "NBA");
  const first = page.locator('[data-game="first"] .pregame-line');
  await first.locator("summary").waitFor();
  state.schedule.games[0].start = at(30);
  state.schedule.updatedAt = at(5);
  await page.clock.fastForward(301000);
  await first.getByText("Spread unavailable").waitFor();
  state.lines.first.start = at(30);
  state.spreads.updatedAt = at(10);
  await page.clock.fastForward(301000);
  await first.locator("summary").waitFor();
  state.unavailable = true;
  await page.clock.fastForward(21 * 60000);
  await first.getByText("Spread unavailable").waitFor();
  assert.equal(await first.locator("details").count(), 0);
  assert.equal(await page.locator('[data-game="second"] summary strong').textContent(), "AWY -1.5");
});

test("the line feed recovers on its own and a stale quote cannot become a pick’em", async t => {
  const {page,state} = await open(t, "NHL", {setup(s) { s.unavailable = true; }});
  const line = page.locator('[data-game="second"] .pregame-line');
  assert.equal(await line.textContent(), "Puck line unavailable");
  assert.deepEqual(await page.locator('[data-game="completed"] .sports-result').allTextContents(), ["3","7"]);
  state.unavailable = false;
  state.lines.second.homeSpread = state.lines.second.books[0].homeSpread = 0;
  state.lines.second.books[0].updatedAt = at(-830);
  await page.clock.fastForward(301000);
  await line.locator("summary").getByText("Pick’em").waitFor();
  await page.clock.fastForward(6 * 60000);
  await line.getByText("Puck line unavailable").waitFor();
  assert.equal(await line.locator("summary").count(), 0);
});

test("a new line preserves an expanded card and keyboard focus, even if an older response follows", async t => {
  const {page,state} = await open(t, "CFB", {division:"fcs"});
  const first = page.locator('[data-game="first"] .pregame-line');
  const summary = first.locator("summary");
  await summary.focus();
  await summary.press("Enter");
  await first.locator("details[open]").waitFor();
  state.spreads.updatedAt = at(5);
  state.lines.first.books[0].homeSpread = -4;
  state.lines.first.homeSpread = -3.75;
  await page.clock.fastForward(301000);
  await summary.getByText("HOM -3.75").waitFor();
  assert.equal(await first.locator("details[open] summary:focus").count(), 1);
  state.spreads.updatedAt = at(1);
  state.lines.first.books[0].homeSpread = -3;
  state.lines.first.homeSpread = -3.25;
  const response = page.waitForResponse(r => r.url().endsWith("/data/players/spreads.json"));
  await page.clock.fastForward(301000);
  await (await response).finished();
  assert.equal(await summary.locator("strong").textContent(), "HOM -3.75");
});

test("NFL odds cards show the independent sportsbook average using the archived kickoff and team abbreviations", async t => {
  const {page} = await open(t, "NFL", {setup(state) {
    const game = {game_id:"2026_15_SF_LAC", week:15, home:"LAC", away:"SF", home_name:"Los Angeles Chargers",
      away_name:"San Francisco 49ers", kickoff:"2026-12-15T12:00:00-05:00", rows:[]};
    state.schedule = {season:2026, generated_at:at(0), weeks:[15], games:[game], has_sportsbooks:false,
      source_health:{sportsbooks:{status:"not_configured"}}, sources:{}};
    state.spreads.leagues.NFL = {[game.game_id]:{...state.lines.first, home:"LAC",away:"SF"}};
  }});
  const line = page.locator("#odds-games .odds-game-card .pregame-line");
  await line.locator("summary").click();
  assert.equal(await line.locator("summary strong").textContent(), "LAC -3.25");
  assert.match(await line.locator("details").textContent(), /SF \+3 \/ LAC -3/);
  await checkWidth(page);
  await page.fill("#odds-search", "Chargers");
  assert.equal(await line.locator("summary strong").textContent(), "LAC -3.25");
});

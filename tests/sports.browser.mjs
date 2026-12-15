import {test, before, after} from "node:test";
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import {readFile} from "node:fs/promises";
import {resolve} from "node:path";

const engines = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || "playwright");
const base = "https://outlierbaseline.test";
const ready = page => page.locator('#sports-workspace[aria-busy="false"]').waitFor();
let browser;
before(async () => {
  const engine = process.env.BROWSER_ENGINE || "chromium", channel = process.env.BROWSER_CHANNEL || "msedge";
  browser = await engines[engine].launch({headless: true, ...(engine === "chromium" && channel !== "chromium" ? {channel} : {})});
});
after(async () => { await browser?.close(); });

function fixture(league = "NHL") {
  const teams = [
    {id:"a", name:"Home Team", abbr:"HOM", group:"East"},
    {id:"b", name:"Away Team", abbr:"AWY", group:"West"},
    {id:"c", name:"Third Team", abbr:"THD", group:"East"},
  ];
  const games = Array.from({length: 8}, (_, i) => ({
    id:"g" + i, date:"2026-12-0" + (i + 1), start:"2026-12-0" + (i + 1) + "T22:00:00Z",
    home:"a", away:"b", homeScore:2, awayScore:0, status:"final", overtime:i === 7,
    phase:i === 6 ? "playoffs" : "regular", venue:"Example stadium",
  }));
  if (league === "CFL") games[7].awayScore = 2;
  for (const status of ["scheduled", "live", "postponed", "canceled"]) games.push({
    ...games[0], status, id:status, date:"2026-12-15", start:"2026-12-16T02:00:00Z",
    home:"c", homeScore:null, awayScore:null,
  });
  games.push({...games[8], id:"tbd", date:"2026-12-16", start:null});
  return {schemaVersion:1, source:{name:"Example sports", url:"https://example.org/schedule"},
    league, season:"2026", updatedAt:"2026-12-15T16:00:00Z", teams, games};
}

// Serve only the application assets and local league snapshots. No provider traffic.
async function open(t, data, query = "", {unavailable = false, loading = false} = {}) {
  const context = await browser.newContext({viewport:{width:1440, height:940}, locale:"en-US", timezoneId:"America/Los_Angeles"});
  const page = await context.newPage(), errors = [];
  t.after(async () => { await context.close(); assert.deepEqual(errors, []); });
  page.setDefaultTimeout(7000);
  page.on("pageerror", error => errors.push(error.message));
  const state = {data, requests:0, unavailable};
  const gate = new Promise(resolve => { state.release = resolve; });
  await context.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.origin === base && url.pathname === "/data/sports/" + data.league.toLowerCase() + ".json") {
      state.requests++;
      if (loading) await gate;
      return state.unavailable ? route.fulfill({status:503, body:"Unavailable"}) : route.fulfill({json:state.data});
    }
    const asset = /^\/[a-z-]+\.(css|html|m?js)$/.exec(url.pathname);
    if (url.origin === base && asset) return route.fulfill({
      contentType: {"html":"text/html", "css":"text/css", "mjs":"text/javascript", "js":"text/javascript"}[asset[1]] + "; charset=utf-8",
      body:await readFile(new URL("../docs" + url.pathname, import.meta.url)),
    });
    if (url.pathname !== "/favicon.ico") errors.push("Unexpected request " + url.href);
    return route.abort();
  });
  await page.clock.install({time:new Date(Date.parse(data.updatedAt) + 60 * 60 * 1000)});
  await page.goto(base + "/sports.html?league=" + data.league.toLowerCase() + query);
  if (!loading) await ready(page);
  return {page, state};
}

for (const league of ["NBA", "MLB", "NHL", "CFL"]) {
  test(league + " shows league-specific standings, official links and only saved games", async t => {
    const data = fixture(league), {page} = await open(t, data);
    assert.equal(await page.locator(".league-switcher a[aria-current]").textContent(), league);
    assert.equal(await page.locator(".lab-navigation,.lab-nav-menu").count(), 0);
    assert.equal(await page.locator("#sports-source a").getAttribute("href"), data.source.url);
    assert.equal(await page.locator("#sports-official a").count(), 2);
    const columns = league === "NHL" ? ["OTL", "PTS"] : league === "CFL" ? ["T", "PTS"] : ["PCT"];
    assert.deepEqual(await page.locator("thead th").allTextContents(), ["Team", "W", "L", ...columns]);
    const first = league === "NHL" ? ["7","0","0","14"] : league === "CFL" ? ["6","0","1","13"] : ["7","0","1.000"];
    assert.deepEqual(await page.locator("tbody tr:first-child td").allTextContents(), first);
    assert.deepEqual(await page.locator('[data-game="g7"] .sports-result').allTextContents(), [league === "CFL" ? "2" : "0", "2"]);
    assert.equal(await page.locator('[data-game="scheduled"] .sports-game-state').textContent(), "9:00 PM ET");
    assert.equal(await page.locator('[data-game="tbd"] .sports-game-state').textContent(), "Time TBD");
    assert.deepEqual(await page.locator('[data-game="live"] .sports-result').allTextContents(), ["—", "—"]);
    assert.equal(await page.locator('[data-range="results"] article').count(), 6);
    await page.locator('[data-range="results"] button').click();
    assert.equal(await page.locator('[data-range="results"] article').count(), 8);
    assert.equal(await page.locator("a:focus").getAttribute("data-focus-key"), "g1-away");
  });
}

test("the second game of a doubleheader can have no start time and neutral sites are labeled", async t => {
  const data = fixture("MLB");
  data.games[7].gameNumber = 1;
  data.games.push({...data.games[7], id:"extra", start:null, gameNumber:2, overtime:false});
  data.games[8].neutralSite = true;
  const {page} = await open(t, data);
  assert.deepEqual(await page.locator('[data-range="results"] article').evaluateAll(cards => cards.slice(0, 2).map(card => card.dataset.game)), ["extra", "g7"]);
  assert.match(await page.locator('[data-game="extra"]').textContent(), /Game 2/);
  assert.match(await page.locator('[data-game="g7"]').textContent(), /Game 1/);
  assert.match(await page.locator('[data-game="scheduled"]').textContent(), /Neutral site/);
});

test("team links preserve a shareable view with past and upcoming games, groups, date and stage", async t => {
  const {page} = await open(t, fixture());
  await page.locator('[data-game="scheduled"] a').first().click();
  await ready(page);
  assert.equal(await page.locator("#team-heading").textContent(), "Away Team");
  assert.deepEqual(await page.locator("#sports-team-summary dd").allTextContents(), ["0–6–1", "—", "0-6-1", "0-6-1", "OTL1"]);
  assert.equal(await page.locator('[data-range="upcoming"] article').count(), 2);
  assert.equal(await page.locator("tbody [aria-current]").count(), 1);
  await page.selectOption("#sports-group", "West");
  assert.equal(await page.locator("tbody tr").count(), 1);
  await page.selectOption("#sports-range", "results");
  await page.selectOption("#sports-phase", "playoffs");
  await page.selectOption("#sports-day", "2026-12-07");
  await page.reload();
  await ready(page);
  assert.equal(await page.locator("#sports-games article").getAttribute("data-game"), "g6");
  assert.equal(await page.locator("#sports-team").inputValue(), "b");
  assert.equal(await page.locator("#sports-group").inputValue(), "West");
  await page.selectOption("#sports-phase", "regular");
  assert.match(await page.locator("#sports-games").textContent(), /No games match/);
  await page.selectOption("#sports-team", "a");
  assert.equal(await page.locator("#sports-game-count").textContent(), "8 games");
  await page.click("#sports-reset");
  assert.equal(await page.locator("#sports-team").inputValue(), "");
  assert.equal(await page.locator("#sports-team-summary").isHidden(), true);
  assert.equal(await page.locator("#sports-team:focus").count(), 1);
  assert.equal(new URL(page.url()).search, "?league=nhl");
  for (const [filter, count] of [["upcoming", 2], ["live", 1], ["other", 2]]) {
    await page.selectOption("#sports-range", filter);
    assert.equal(await page.locator("article").count(), count);
  }
  await page.locator("tbody a").first().click();
  await ready(page);
  assert.equal(await page.locator("#team-heading").textContent(), "Home Team");
});

test("a missing file can be retried safely, including a season with no published games", async t => {
  const data = fixture();
  data.games = [];
  data.source = {name:"Example source", url:"javascript:alert(1)"};
  const {page, state} = await open(t, data, "&team=missing&day=invalid", {loading:true, unavailable:true});
  assert.equal(await page.locator("#sports-workspace").getAttribute("aria-busy"), "true");
  assert.equal(await page.locator("#sports-team").isDisabled(), true);
  state.release();
  await ready(page);
  assert.match(await page.locator("#league-status").textContent(), /temporarily unavailable/);
  state.unavailable = false;
  await page.click("#league-retry");
  await ready(page);
  assert.equal(await page.locator("#sports-source a").count(), 0);
  assert.equal(await page.locator("#sports-range").isDisabled(), true);
  assert.equal(await page.locator("#sports-team").inputValue(), "");
  assert.match(await page.locator("#sports-games").textContent(), /No games have been published/);
  assert.match(await page.locator("#sports-table").textContent(), /after the first recorded/);
  assert.equal(await page.locator("#league-retry").isHidden(), true);
});

test("bad updates leave saved games intact and fresh data restores standings without losing focus or filters", async t => {
  const data = fixture(), {page, state} = await open(t, data, "&range=results&team=b");
  const active = page.locator('[data-focus-key="g7-away"]');
  await active.focus();
  const stale = page.locator("#league-status");
  async function poll(elapsed = 301000) {
    const response = page.waitForResponse("**/data/sports/nhl.json");
    await page.clock.fastForward(elapsed);
    await (await response).finished();
  }
  await poll(7 * 60 * 60 * 1000 + 1000);
  await page.getByText(/Update delayed/).waitFor();
  assert.equal(await page.locator("#league-retry").isHidden(), true);
  for (const bad of [{...data, league:"NBA"}, {...data, games:[{...data.games[0], homeScore:null}]},
    {...data, games:[{...data.games[0], away:"missing"}]}, {...data, updatedAt:"2030-01-01T00:00:00Z"}, {...data, updatedAt:"2026-12-14T00:00:00Z"}]) {
    state.data = bad;
    await poll();
    await page.locator("#league-retry").waitFor();
    await page.waitForFunction(() => document.querySelector("#league-status").textContent.includes("Refresh failed"));
    assert.match(await stale.textContent(), /Showing saved scores/);
    assert.deepEqual(await page.locator('[data-game="g7"] .sports-result').allTextContents(), ["0", "2"]);
  }
  data.updatedAt = await page.evaluate(() => new Date().toISOString());
  data.games[7].awayScore = 3;
  state.data = data;
  await poll();
  await page.locator("#league-retry").waitFor({state:"hidden"});
  assert.doesNotMatch(await stale.textContent(), /delayed|failed/);
  assert.equal(await page.locator("#sports-team-summary dd").first().textContent(), "1–6–0");
  assert.equal(await page.locator("#sports-range").inputValue(), "results");
  assert.equal(await page.locator("a:focus").getAttribute("data-focus-key"), "g7-away");
  assert.ok(state.requests >= 8);
});

test("published sports data renders on narrow and wide screens", async t => {
  for (const key of ["nhl", "nba", "mlb", "cfl"]) {
    const data = JSON.parse(await readFile(new URL("../docs/data/sports/" + key + ".json", import.meta.url), "utf8"));
    const {page} = await open(t, data);
    assert.equal(await page.locator("#sports-game-count").textContent(), data.games.length + " games", key);
    assert.equal(await page.locator("#sports-team option").count(), data.teams.length + 1, key);
    if (data.games.some(g => g.phase === "regular" && g.status === "final"))
      assert.equal(await page.locator("tbody tr").count(), data.teams.length, key);
    for (const width of [320, 390, 768, 1024, 1440]) {
      await page.setViewportSize({width, height:940});
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, key + " " + width);
      assert.deepEqual(await page.locator(".sports-nav a, #sports-team, .sports-game-team a, .sports-scroll a").evaluateAll(nodes =>
        nodes.filter(node => node.getBoundingClientRect().height < 44).map(node => node.textContent)), [], key + " " + width);
      if (process.env.LAYOUT_SCREENSHOTS && key === "nhl") {
        await page.screenshot({path:resolve(process.env.LAYOUT_SCREENSHOTS, "sports-" + width + ".png")});
      }
    }
  }
});

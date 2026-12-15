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
  if (league === "CFB") {
    for (const team of teams) {
      team.fbs = true; team.fcs = false;
      team.group = team.id === "c" ? "FBS Independents" : "Mountain West Conference";
    }
    for (const game of games) game.conferenceGame = game.phase === "regular";
  }
  for (const status of ["scheduled", "live", "postponed", "canceled"]) games.push({
    ...games[0], status, id:status, date:"2026-12-15", start:"2026-12-16T02:00:00Z",
    home:"c", homeScore:null, awayScore:null,
  });
  games.push({...games[8], id:"tbd", date:"2026-12-16", start:null});
  return {schemaVersion:1, source:{name:"Example sports", url:"https://example.org/schedule"},
    league, season:"2026", updatedAt:"2026-12-15T16:00:00Z", teams, games};
}

function playerFixture() {
  const data = fixture("NBA");
  const rows = [32.4, 31, 31, 30.2, 29, 28.9, 28.5, 27.8, 27.4, 26.7, 26].map((value, i) => ({
    id:"player" + i, name: i ? "Player " + (i + 1) : "Alex Example-Surname", team:i % 2 ? "HOM" : "AWY", value,
  }));
  data.leaders = {season:data.season, updatedAt:data.updatedAt, source:{name:"Player stats", url:"https://example.org/players"},
    categories:[
      {id:"points", label:"Points per game", unit:"PPG", rows},
      {id:"minutes", label:"Minutes played", unit:"MIN", rows:[{...rows[3], value:1473}, {...rows[0], value:1268}]},
      {id:"assists", label:"Assists per game", unit:"APG", rows:[{...rows[2], value:8.7}]},
    ]};
  return data;
}

// Serve only the application assets and local league snapshots. No provider traffic.
async function open(t, data, query = "", {unavailable = false, loading = false, queryLeague = data.league.toLowerCase()} = {}) {
  const context = await browser.newContext({viewport:{width:1440, height:940}, locale:"en-US", timezoneId:"America/Los_Angeles"});
  const page = await context.newPage(), errors = [];
  t.after(async () => { await context.close(); assert.deepEqual(errors, []); });
  page.setDefaultTimeout(7000);
  page.on("pageerror", error => errors.push(error.message));
  const state = {data, requests:0, unavailable};
  const gate = new Promise(resolve => { state.release = resolve; });
  await context.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.origin === base && url.pathname === "/data/players/spreads.json")
      return route.fulfill({json:{schemaVersion:1, leagues:{}, sources:[], updatedAt:state.data.updatedAt}});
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
  await page.goto(base + "/sports.html?league=" + queryLeague + query);
  if (!loading) await ready(page);
  return {page, state};
}

for (const league of ["NBA", "MLB", "NHL", "CFB"]) {
  test(league + " shows league-specific standings, official links and only saved games", async t => {
    const data = fixture(league), {page} = await open(t, data);
    assert.equal(await page.locator(".league-switcher a[aria-current]").textContent(), league === "CFB" ? "College Football" : league);
    assert.equal(await page.locator("#college-division").isVisible(), league === "CFB");
    assert.equal(await page.locator(".lab-navigation,.lab-nav-menu").count(), 0);
    assert.equal(await page.locator("#leaders").isHidden(), true);
    assert.equal(await page.locator("#leaders-link").isHidden(), true);
    assert.equal(await page.locator("#sports-source a").getAttribute("href"), data.source.url);
    assert.equal(await page.locator("#sports-official a").count(), 2);
    const columns = league === "NHL" ? ["W", "L", "OTL", "PTS"] : league === "CFB" ? ["Conf", "Overall"] : ["W", "L", "PCT"];
    assert.deepEqual(await page.locator("#sports-table thead th").allTextContents(), ["Team", ...columns]);
    const first = league === "NHL" ? ["7","0","0","14"] : league === "CFB" ? ["7–0","8–0"] : ["7","0","1.000"];
    assert.deepEqual(await page.locator("#sports-table tbody tr:first-child td").allTextContents(), first);
    assert.deepEqual(await page.locator('[data-game="g7"] .sports-result').allTextContents(), ["0", "2"]);
    assert.equal(await page.locator('[data-game="scheduled"] .sports-game-state').textContent(), "9:00 PM ET");
    assert.equal(await page.locator('[data-game="tbd"] .sports-game-state').textContent(), "Time TBD");
    assert.deepEqual(await page.locator('[data-game="live"] .sports-result').allTextContents(), ["—", "—"]);
    assert.equal(await page.locator('[data-range="results"] article').count(), 6);
    await page.locator('[data-range="results"] button').click();
    assert.equal(await page.locator('[data-range="results"] article').count(), 8);
    assert.equal(await page.locator("a:focus").getAttribute("data-focus-key"), "g1-away");
  });
}

test("old CFL bookmarks open college football with FBS-only standings and complete game cards", async t => {
  const data = fixture("CFB");
  data.teams.push({id:"d", name:"Visiting College", abbr:"VIS", group:"Other opponents", fbs:false, fcs:false});
  data.games[0].awayScore = 3;
  for (const game of data.games.slice(1, 6)) Object.assign(game, {away:"c", conferenceGame:false});
  Object.assign(data.games[5], {phase:"other", away:"b"});
  Object.assign(data.games[7], {away:"d", conferenceGame:false});
  data.leaders = {season:data.season, source:data.source, updatedAt:data.updatedAt, categories:[
    {id:"yards", label:"Total passing yards", unit:"YDS", rows:[{id:"1", name:"Sample Player", team:"HOM", value:3904}]},
  ]};
  const {page} = await open(t, data, "&team=a&group=East#standings", {queryLeague:"cfl"});
  await page.emulateMedia({reducedMotion:"reduce"});
  assert.equal(new URL(page.url()).search, "?league=cfb");
  assert.equal(new URL(page.url()).hash, "#standings");
  assert.equal(await page.locator("#league-heading").textContent(), "College football scores & standings");
  assert.match(await page.locator("#league-context").textContent(), /FBS/);
  assert.equal(await page.locator("#standings-heading").textContent(), "FBS conference standings");
  assert.match(await page.locator("#leaders-scope").textContent(), /FBS · 2026 ESPN season totals/);
  assert.equal(await page.locator("#group-name").textContent(), "Conference");
  assert.deepEqual(await page.locator("#sports-group option").allTextContents(), ["All FBS teams", "FBS Independents", "Mountain West Conference"]);
  assert.equal(await page.locator("#sports-team option").count(), 4);
  assert.equal(await page.locator("#sports-table tbody tr").count(), 3);
  assert.match(await page.locator('[data-game="g7"] .sports-opponent').innerText(), /Visiting College/);
  assert.equal(await page.locator('[data-game="g7"] a').count(), 1);
  assert.match(await page.locator('[data-game="g5"] .sports-venue').textContent(), /Conference championships/);
  assert.match(await page.locator('[data-game="g6"] .sports-venue').textContent(), /Bowls & playoffs/);
  const first = page.locator("#sports-table tbody tr").first();
  assert.match(await first.innerText(), /Home Team/);
  assert.deepEqual(await first.locator("td").allTextContents(), ["0–1", "7–1"]);
  await page.selectOption("#sports-group", "FBS Independents");
  assert.deepEqual(await first.locator("td").allTextContents(), ["—", "0–4"]);
  await page.selectOption("#sports-group", "Mountain West Conference");
  assert.match(await first.innerText(), /Away Team/);
  assert.deepEqual(await first.locator("td").allTextContents(), ["1–0", "1–2"]);
  await page.reload();
  await ready(page);
  assert.equal(await page.locator("#sports-group").inputValue(), "Mountain West Conference");
  for (const width of [320, 390, 768, 1024, 1440]) {
    await page.setViewportSize({width, height:900});
    const issues = await page.locator(".league-switcher a").evaluateAll(links => links.flatMap(link => {
      const label = document.createRange(), box = link.getBoundingClientRect();
      label.selectNodeContents(link);
      const lines = label.getClientRects().length, textWidth = label.getBoundingClientRect().width;
      return box.width >= 43.5 && box.height >= 44 && box.right <= innerWidth && lines === 1 && textWidth <= box.width
        ? [] : [{text:link.textContent, lines, textWidth, width:box.width, right:box.right, height:box.height}];
    }));
    assert.deepEqual(issues, [], "All league links fit on one line at " + width);
    assert.equal(await page.locator("#sports-group").evaluate(node => node.getBoundingClientRect().right <= innerWidth), true);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    if (process.env.LAYOUT_SCREENSHOTS) {
      await page.evaluate(() => scrollTo(0, 0));
      await page.screenshot({path:resolve(process.env.LAYOUT_SCREENSHOTS, "cfb-" + width + ".png")});
      await page.click('.sports-nav a[href="#standings"]');
      await page.screenshot({path:resolve(process.env.LAYOUT_SCREENSHOTS, "cfb-standings-" + width + ".png")});
    }
  }
  await page.locator('[data-game="g7"] a').click();
  await ready(page);
  assert.deepEqual((await page.locator("#sports-team-summary dd").allTextContents()).slice(0, 2), ["7–1", "0–1"]);
});

function combinedCollegeFixture() {
  const data = fixture("CFB");
  data.teams.push(
    {id:"d", name:"River College", abbr:"RIV", group:"Valley Conference", fbs:false, fcs:true},
    {id:"e", name:"River State", abbr:"RIV", group:"Valley Conference", fbs:false, fcs:true},
    {id:"f", name:"North State", abbr:"NOR", group:"FCS Independents", fbs:false, fcs:true},
    {id:"g", name:"Other College", abbr:"OTH", group:"Other opponents", fbs:false, fcs:false},
  );
  const game = {...data.games[7], date:"2026-12-09", start:"2026-12-09T22:00:00Z", overtime:false, conferenceGame:false};
  data.games.push(
    {...game, id:"cross", home:"a", away:"d"},
    {...game, id:"conference", home:"d", away:"e", conferenceGame:true},
    {...game, id:"other", home:"e", away:"g"},
    {...game, id:"playoffs", home:"d", away:"f", phase:"playoffs", eventName:"FCS Quarterfinal"},
  );
  const leaders = {season:data.season, source:data.source, updatedAt:data.updatedAt};
  const category = {id:"yards", label:"Total passing yards", unit:"YDS"};
  data.leaders = {...leaders, categories:[{...category, rows:[{id:"1", name:"FBS Player", teamId:"a", team:"HOM", value:3904}]}]};
  data.fcsLeaders = {...leaders, categories:[{...category, rows:[
    {id:"2", name:"First FCS Player", teamId:"e", team:"RIV", value:3402},
    {id:"3", name:"Second FCS Player", teamId:"d", team:"RIV", value:2911},
  ]}]};
  return data;
}

test("FBS and FCS games, school links, records and leaders follow the selected subdivision", async t => {
  const data = combinedCollegeFixture(), {page} = await open(t, data);
  await page.emulateMedia({reducedMotion:"reduce"});
  await page.setViewportSize({width:320, height:900});
  const division = page.locator("#college-division a[aria-current]");
  const count = page.locator("#sports-game-count");
  const cross = page.locator('[data-game="cross"]');
  assert.equal(await division.textContent(), "FBS");
  assert.equal(await count.textContent(), "14 games");
  assert.equal(await cross.count(), 1);
  assert.equal(await page.locator("#leaders-rows th").textContent(), "FBS Player");
  assert.equal(await page.locator("#leaders-rows th a").getAttribute("href"), "players.html?league=cfb&player=1");
  assert.equal(await page.locator("#leaders-rows td a").getAttribute("href"), "sports.html?league=cfb&team=a");
  await cross.getByRole("link", {name:"River College (FCS)"}).click();
  await ready(page);
  assert.equal(new URL(page.url()).search, "?league=cfb&division=fcs&team=d");
  assert.equal(await division.textContent(), "FCS");
  assert.equal(await page.locator("#team-heading").textContent(), "River College");
  assert.deepEqual((await page.locator("#sports-team-summary dd").allTextContents()).slice(0, 2), ["2–1", "1–0"]);
  assert.equal(await count.textContent(), "3 games");
  assert.match(await page.locator('[data-game="playoffs"]').textContent(), /FCS Quarterfinal/);
  await page.click("#sports-team-summary a");
  await ready(page);
  assert.equal(new URL(page.url()).search, "?league=cfb&division=fcs");
  assert.equal(await count.textContent(), "4 games");
  assert.equal(await cross.count(), 1);
  assert.equal(await page.locator('[data-game="other"] a').count(), 1);
  assert.deepEqual(await page.locator("#sports-team option").allTextContents(), ["All FCS teams", "North State", "River College", "River State"]);
  assert.deepEqual(await page.locator("#sports-group option").allTextContents(), ["All FCS teams", "FCS Independents", "Valley Conference"]);
  assert.match(await page.locator("#standings-heading").textContent(), /FCS conference/);
  assert.equal(await page.locator("#sports-table tbody tr").count(), 3);
  assert.equal(await page.locator("#sports-official a").first().getAttribute("href"), "https://www.ncaa.com/scoreboard/football/fcs");
  assert.match(await page.locator("#leaders-scope").textContent(), /FCS · 2026 ESPN season totals/);
  assert.equal(await page.locator("#leaders-rows th a").first().getAttribute("href"), "players.html?league=cfb&division=fcs&player=2");
  assert.deepEqual(await page.locator("#leaders-rows td a").evaluateAll(links => links.map(a => a.getAttribute("href"))),
    ["sports.html?league=cfb&division=fcs&team=e", "sports.html?league=cfb&division=fcs&team=d"]);
  await page.selectOption("#sports-group", "Valley Conference");
  assert.equal(await page.locator("#sports-table tbody tr").count(), 2);
  await page.selectOption("#sports-phase", "playoffs");
  await page.reload();
  await ready(page);
  assert.equal(await count.textContent(), "1 game");
  assert.equal(await page.locator("#sports-group").inputValue(), "Valley Conference");
  await page.click("#sports-reset");
  assert.equal(new URL(page.url()).search, "?league=cfb&division=fcs");
  await page.locator("#leaders-rows td a").first().click();
  await ready(page);
  assert.equal(await page.locator("#team-heading").textContent(), "River State");
  await page.locator("#college-division [data-division=fbs]").click();
  await ready(page);
  assert.equal(new URL(page.url()).search, "?league=cfb");
  assert.equal(await count.textContent(), "14 games");
  await page.locator("#college-division [data-division=fcs]").click();
  await ready(page);
  await cross.getByRole("link", {name:"Home Team (FBS)"}).click();
  await ready(page);
  assert.equal(await division.textContent(), "FBS");
  assert.equal(await page.locator("#team-heading").textContent(), "Home Team");
});

test("an unavailable FCS player feed never falls back to FBS players", async t => {
  const data = combinedCollegeFixture();
  delete data.fcsLeaders;
  const {page} = await open(t, data, "&division=fcs&team=a&group=FBS+Independents");
  assert.equal(await page.locator("#leaders-link").isHidden(), true);
  assert.equal(await page.locator("#sports-team").inputValue(), "");
  assert.equal(await page.locator("#sports-group").inputValue(), "");
  assert.equal(await page.locator("#sports-game-count").textContent(), "4 games");
});

test("regular-season player leaders show tied ranks, teams and units independently of game filters", async t => {
  const data = playerFixture(), {page} = await open(t, data, "&team=a&phase=playoffs&group=West");
  await page.emulateMedia({reducedMotion:"reduce"});
  assert.deepEqual(await page.locator(".sports-nav a").allTextContents(), ["Scores & schedule", "Leaders", "Standings", "Teams"]);
  assert.equal(await page.locator("#leaders-link").isVisible(), true);
  assert.match(await page.locator("#leaders-scope").textContent(), /NBA · 2026 regular season · All teams · Top 10/);
  assert.deepEqual(await page.locator("#leaders-rows tr td:first-child").allTextContents(), ["1", "T2", "T2", "4", "5", "6", "7", "8", "9", "10"]);
  assert.deepEqual(await page.locator("#leaders-rows tr:first-child > *").allTextContents(), ["1", "Alex Example-Surname", "AWY", "32.4"]);
  assert.equal(await page.locator("#leaders-unit").textContent(), "PPG");
  assert.equal(await page.locator("#leaders-source a").getAttribute("href"), data.leaders.source.url);
  assert.equal(await page.locator("#leaders-updated").getAttribute("datetime"), data.leaders.updatedAt);
  assert.equal(await page.locator("#leaders-status").textContent(), "");
  await page.selectOption("#leaders-category", "minutes");
  await page.click("#sports-reset");
  await page.selectOption("#sports-day", "2026-12-01");
  assert.equal(await page.locator("#leaders-unit").textContent(), "MIN");
  assert.equal(await page.locator("#leaders-rows tr").count(), 2);
  assert.equal(await page.locator("#leaders-rows tr:first-child td:last-child").textContent(), "1,473");
  for (const width of [320, 390, 768, 781, 1024, 1440]) {
    await page.setViewportSize({width, height:900});
    await page.selectOption("#leaders-category", "points");
    await page.click("#leaders-link");
    await page.waitForFunction(() => document.querySelector("#leaders-rows tr:last-child").getBoundingClientRect().bottom <= innerHeight);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, "Leaders fit " + width);
    assert.equal(await page.locator("#leaders-table tr > :nth-child(3)").evaluateAll(cells => cells.every(cell => {
      const label = document.createRange();
      label.selectNodeContents(cell);
      return label.getClientRects().length === 1;
    })), true, "Team abbreviations fit on a single line at " + width);
    assert.equal(await page.locator("#leaders-category").evaluate(node => node.getBoundingClientRect().height >= 44), true);
    assert.equal(await page.locator(".sports-nav a").evaluateAll(links =>
      new Set(links.map(link => link.getBoundingClientRect().top)).size), 1, "One navigation row at " + width);
    if (process.env.LAYOUT_SCREENSHOTS) await page.screenshot({path:resolve(process.env.LAYOUT_SCREENSHOTS, "leaders-" + width + ".png")});
  }
});

test("bad optional leader data cannot hide the scores or display a different season", async t => {
  for (const invalid of [{season:"2025"}, {updatedAt:"invalid"}, {updatedAt:"2030-01-01T00:00:00Z"},
    {source:{name:"Invalid", url:"javascript:alert(1)"}}, {categories:[null, {}, {id:"p", label:"Points", unit:"PTS", rows:[null]}]}]) {
    const data = playerFixture();
    Object.assign(data.leaders, invalid);
    const {page} = await open(t, data);
    assert.equal(await page.locator("#leaders-link").isHidden(), true);
    assert.equal(await page.locator("#leaders").isHidden(), true);
    assert.equal(await page.locator("#sports-table tbody tr").count(), 3);
    assert.equal(await page.locator("#sports-game-count").textContent(), "13 games");
  }
});

test("late, missing and recovered player stats preserve the selected category and update their own timestamp", async t => {
  const data = playerFixture();
  data.leaders.updatedAt = "2026-12-15T08:00:00Z";
  data.leaders.categories.push({id:"bad", label:"Incomplete", unit:"BAD", rows:[{name:"No id"}]});
  const {page, state} = await open(t, data, "#leaders");
  assert.equal(await page.locator("#leaders-category option").count(), 3);
  assert.match(await page.locator("#leaders-status").textContent(), /Update delayed/);
  assert.doesNotMatch(await page.locator("#league-status").textContent(), /delayed/);
  await page.selectOption("#leaders-category", "minutes");
  await page.locator("#leaders-category").focus();
  state.data = {...data, leaders:null, games:data.games.slice(1)};
  await page.clock.fastForward(301000);
  await page.getByText("12 games", {exact:true}).waitFor();
  assert.equal(await page.locator("#leaders-rows tr").count(), 2);
  assert.match(await page.locator("#leaders-status").textContent(), /saved player stats/);
  data.leaders.updatedAt = "2026-12-15T17:00:00Z";
  data.leaders.categories[1].rows[0].value = 1504;
  state.data = data;
  await page.clock.fastForward(301000);
  await page.getByText("1,504", {exact:true}).waitFor();
  assert.equal(await page.locator("#leaders-category").inputValue(), "minutes");
  assert.equal(await page.locator("#leaders-category:focus").count(), 1);
  assert.equal(await page.locator("#leaders-updated").getAttribute("datetime"), data.leaders.updatedAt);
  assert.equal(await page.locator("#leaders-status").textContent(), "");
});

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
  assert.equal(await page.locator("#sports-table tbody [aria-current]").count(), 1);
  await page.selectOption("#sports-group", "West");
  assert.equal(await page.locator("#sports-table tbody tr").count(), 1);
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
  await page.locator("#sports-table tbody a").first().click();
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
  for (const [key, division] of [["nhl"], ["nba"], ["mlb"], ["cfb","fbs"], ["cfb","fcs"]]) {
    const data = JSON.parse(await readFile(new URL("../docs/data/sports/" + key + ".json", import.meta.url), "utf8"));
    const {page} = await open(t, data, division === "fcs" ? "&division=fcs" : "");
    const teams = data.teams.filter(team => !division || team[division] === true);
    const ids = new Set(teams.map(team => team.id));
    const games = data.games.filter(game => ids.has(game.home) || ids.has(game.away));
    const leaders = division === "fcs" ? data.fcsLeaders : data.leaders;
    assert.equal(await page.locator("#sports-game-count").textContent(), games.length + " games", division || key);
    assert.equal(await page.locator("#sports-team option").count(), teams.length + 1, key);
    if (games.some(g => g.phase === "regular" && g.status === "final"))
      assert.equal(await page.locator("#sports-table tbody tr").count(), teams.length, key);
    if (leaders?.categories.length) {
      assert.equal(await page.locator("#leaders-link").isVisible(), true, key);
      await page.setViewportSize({width:320, height:940});
      for (const category of leaders.categories) {
        await page.selectOption("#leaders-category", category.id);
        const rendered = await page.locator("#leaders-rows tr").evaluateAll(rows => rows.map(row =>
          [row.cells[1].textContent, row.cells[2].textContent, Number(row.cells[3].textContent.replaceAll(",", ""))]));
        assert.deepEqual(rendered, category.rows.map(p => [p.name, p.team, p.value]), key + " " + category.label);
        if (division) {
          const links = await page.locator("#leaders-rows td a").evaluateAll(nodes => nodes.map(link => new URL(link.href).search));
          const base = division === "fcs" ? "?league=cfb&division=fcs&team=" : "?league=cfb&team=";
          assert.deepEqual(links, category.rows.map(row => base + row.teamId), division + " " + category.label);
        }
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), category.label);
      }
    }
    if (key === "cfb") {
      if (leaders?.categories.length) assert.equal(await page.locator("#leaders-scope").textContent(),
        division.toUpperCase() + " · " + leaders.season + " ESPN season totals · All teams · Top " + leaders.categories.at(-1).rows.length);
      await page.emulateMedia({reducedMotion:"reduce"});
      await page.setViewportSize({width:320, height:900});
      for (const phase of ["other", "playoffs"]) {
        const game = games.find(g => g.phase === phase && g.eventName);
        if (!game) continue;
        await page.selectOption("#sports-phase", phase);
        await page.selectOption("#sports-day", game.date);
        const card = page.locator('[data-game="' + game.id + '"]');
        while (!await card.count()) {
          const group = {scheduled:"upcoming", live:"live", final:"results"}[game.status] || "other";
          await page.locator('[data-range="' + group + '"] .sports-more').click();
        }
        assert.ok((await card.locator(".sports-venue").textContent()).includes(game.eventName), game.eventName);
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, game.eventName);
      }
      await page.click("#sports-reset");
      if (process.env.LAYOUT_SCREENSHOTS) {
        for (const anchor of ["scores", "standings", "leaders"]) {
          if (anchor === "leaders" && !leaders?.categories.length) continue;
          await page.click('.sports-nav a[href="#' + anchor + '"]');
          await page.screenshot({path:resolve(process.env.LAYOUT_SCREENSHOTS, division + "-live-" + anchor + ".png")});
        }
      }
    }
    for (const width of [320, 390, 768, 1024, 1440]) {
      await page.setViewportSize({width, height:940});
      if (division) {
        assert.ok(await page.locator("#college-division a").evaluateAll(nodes => nodes.length === 2 && nodes.every(node => {
          const box = node.getBoundingClientRect();
          return box.width >= 44 && box.height >= 44 && box.left >= 0 && box.right <= innerWidth;
        })), "Subdivision tabs fit at " + width);
        if (process.env.LAYOUT_SCREENSHOTS) {
          await page.evaluate(() => scrollTo(0, 0));
          await page.screenshot({path:resolve(process.env.LAYOUT_SCREENSHOTS, division + "-" + width + ".png")});
        }
      }
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, key + " " + width);
      assert.deepEqual(await page.locator("#sports-table tbody th a span").evaluateAll(ranks => ranks.filter(rank => {
        const range = document.createRange();
        range.selectNodeContents(rank);
        return range.getClientRects().length > 1;
      }).map(rank => rank.textContent)), [], "Standings ranks fit on one line at " + width);
      assert.deepEqual(await page.locator(".sports-nav a:visible, #sports-team, .sports-game-team a, .sports-scroll a").evaluateAll(nodes =>
        nodes.filter(node => node.getBoundingClientRect().height < 44).map(node => node.textContent)), [], key + " " + width);
      if (process.env.LAYOUT_SCREENSHOTS && key === "nhl") {
        await page.screenshot({path:resolve(process.env.LAYOUT_SCREENSHOTS, "sports-" + width + ".png")});
      }
    }
  }
});

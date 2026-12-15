import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {createServer} from "node:http";
import {createRequire} from "node:module";
import {resolve} from "node:path";
import {after, before, test} from "node:test";
import {fold, statText} from "../docs/player-directory.mjs";

const engines = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || "playwright");
const snapshots = new Map();
const type = {html:"text/html", js:"text/javascript", mjs:"text/javascript", css:"text/css", json:"application/json"};
let server, base, browser;

before(async () => {
  // Restrict the test server to local website assets and the actual public directories.
  server = createServer(async (req, res) => {
    const path = new URL(req.url, "http://localhost").pathname;
    try {
      if (!/^\/(?:[a-z-]+\.(?:html|css|m?js)|data\/players\/(?:nfl|nba|mlb|nhl|cfb)\.json)$/.test(path)) {
        res.writeHead(404).end();
        return;
      }
      const content = await readFile(new URL("../docs" + path, import.meta.url));
      res.setHeader("Content-Type", type[path.split(".").at(-1)] + "; charset=utf-8");
      res.end(content);
    } catch {
      res.writeHead(404).end();
    }
  });
  await new Promise(done => server.listen(0, "127.0.0.1", done));
  base = "http://127.0.0.1:" + server.address().port;
  const engine = process.env.BROWSER_ENGINE || "chromium";
  const channel = process.env.BROWSER_CHANNEL || "msedge";
  browser = await engines[engine].launch({headless:true, ...(engine === "chromium" && channel !== "chromium" ? {channel} : {})});
});

after(async () => {
  await browser?.close();
  if (server) await new Promise(done => server.close(done));
});

async function directory(league) {
  if (!snapshots.has(league)) {
    const file = new URL("../docs/data/players/" + league + ".json", import.meta.url);
    snapshots.set(league, JSON.parse(await readFile(file, "utf8")));
  }
  return snapshots.get(league);
}

async function open(t) {
  const context = await browser.newContext({viewport:{width:1440,height:960}, locale:"en-US", reducedMotion:"reduce"});
  const errors = [];
  t.after(async () => {
    await context.close();
    assert.deepEqual(errors, []);
  });
  await context.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin === base) return route.continue();
    errors.push("Unexpected network request " + url.origin);
    return route.abort();
  });
  const page = await context.newPage();
  page.setDefaultTimeout(16000);
  page.on("pageerror", error => errors.push(error.message));
  return page;
}

const ready = page => page.locator("#content:not([hidden])").waitFor();
const screenshots = process.env.LAYOUT_SCREENSHOTS;
const params = page => new URL(page.url()).searchParams;

for (const view of ["nba", "mlb", "nhl", "nfl", "fbs", "fcs"]) {
  test(view.toUpperCase() + " published directory supports filtering, shareable profiles and historical charts", async t => {
    const college = ["fbs","fcs"].includes(view), league = college ? "cfb" : view;
    const data = await directory(league);
    const available = data.players.filter(p => !college || p.division === view);
    const player = available.find(p => p.seasons.length >= 2 && p.seasons[0].season === data.season &&
      p.position && data.teams?.[p.teamId] && p.name.length > 4);
    assert.ok(player, "Need a current player with at least one previous season");
    const page = await open(t);
    const query = "?league=" + league + (view === "fcs" ? "&division=fcs" : "");
    await page.goto(base + "/players.html" + query);
    await ready(page);
    assert.equal(await page.locator("#count").textContent(), available.length.toLocaleString("en-US") + " players");
    assert.equal(await page.locator(".league-switcher a[aria-current]").getAttribute("href"), "players.html?league=" + league);
    if (college) {
      assert.equal(await page.locator("#college-division a[aria-current]").textContent(), view.toUpperCase());
      assert.equal(await page.locator("#leaders-link").getAttribute("href"), "sports.html" + query + "#leaders");
    }
    const featured = available.find(p => p.id === data.featured?.[view]);
    if (featured) assert.equal(await page.locator("#player-name").textContent(), featured.name);
    assert.equal(await page.locator("#people a").count(), 40);
    await page.click("#more");
    assert.equal(await page.locator("#people a").count(), 80);
    await page.fill("#find", fold(data.teams[player.teamId]));
    assert.ok(await page.locator("#people a").count() > 0);
    await page.selectOption("#team", player.teamId);
    await page.selectOption("#position", player.position);
    await page.fill("#find", fold(player.name));
    const link = page.locator('#people a[data-id="' + player.id + '"]');
    assert.equal(await link.locator("strong").textContent(), player.name);
    await link.click();
    assert.equal(params(page).get("player"), player.id);
    assert.equal(params(page).get("position"), player.position);
    assert.equal(params(page).get("team"), player.teamId);
    assert.equal(params(page).get("find"), fold(player.name));
    assert.equal(await page.evaluate(() => document.activeElement.id), "profile");
    await page.reload();
    await ready(page);
    assert.equal(await page.inputValue("#find"), fold(player.name));
    assert.equal(await page.locator("#player-name").textContent(), player.name);
    if (league !== "nfl") {
      const url = new URL(await page.locator("#schedule").getAttribute("href"), base);
      assert.equal(url.searchParams.get("team"), player.teamId);
      assert.equal(url.searchParams.get("league"), league);
      if (view === "fcs") assert.equal(url.searchParams.get("division"), "fcs");
    }
    const groups = data.groups.filter(group => player.seasons.some(s => s.stats[group.id]));
    assert.deepEqual(await page.locator("#tables h3").allTextContents(), groups.map(g => g.label));
    const metrics = [];
    for (const [i, group] of groups.entries()) {
      const seasons = player.seasons.filter(s => s.stats[group.id]);
      const rows = await page.locator("#tables table").nth(i).locator("tbody tr").evaluateAll(nodes =>
        nodes.map(row => [...row.cells].map(cell => cell.textContent)));
      assert.deepEqual(rows, seasons.map(s => [s.season, s.team,
        ...s.stats[group.id].map((v, j) => statText(group.columns[j].key, v))]));
      group.columns.forEach((column, j) => {
        const values = player.seasons.map(s => s.stats[group.id]?.[j] ?? null);
        if (values.some(v => v !== null)) metrics.push({column, values});
      });
    }
    assert.deepEqual(await page.locator("#metric option").allTextContents(), metrics.map(m => m.column.title));
    for (const width of [1440, 320, 390, 768]) {
      await page.setViewportSize({width,height:920});
      const idx = width < 500 ? metrics.length-1 : 0;
      await page.selectOption("#metric", {index:idx});
      const {column, values} = metrics[idx];
      assert.deepEqual(await page.locator("#chart .bar b").allTextContents(), values.map(v => statText(column.key, v)));
      assert.deepEqual(await page.locator("#chart .bar small").allTextContents(), player.seasons.map(s => s.team));
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true,
        "Page should fit at " + width);
      if (screenshots && [1440,320].includes(width)) {
        await page.locator("#profile").evaluate(el => el.scrollIntoView({behavior:"instant",block:"start"}));
        await page.screenshot({path:resolve(screenshots,"players-" + view + "-" + width + ".png")});
      }
    }
    await page.fill("#find", "no-match-0123456789");
    assert.equal(await page.locator("#people a").count(), 0);
    assert.equal(await page.locator("#history").isVisible(), false);
    assert.equal(params(page).get("player"), null);
    await page.click("#clear");
    assert.equal(await page.inputValue("#find"), "");
    assert.equal(await page.inputValue("#team"), "");
    assert.equal(await page.inputValue("#position"), "");
    assert.equal(await page.locator("#people a").count(), 40);
  });
}

test("a direct link to a player from another subdivision stays unavailable until the right subdivision is chosen", async t => {
  const data = await directory("cfb"), fcs = data.players.find(p => p.division === "fcs");
  const page = await open(t);
  await page.goto(base + "/players.html?league=cfb&player=" + encodeURIComponent(fcs.id));
  await ready(page);
  assert.equal(await page.locator("#history").isVisible(), false);
  assert.match(await page.locator("#player-name").textContent(), /unavailable/i);
  await page.click('[data-division="fcs"]');
  await page.waitForURL("**/players.html?league=cfb&division=fcs");
  await ready(page);
  assert.equal(await page.locator("#history").isVisible(), true);
  assert.equal(await page.locator("#college-division a[aria-current]").textContent(), "FCS");
});

test("an unavailable directory can be retried without losing the requested player", async t => {
  const page = await open(t), data = await directory("mlb");
  const batter = data.players.find(p => p.seasons.some(s => s.stats.pitching && s.stats.batting));
  await page.route("**/data/players/mlb.json", route => route.fulfill({status:503, body:"Unavailable"}), {times:1});
  await page.goto(base + "/players.html?league=mlb&player=" + encodeURIComponent(batter.id));
  await page.locator("#retry").waitFor();
  assert.equal(await page.locator("#content").isVisible(), false);
  await page.click("#retry");
  await ready(page);
  assert.equal(await page.locator("#player-name").textContent(), batter.name);
  assert.deepEqual(await page.locator("#tables h3").allTextContents(), ["Batting", "Pitching"]);
});

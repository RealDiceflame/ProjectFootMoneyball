import {fetchSnapshot, startAutoRefresh} from "./auto-refresh.mjs?v=20261215-navy1";
import {standings} from "./sport-standings.mjs?v=20261215-navy1";

const leagues = {
  nba: ["Basketball", "https://www.nba.com/games", "https://www.nba.com/standings"],
  mlb: ["Baseball", "https://www.mlb.com/schedule", "https://www.mlb.com/standings"],
  nhl: ["Hockey", "https://www.nhl.com/schedule", "https://www.nhl.com/standings/"],
  cfl: ["Canadian football", "https://www.cfl.ca/schedule/", "https://www.cfl.ca/standings/"],
};
const phases = {regular: "Regular season", playoffs: "Playoffs", preseason: "Preseason", other: "Other"};
const states = {final: "Final", scheduled: "Scheduled", live: "In progress", postponed: "Postponed", canceled: "Canceled"};
const params = new URLSearchParams(location.search);
const requested = params.get("league")?.toLowerCase();
const sport = Object.hasOwn(leagues, requested) ? requested : "nba";
const league = sport.toUpperCase(), [sportName, scheduleUrl, standingsUrl] = leagues[sport];
const $ = id => document.getElementById(id);
const el = (tag, text, className) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
};
const clock = new Intl.DateTimeFormat("en-US", {timeZone: "America/New_York", hour: "numeric", minute: "2-digit"});
const day = new Intl.DateTimeFormat("en-US", {timeZone: "UTC", weekday: "short", month: "short", day: "numeric", year: "numeric"});
const shortDay = new Intl.DateTimeFormat("en-US", {timeZone: "UTC", month: "short", day: "numeric", year: "numeric"});
const stamp = new Intl.DateTimeFormat("en-US", {timeZone: "America/New_York", month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit"});
const gameDate = (date, format = day) => format.format(new Date(date + "T12:00:00Z"));
const matchupKey = game => JSON.stringify([game.date, game.home, game.away]);
const pageSize = 6;
const filters = ["team", "range", "day", "phase", "group"];
const control = key => $("sports-" + key);
const selected = key => control(key).value;
let snapshot, teamMap, doubleheaders, records, lastSignature, watcher, failed = false;
let shown = {};

function external(label, url) {
  const node = el("a", label + " ↗");
  node.href = url; node.target = "_blank"; node.rel = "noopener noreferrer";
  return node;
}

function validSnapshot(data) {
  const validName = value => typeof value === "string" && value.trim().length > 0;
  const validId = value => validName(value) || Number.isSafeInteger(value);
  const validDate = value => validName(value) && /^\d{4}-\d{2}-\d{2}$/.test(value) && Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0, 10) === value;
  if (data?.schemaVersion !== 1 || data.league !== league || !validName(data.season) || !Array.isArray(data.teams) || !Array.isArray(data.games)
    || !validName(data.updatedAt) || !Number.isFinite(Date.parse(data.updatedAt)) || Date.parse(data.updatedAt) > Date.now() + 300000
    || snapshot && Date.parse(data.updatedAt) < Date.parse(snapshot.updatedAt)) return false;
  const teams = new Set(), games = new Set();
  for (const team of data.teams) {
    if (!team || !validId(team.id) || teams.has(team.id) || !validName(team.name) || !validName(team.abbr)
      || team.group != null && typeof team.group !== "string") return false;
    teams.add(team.id);
  }
  if (new Set([...teams].map(String)).size !== teams.size) return false;
  for (const game of data.games) {
    if (!game || !validId(game.id) || games.has(String(game.id)) || !validDate(game.date)
      || (game.start != null && (!validName(game.start) || !Number.isFinite(Date.parse(game.start))))
      || (game.gameNumber != null && (!Number.isInteger(game.gameNumber) || game.gameNumber < 1))
      || !teams.has(game.home) || !teams.has(game.away) || game.home === game.away
      || !Object.hasOwn(states, game.status) || !Object.hasOwn(phases, game.phase)) return false;
    for (const score of [game.homeScore, game.awayScore]) {
      if (score == null ? game.status === "final" : !Number.isInteger(score) || score < 0) return false;
    }
    games.add(String(game.id));
  }
  return true;
}

function teamLink(team, label = team.name) {
  const link = el("a", label);
  link.href = "sports.html?" + new URLSearchParams({league: sport, team: team.id});
  return link;
}

function options(key, first, entries, value) {
  const select = control(key);
  select.replaceChildren(new Option(first, ""), ...entries.map(([id, label]) => new Option(label, String(id))));
  if ([...select.options].some(option => option.value === value)) select.value = value;
  select.disabled = !entries.length;
}

function writeFilters() {
  const url = new URL(location.href);
  url.searchParams.set("league", sport);
  for (const key of filters) {
    if (selected(key)) url.searchParams.set(key, selected(key));
    else url.searchParams.delete(key);
  }
  history.replaceState(null, "", url);
  $("sports-reset").hidden = !filters.some(selected);
}

function configureFilters(initial) {
  const values = Object.fromEntries(filters.map(key => [key, initial ? params.get(key) : selected(key)]));
  const teams = [...teamMap.values()].sort((a, b) => a.name.localeCompare(b.name));
  options("team", "All teams", teams.map(team => [team.id, team.name]), values.team);
  const dates = [...new Set(snapshot.games.map(game => game.date))].sort();
  options("day", "All dates", dates.map(date => [date, gameDate(date, shortDay)]), values.day);
  const stages = new Set(snapshot.games.map(game => game.phase));
  options("phase", "All stages", Object.entries(phases).filter(([phase]) => stages.has(phase)), values.phase);
  const groups = [...new Set(teams.map(team => team.group).filter(Boolean))].sort();
  options("group", "All teams", groups.map(label => [label, label]), values.group);
  $("group-label").hidden = groups.length < 2;
  if (groups.length < 2) control("group").value = "";
  control("range").disabled = !snapshot.games.length;
  if (["results", "upcoming", "live", "other"].includes(values.range)) control("range").value = values.range;
  writeFilters();
}

function renderTeam() {
  const section = $("sports-team-summary"), row = records.find(team => String(team.id) === selected("team"));
  section.hidden = !row;
  section.replaceChildren();
  if (!row) return;
  const title = el("div"), heading = el("h2", row.name);
  heading.id = "team-heading";
  const clear = el("a", "View all " + league + " teams");
  clear.href = "sports.html?league=" + sport;
  clear.dataset.focusKey = "all-teams";
  title.append(el("p", [row.group, "Regular season"].filter(Boolean).join(" · "), "sports-kicker"), heading, clear);
  const facts = el("dl");
  const record = [row.wins, row.losses];
  if (sport === "nhl") record.push(row.overtimeLosses);
  if (sport === "cfl") record.push(row.ties);
  for (const [label, value] of [["Record", record.join("–")], ["Home", row.homeRecord], ["Away", row.awayRecord], ["Last 10", row.lastTen], ["Streak", row.streak]]) {
    const pair = el("div");
    pair.append(el("dt", label), el("dd", row.played ? value : "—"));
    facts.append(pair);
  }
  section.append(title, facts);
}

function gameCard(game) {
  const card = el("article", undefined, "sports-game");
  const home = teamMap.get(String(game.home)), away = teamMap.get(String(game.away));
  card.setAttribute("aria-label", away.name + (game.neutralSite ? " versus " : " at ") + home.name);
  card.dataset.game = game.id;
  const head = el("header"), time = el("time", gameDate(game.date));
  time.dateTime = game.date;
  const dateTime = game.start ? new Date(game.start) : null;
  const status = game.status === "scheduled" ? (dateTime ? clock.format(dateTime) + " ET" : "Time TBD")
    : game.status === "final" && game.overtime ? (sport === "mlb" ? "Final · Extras" : "Final · OT") : states[game.status];
  head.append(time, el("span", status, "sports-game-state"));
  card.append(head);
  for (const [side, team, score, other] of [["away", away, game.awayScore, game.homeScore], ["home", home, game.homeScore, game.awayScore]]) {
    const row = el("div", undefined, "sports-game-team");
    const name = teamLink(team), abbr = el("span", team.abbr, "sports-abbr");
    abbr.setAttribute("aria-hidden", "true"); name.prepend(abbr);
    name.dataset.focusKey = game.id + "-" + side;
    if (game.status === "final" && score > other) row.classList.add("sports-winner");
    row.append(name, el("span", ["final", "live"].includes(game.status) ? score ?? "—" : "—", "sports-result"));
    card.append(row);
  }
  const meeting = doubleheaders.has(matchupKey(game)) ? "Game " + (game.gameNumber || 1) : "";
  card.append(el("p", [phases[game.phase], meeting, game.neutralSite && "Neutral site", game.venue].filter(Boolean).join(" · "), "sports-venue"));
  return card;
}

// Use the published game day first. MLB may have no exact start for Game 2.
function gameOrder(a, b) {
  const time = game => game.start ? Date.parse(game.start) : Number.MAX_SAFE_INTEGER;
  return a.date.localeCompare(b.date) || time(a) - time(b) || (a.gameNumber || 1) - (b.gameNumber || 1);
}

function renderGames() {
  const games = snapshot.games.filter(game => (!selected("team") || [String(game.home), String(game.away)].includes(selected("team")))
    && (!selected("phase") || game.phase === selected("phase")) && (!selected("day") || game.date === selected("day")));
  const slots = [
    ["live", "In progress", game => game.status === "live"],
    ["upcoming", "Upcoming games", game => game.status === "scheduled"],
    ["results", "Recent results", game => game.status === "final"],
    ["other", "Postponed & canceled", game => game.status === "postponed" || game.status === "canceled"],
  ];
  const lists = [];
  let count = 0;
  for (const [key, title, matches] of slots) {
    if (selected("range") && selected("range") !== key) continue;
    const group = games.filter(matches);
    if (!group.length) continue;
    group.sort(key === "results" ? (a, b) => gameOrder(b, a) : gameOrder);
    count += group.length;
    const block = el("section"), heading = el("h3", title, "sports-list-header"), grid = el("div", undefined, "sports-game-grid");
    block.dataset.range = key;
    const limit = shown[key] || pageSize;
    heading.append(el("span", Math.min(limit, group.length) + " of " + group.length));
    grid.append(...group.slice(0, limit).map(gameCard));
    block.append(heading, grid);
    if (group.length > limit) {
      const button = el("button", "Show more " + title.toLowerCase(), "sports-more");
      button.type = "button"; button.dataset.focusKey = key + "-more";
      button.addEventListener("click", () => {
        shown[key] = limit + pageSize; renderGames();
        const firstNew = $("sports-games").querySelector(`[data-range="${key}"] .sports-game:nth-child(${limit + 1}) a`);
        firstNew?.focus();
      });
      block.append(button);
    }
    lists.push(block);
  }
  $("sports-game-count").textContent = count + (count === 1 ? " game" : " games");
  const empty = snapshot.games.length ? "No games match these filters. Choose another date or clear the filters." : "No games have been published for this season.";
  $("sports-games").replaceChildren(...(lists.length ? lists : [el("p", empty, "sports-note")]));
}

function renderStandings() {
  const rows = records.filter(team => !selected("group") || team.group === selected("group"));
  const target = $("sports-table");
  if (!rows.some(row => row.played)) {
    target.replaceChildren(el("p", "Standings will appear after the first recorded regular-season results.", "sports-note"));
    return;
  }
  const wrapper = el("div", undefined, "sports-scroll"), table = el("table");
  wrapper.tabIndex = 0;
  wrapper.setAttribute("role", "region"); wrapper.setAttribute("aria-label", "Scrollable standings");
  table.setAttribute("aria-label", [league, selected("group"), "standings"].filter(Boolean).join(" "));
  const columns = [["W", "Wins", row => row.wins], ["L", "Losses", row => row.losses]];
  if (sport === "nhl") columns.push(["OTL", "Overtime losses", row => row.overtimeLosses]);
  if (sport === "cfl") columns.push(["T", "Ties", row => row.ties]);
  if (sport === "nhl" || sport === "cfl") columns.push(["PTS", "Standings points", row => row.points]);
  else columns.push(["PCT", "Winning percentage", row => row.pct == null ? "—" : row.pct.toFixed(3)]);
  const header = table.createTHead().insertRow();
  for (const [label, long] of [["Team", "Team"], ...columns]) {
    const cell = el("th", label); cell.scope = "col"; cell.title = long; header.append(cell);
  }
  const body = table.createTBody();
  rows.forEach((team, i) => {
    const row = body.insertRow(), name = el("th"), link = teamLink(team);
    link.dataset.focusKey = "standings-" + team.id;
    link.prepend(el("span", i + 1));
    if (String(team.id) === selected("team")) link.setAttribute("aria-current", "true");
    name.scope = "row"; name.append(link); row.append(name);
    for (const [, , value] of columns) row.append(el("td", value(team)));
  });
  wrapper.append(table); target.replaceChildren(wrapper);
}

function render() {
  const active = document.activeElement?.dataset.focusKey;
  renderTeam(); renderGames(); renderStandings();
  if (active) [...document.querySelectorAll("[data-focus-key]")].find(link => link.dataset.focusKey === active)?.focus({preventScroll: true});
}

function showFreshness() {
  if (!snapshot) return;
  const time = new Date(snapshot.updatedAt);
  const stale = Date.now() - time.getTime() > 8 * 3600000;
  $("league-status").textContent = [failed && "Refresh failed. Showing saved scores.", "Updated " + stamp.format(time) + " ET", stale && "Update delayed"].filter(Boolean).join(" · ");
  $("league-status").classList.toggle("delayed", failed || stale);
}

function renderSource(data) {
  const source = $("sports-source");
  source.textContent = "Scores and schedules from ";
  try {
    const url = new URL(data.source.url);
    if (url.protocol !== "https:" || url.username || url.password || !data.source.name) throw new Error("No source link");
    source.append(external(data.source.name, url.href));
  } catch { source.append(document.createTextNode(data.source?.name || "the published schedule")); }
}

async function load(signal) {
  const data = await fetchSnapshot("data/sports/" + sport + ".json", {signal, validate: validSnapshot});
  const signature = JSON.stringify(data);
  if (lastSignature !== signature) {
    const initial = !snapshot;
    const rows = standings(league, data.games, data.teams);
    snapshot = data; records = rows;
    teamMap = new Map(snapshot.teams.map(team => [String(team.id), team]));
    doubleheaders = new Set(snapshot.games.filter(game => game.gameNumber > 1).map(matchupKey));
    $("league-context").textContent = sportName + " · " + data.season;
    configureFilters(initial); renderSource(data); render();
    lastSignature = signature;
  }
  failed = false; showFreshness();
  $("league-retry").hidden = true;
  $("sports-workspace").setAttribute("aria-busy", "false");
}

function onError() {
  failed = true;
  if (snapshot) showFreshness();
  else {
    $("league-status").textContent = "League data is temporarily unavailable. Please try again.";
    $("league-status").classList.add("delayed");
    $("sports-games").replaceChildren(el("p", "Scores could not be loaded.", "sports-note"));
    $("sports-table").replaceChildren(el("p", "Standings could not be loaded.", "sports-note"));
  }
  $("league-retry").hidden = false;
  $("sports-workspace").setAttribute("aria-busy", "false");
}

function watch() {
  watcher?.stop();
  $("league-retry").hidden = true;
  $("league-status").textContent = "Checking for updates…";
  $("sports-workspace").setAttribute("aria-busy", "true");
  watcher = startAutoRefresh(load, {manifestUrl: null, intervalMs: 300000, onError, onCheck: showFreshness});
}

document.title = league + " scores & standings | OutlierBaseline";
$("league-heading").textContent = league + " scores & standings";
$("league-context").textContent = sportName;
if (sport === "nba") $("group-name").textContent = "Conference";
$("sports-record-note").textContent = "Based on recorded regular-season finals. Tiebreaks may differ from official standings.";
$("sports-official").append(external("Official " + league + " schedule", scheduleUrl), external("Official standings", standingsUrl));
$("league-retry").addEventListener("click", watch);
for (const key of filters) control(key).addEventListener("change", () => {
  if (key === "team") for (const reset of ["range", "phase", "day", "group"]) control(reset).value = "";
  if (key !== "group") shown = {};
  writeFilters();
  if (key === "group") renderStandings();
  else render();
});
$("sports-reset").addEventListener("click", () => {
  for (const key of filters) control(key).value = "";
  shown = {}; writeFilters(); render(); control("team").focus();
});
watch();

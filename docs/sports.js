import {fetchSnapshot, startAutoRefresh} from "./auto-refresh.mjs?v=20261215-navy1";
import {standings} from "./sport-standings.mjs?v=20261215-cfb1";
import {marketLine, watchMarkets} from "./sportsbook-lines.mjs?v=20261215-players1";

// Legacy team ids could point to unrelated schools, so start old links at all FBS teams.
if (new URLSearchParams(location.search).get("league")?.toLowerCase() === "cfl") {
  history.replaceState(null, "", location.pathname + "?league=cfb" + location.hash);
}
const params = new URLSearchParams(location.search);
const requested = params.get("league")?.toLowerCase();
const division = requested === "cfb" && params.get("division")?.toLowerCase() === "fcs" ? "fcs" : "fbs";
const subdivision = division.toUpperCase();
const leagues = {
  nba: ["Basketball", "https://www.nba.com/games", "https://www.nba.com/standings"],
  mlb: ["Baseball", "https://www.mlb.com/schedule", "https://www.mlb.com/standings"],
  nhl: ["Hockey", "https://www.nhl.com/schedule", "https://www.nhl.com/standings/"],
  cfb: ["NCAA Division I " + subdivision, "https://www.ncaa.com/scoreboard/football/" + division, "https://www.ncaa.com/standings/football/" + division],
};
const states = {final: "Final", scheduled: "Scheduled", live: "In progress", postponed: "Postponed", canceled: "Canceled"};
const sport = Object.hasOwn(leagues, requested) ? requested : "nba";
const league = sport.toUpperCase(), [sportName, scheduleUrl, standingsUrl] = leagues[sport];
const college = sport === "cfb", leagueName = college ? "College football" : league;
const eligible = team => !college || team[division] === true;
const allTeams = college ? "All " + subdivision + " teams" : "All teams";
const directory = "players.html?league=" + sport + (college && division === "fcs" ? "&division=fcs" : "");
const phases = {regular: "Regular season", playoffs: college && division === "fbs" ? "Bowls & playoffs" : "Playoffs",
  preseason: "Preseason", other: college ? "Conference championships" : "Other"};
const conferenceRecord = row => row.conferencePct == null ? "—" : row.conferenceWins + "–" + row.conferenceLosses;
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
const staleAfter = 8 * 3600000;
const validName = value => typeof value === "string" && value.trim().length > 0;
const filters = ["team", "range", "day", "phase", "group"];
const control = key => $("sports-" + key);
const selected = key => control(key).value;
let snapshot, teamMap, doubleheaders, records, lastSignature, watcher, failed = false;
let leaders, leadersDelayed = false;
let shown = {};

function external(label, url) {
  const node = el("a", label + " ↗");
  node.href = url; node.target = "_blank"; node.rel = "noopener noreferrer";
  return node;
}

function validSnapshot(data) {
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
  const school = teamMap.get(String(team.id));
  if (college && !school.fbs && !school.fcs) return el("span", label, "sports-opponent");
  const link = el("a", label);
  const target = new URLSearchParams({league: sport});
  if (college && school.fcs === true) target.set("division", "fcs");
  target.set("team", team.id);
  link.href = "sports.html?" + target;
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
  if (college && division === "fcs") url.searchParams.set("division", "fcs");
  else url.searchParams.delete("division");
  for (const key of filters) {
    if (selected(key)) url.searchParams.set(key, selected(key));
    else url.searchParams.delete(key);
  }
  history.replaceState(null, "", url);
  $("sports-reset").hidden = !filters.some(selected);
}

function configureFilters(initial) {
  const values = Object.fromEntries(filters.map(key => [key, initial ? params.get(key) : selected(key)]));
  const teams = [...teamMap.values()].filter(eligible).sort((a, b) => a.name.localeCompare(b.name));
  options("team", allTeams, teams.map(team => [team.id, team.name]), values.team);
  const dates = [...new Set(snapshot.games.map(game => game.date))].sort();
  options("day", "All dates", dates.map(date => [date, gameDate(date, shortDay)]), values.day);
  const stages = new Set(snapshot.games.map(game => game.phase));
  options("phase", "All stages", Object.entries(phases).filter(([phase]) => stages.has(phase)), values.phase);
  const groups = [...new Set(teams.map(team => team.group).filter(Boolean))].sort();
  options("group", allTeams, groups.map(label => [label, label]), values.group);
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
  const clear = el("a", "View all " + (college ? subdivision : league) + " teams");
  clear.href = "sports.html?league=" + sport + (college && division === "fcs" ? "&division=fcs" : "");
  clear.dataset.focusKey = "all-teams";
  title.append(el("p", [row.group, college ? snapshot.season + " season" : "Regular season"].filter(Boolean).join(" · "), "sports-kicker"), heading, clear);
  const players = el("a","Player profiles →", "team-profiles");
  players.href = directory + "&team=" + encodeURIComponent(row.id);
  title.append(players);
  const facts = el("dl");
  const record = [row.wins, row.losses];
  if (sport === "nhl") record.push(row.overtimeLosses);
  const summary = college ? [["Overall", record.join("–")], ["Conference", conferenceRecord(row)]] : [["Record", record.join("–")]];
  for (const [label, value] of [...summary, ["Home", row.homeRecord], ["Away", row.awayRecord], ["Last 10", row.lastTen], ["Streak", row.streak]]) {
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
    if (college && !eligible(team) && name.tagName === "A") {
      const opponentDivision = team.fcs ? "FCS" : "FBS";
      abbr.append(el("small", opponentDivision));
      name.setAttribute("aria-label", team.name + " (" + opponentDivision + ")");
    }
    abbr.setAttribute("aria-hidden", "true"); name.prepend(abbr);
    name.dataset.focusKey = game.id + "-" + side;
    if (game.status === "final" && score > other) row.classList.add("sports-winner");
    row.append(name, el("span", ["final", "live"].includes(game.status) ? score ?? "—" : "—", "sports-result"));
    card.append(row);
  }
  const meeting = doubleheaders.has(matchupKey(game)) ? "Game " + (game.gameNumber || 1) : "";
  const stage = college && validName(game.eventName) ? game.eventName
    : college && game.phase === "regular" && game.conferenceGame ? "Conference game" : phases[game.phase];
  card.append(el("p", [stage, meeting, game.neutralSite && "Neutral site", game.venue].filter(Boolean).join(" · "), "sports-venue"));
  if (game.status === "scheduled") card.append(marketLine(league, game, home.abbr, away.abbr));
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
  const group = selected("group");
  const rows = college && group ? standings(league, snapshot.games, snapshot.teams, group, division)
    : records.filter(team => !group || team.group === group);
  const target = $("sports-table");
  if (!rows.some(row => row.played)) {
    target.replaceChildren(el("p", "Standings will appear after the first recorded regular-season results.", "sports-note"));
    return;
  }
  const wrapper = el("div", undefined, "sports-scroll"), table = el("table");
  if (college && !group) wrapper.classList.add("college-standings");
  wrapper.tabIndex = 0;
  wrapper.setAttribute("role", "region"); wrapper.setAttribute("aria-label", "Scrollable standings");
  table.setAttribute("aria-label", [leagueName, college && subdivision, group, "standings"].filter(Boolean).join(" "));
  const columns = college ? [] : [["W", "Wins", row => row.wins], ["L", "Losses", row => row.losses]];
  if (college) columns.push(["Conf", "Conference wins and losses", conferenceRecord], ["Overall", "Overall wins and losses", row => row.wins + "–" + row.losses]);
  else if (sport === "nhl") columns.push(["OTL", "Overtime losses", row => row.overtimeLosses], ["PTS", "Standings points", row => row.points]);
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

function sourceUrl(source) {
  if (!validName(source?.name) || !validName(source.url)) return null;
  try {
    const url = new URL(source.url);
    return url.protocol === "https:" && !url.username && !url.password ? url.href : null;
  } catch { return null; }
}

// Optional player results are checked independently. A missing or malformed
// category should never prevent a good scoreboard from reaching the page.
function readLeaders(data) {
  const input = college && division === "fcs" ? data.fcsLeaders : data.leaders;
  if (input?.season !== data.season || !Array.isArray(input.categories) || !sourceUrl(input.source)
    || !validName(input.updatedAt) || !Number.isFinite(Date.parse(input.updatedAt))
    || Date.parse(input.updatedAt) > Date.now() + 300000) return null;
  const categories = new Map();
  for (const category of input.categories) {
    if (!validName(category?.id) || !validName(category.label) || !validName(category.unit)
      || !Array.isArray(category.rows) || !category.rows.length || categories.has(category.id)) continue;
    const ids = new Set();
    const ok = category.rows.every(row => {
      if (!validName(row?.id) || ids.has(row.id) || !validName(row.name)
        || typeof row.team !== "string" || !Number.isFinite(row.value)) return false;
      ids.add(row.id);
      return true;
    });
    if (ok) categories.set(category.id, category);
  }
  return categories.size ? {...input, categories} : null;
}

function renderPlayerRows() {
  const category = leaders.categories.get($("leaders-category").value);
  const rows = [...category.rows].sort((a, b) => b.value - a.value);
  const top = rows.slice(0, 10);
  const digits = Math.min(4, Math.max(...top.map(row => String(row.value).split(".")[1]?.length || 0)));
  const number = new Intl.NumberFormat("en-US", {minimumFractionDigits: digits, maximumFractionDigits: digits});
  const scope = college ? subdivision + " · " + leaders.season + " ESPN season totals"
    : league + " · " + leaders.season + " regular season";
  $("leaders-scope").textContent = scope + " · All teams · Top " + top.length;
  $("leaders-table").setAttribute("aria-label", scope + " · " + category.label);
  $("leaders-unit").textContent = category.unit;
  $("leaders-unit").title = category.label;
  const focused = document.activeElement?.dataset.leaderId;
  let rank = 0;
  $("leaders-rows").replaceChildren(...top.map((player, i) => {
    if (rows[i - 1]?.value !== player.value) rank = i + 1;
    const tie = rank !== i + 1 || rows[i + 1]?.value === player.value;
    const row = el("tr"), place = el("td", (tie ? "T" : "") + rank), name = el("th");
    const profile = el("a",player.name);
    profile.href = directory + "&player=" + encodeURIComponent(player.id);
    profile.dataset.leaderId = "player-" + player.id;
    name.append(profile);
    row.dataset.rank = rank;
    if (tie) place.setAttribute("aria-label", "Tied for " + rank);
    name.scope = "row";
    const affiliation = el("td", player.team.trim() || "—");
    const school = college && teamMap.get(String(player.teamId));
    if (school && eligible(school)) {
      const link = teamLink(school, player.team.trim() || school.abbr);
      link.dataset.leaderId = player.id;
      link.title = school.name;
      link.setAttribute("aria-label", school.name);
      affiliation.replaceChildren(link);
    }
    row.append(place, name, affiliation, el("td", number.format(player.value)));
    return row;
  }));
  if (focused) {
    const link = [...$("leaders-rows").querySelectorAll("a")].find(node => node.dataset.leaderId === focused);
    (link || $("leaders-category")).focus({preventScroll:true});
  }
}

function updateLeaders(data, initial) {
  const next = readLeaders(data);
  leadersDelayed = leaders?.season === data.season && (!next || Date.parse(next.updatedAt) < Date.parse(leaders.updatedAt));
  if (leadersDelayed) return;
  leaders = next;
  $("leaders").hidden = $("leaders-link").hidden = !leaders;
  if (!leaders) return;
  const select = $("leaders-category"), previous = select.value;
  select.replaceChildren(...[...leaders.categories.values()].map(category => new Option(category.label, category.id)));
  if (leaders.categories.has(previous)) select.value = previous;
  renderPlayerRows();
  const source = $("leaders-source"), focused = source.contains(document.activeElement);
  source.replaceChildren(external(leaders.source.name, sourceUrl(leaders.source)));
  if (focused) source.firstElementChild.focus({preventScroll: true});
  $("leaders-updated").dateTime = leaders.updatedAt;
  $("leaders-updated").textContent = "Updated " + stamp.format(new Date(leaders.updatedAt)) + " ET";
  if (initial && location.hash === "#leaders" && document.activeElement === document.body) $("leaders").focus();
}

function showFreshness() {
  if (!snapshot) return;
  const time = new Date(snapshot.updatedAt);
  const stale = Date.now() - time.getTime() > staleAfter;
  $("league-status").textContent = [failed && "Refresh failed. Showing saved scores.", "Updated " + stamp.format(time) + " ET", stale && "Update delayed"].filter(Boolean).join(" · ");
  $("league-status").classList.toggle("delayed", failed || stale);
  if (leaders) {
    const old = Date.now() - Date.parse(leaders.updatedAt) > staleAfter;
    $("leaders-status").textContent = failed || leadersDelayed || old ? "Update delayed. Showing saved player stats." : "";
  }
}

function renderSource(data) {
  const source = $("sports-source");
  source.textContent = "Scores and schedules from ";
  const url = sourceUrl(data.source);
  source.append(url ? external(data.source.name, url) : data.source?.name || "the published schedule");
}

async function load(signal) {
  const data = await fetchSnapshot("data/sports/" + sport + ".json", {signal, validate: validSnapshot});
  const signature = JSON.stringify(data);
  if (lastSignature !== signature) {
    const initial = !snapshot;
    const teams = new Map(data.teams.map(team => [String(team.id), team]));
    // Keep each matchup once. Shared games belong to both subdivisions, with
    // the opponent's full team details available when calculating records.
    const games = college ? data.games.filter(game => eligible(teams.get(String(game.home))) || eligible(teams.get(String(game.away)))) : data.games;
    const rows = standings(league, games, data.teams, "", division);
    snapshot = {...data, games}; records = rows; teamMap = teams;
    doubleheaders = new Set(snapshot.games.filter(game => game.gameNumber > 1).map(matchupKey));
    $("league-context").textContent = sportName + " · " + data.season;
    configureFilters(initial); renderSource(data); render();
    updateLeaders(data, initial);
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

document.title = (college ? subdivision + " " : "") + leagueName + " scores & standings | OutlierBaseline";
$("league-heading").textContent = leagueName + " scores & standings";
$("league-context").textContent = sportName;
$("player-directory").href = directory;
$("player-directory").textContent = (college ? subdivision + " " : "") + "Player profiles →";
watchMarkets();
if (sport === "nba" || college) $("group-name").textContent = "Conference";
if (college) {
  document.body.classList.add("college-football");
  $("college-division").hidden = false;
  $("college-division").querySelector('[data-division="' + division + '"]').setAttribute("aria-current", "page");
  $("standings-heading").textContent = subdivision + " conference standings";
  $("sports-record-note").textContent = "Conference records cover regular-season games. Overall records include the postseason. Teams are sorted by win rate. Official tiebreaks may differ.";
} else {
  $("sports-record-note").textContent = "Based on recorded regular-season finals. Tiebreaks may differ from official standings.";
}
$("sports-official").append(external(college ? "NCAA " + subdivision + " scoreboard" : "Official " + league + " schedule", scheduleUrl), external("Official standings", standingsUrl));
$("league-retry").addEventListener("click", watch);
$("leaders-category").addEventListener("change", renderPlayerRows);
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

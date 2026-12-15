import {chartPoints, directoryRoute, fold, statSeries, statText, validDirectory} from "./player-directory.mjs?v=20261215-players1";
import {fetchSnapshot} from "./auto-refresh.mjs?v=20261215-scroll1";

const $ = id => document.getElementById(id);
const el = (tag, text) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
};
const {league, division, query} = directoryRoute(location.search);
const sport = (division || league).toUpperCase(), nfl = league === "nfl";
const scoreboard = nfl ? "stats.html" : "sports.html?" + query;
const pageSize = 40;
let data, entries, profiles, current, visible = pageSize, metrics = [], total = 0;
const groupNotes = {
  nfl: "Regular-season totals from available NFL box scores since 2016. Groups without recorded production are omitted. Longest kicks and punts use the longest play.",
  cfb: "ESPN season totals can include playoff and bowl games. Players are listed under the last school and subdivision recorded for them.",
  nba: "Regular-season statistics for players listed by ESPN. Shooting totals and per-game averages use separate tables.",
  mlb: "Regular-season totals. In the IP column, .1 means one out and .2 means two outs. A plus sign counts additional teams in the season total.",
  nhl: "Regular-season statistics for skaters and goalies.",
};
const teamKey = player => player.teamId || player.team;
const teamName = player => data.teams?.[player.teamId] || player.team;
const title = sport + " player profiles | OutlierBaseline";
document.title = title;
$("context").textContent = (division ? "College football · " : "") + sport + " / Season statistics";
$("results-link").href = scoreboard;
$("leaders-link").href = nfl ? "stats.html?view=leaders" : scoreboard + "#leaders";
$("matchups-link").href = nfl ? "odds.html" : scoreboard + "&range=upcoming#scores";
if (division) {
  document.body.classList.add("college-football");
  $("college-division").hidden = false;
  document.querySelector('[data-division="' + division + '"]').setAttribute("aria-current", "page");
  $("team-label").textContent = "Latest school";
  $("find").placeholder = "Name or school";
}

function selectOptions(id, items, label) {
  const choices = [...items].sort((a,b) => a[1].localeCompare(b[1], "en"));
  $(id).replaceChildren(new Option(label, ""), ...choices.map(([key, name]) => new Option(name, key)));
}

function profileURL(id) {
  const params = new URLSearchParams(query);
  if (id) params.set("player", id);
  for (const key of ["find", "team", "position"]) {
    if ($(key).value) params.set(key, $(key).value);
  }
  return "players.html?" + params;
}

function renderList(append = false) {
  const words = fold($("find").value).split(/\s+/), team = $("team").value, pos = $("position").value;
  const results = entries.filter(({player:p, text}) => (!team || teamKey(p) === team) &&
    (!pos || p.position === pos) && words.every(word => text.includes(word)));
  const list = $("people");
  if (!append) {
    visible = pageSize;
    list.replaceChildren();
    list.scrollTop = 0;
  }
  const offset = list.childElementCount;
  total = results.length;
  $("count").textContent = total.toLocaleString("en-US") + (total === 1 ? " player" : " players");
  $("more").hidden = total <= visible;
  for (const {player:p} of results.slice(offset, visible)) {
    const link = el("a");
    link.href = profileURL(p.id);
    link.dataset.id = p.id;
    if (p.id === current) link.setAttribute("aria-current","true");
    link.append(el("strong",p.name), el("span",[p.position, p.team, p.seasons[0].season].filter(Boolean).join(" · ")));
    list.append(link);
  }
  if (!total) list.append(el("p","No matches. Try another name or clear the filters."));
  if (append) list.children[offset]?.focus();
  return results[0]?.player;
}

function drawChart() {
  const metric = metrics[$("metric").selectedIndex];
  if (!metric) return;
  const {column, values} = metric;
  const points = chartPoints(column.key, values);
  $("chart").replaceChildren(...values.map(({season, team, value}, i) => {
    const row = el("div"), label = el("span", season), bar = el("i");
    row.className = "bar";
    label.append(el("small",team));
    bar.setAttribute("aria-hidden","true");
    bar.style.setProperty("--offset", points[i].offset + "%");
    bar.style.setProperty("--length", points[i].length + "%");
    row.append(label, bar, el("b",statText(column.key, value)));
    return row;
  }));
}

function statTable(player, group) {
  const section = el("section"), wrap = el("div"), table = el("table");
  section.append(el("h3",group.label));
  wrap.className = "sports-scroll";
  wrap.tabIndex = 0;
  wrap.setAttribute("role","region");
  wrap.setAttribute("aria-label", group.label + " history");
  table.setAttribute("aria-label",player.name + " · " + group.label);
  const head = table.createTHead().insertRow(), body = table.createTBody();
  for (const col of [{label:"Season"}, {label:"Team"}, ...group.columns]) {
    const cell = el("th",col.label);
    cell.scope = "col";
    if (col.title) cell.title = col.title;
    head.append(cell);
  }
  for (const season of player.seasons) {
    const values = season.stats[group.id];
    if (!values) continue;
    const row = body.insertRow(), cell = el("th",season.season);
    cell.scope = "row";
    row.append(cell, el("td", season.team));
    values.forEach((value,i) => row.append(el("td",statText(group.columns[i].key,value))));
  }
  wrap.append(table);
  const legend = el("details");
  legend.append(el("summary","Column guide"),el("p",group.columns.map(c => c.label + " – " + c.title).join(" · ")));
  section.append(wrap,legend);
  return section;
}

function showPlayer(id, focus = false) {
  const p = profiles.get(id);
  current = p?.id;
  $("history").hidden = !p;
  $("schedule").hidden = true;
  $("player-context").textContent = sport + " · " + (p?.position || "Player history");
  $("player-name").textContent = p?.name || (id ? "Profile unavailable" : "Choose a player");
  document.title = p ? p.name + " | " + sport + " | OutlierBaseline" : title;
  for (const link of $("people").querySelectorAll("a")) {
    if (link.dataset.id === current) link.setAttribute("aria-current","true");
    else link.removeAttribute("aria-current");
  }
  if (p) {
    const latest = p.seasons[0];
    $("bio").textContent = [teamName(p), "Last recorded " + latest.season, p.bio].filter(Boolean).join(" · ");
    if (!nfl && p.teamId && data.teams?.[p.teamId] && latest.season === data.season) {
      $("schedule").hidden = false;
      $("schedule").href = scoreboard + "&team=" + encodeURIComponent(p.teamId);
    }
    const groups = data.groups.filter(g => p.seasons.some(s => s.stats[g.id]));
    $("tables").replaceChildren(...groups.map(g => statTable(p,g)));
    metrics = [];
    const options = [];
    for (const group of groups) {
      const block = el("optgroup");
      block.label = group.label;
      group.columns.forEach((column, index) => {
        const values = statSeries(p,group.id,index);
        if (!values.some(row => row.value != null)) return;
        block.append(new Option(column.title, String(metrics.length)));
        metrics.push({column, values, group:group.id});
      });
      if (block.children.length) options.push(block);
    }
    $("metric").replaceChildren(...options);
    const preferred = ({QB:"passing",RB:"rushing",WR:"receiving",TE:"receiving",K:"kicking",P:"punting"})[p.position];
    const key = ({nba:"avgPoints", mlb:p.position === "P" ? "strikeOuts" : "homeRuns", nhl:"points"})[league];
    const match = metrics.findIndex(m => (key ? m.column.key === key : m.group === preferred &&
      (m.column.key.includes("yards") || m.column.key.endsWith("Yards") || ["kicking","punting"].includes(preferred))) && m.values[0].value != null);
    const first = metrics.findIndex(m => m.group !== "general" && m.values[0].value && !["gamesPlayed","games"].includes(m.column.key));
    $("metric").selectedIndex = match >= 0 ? match : Math.max(0,first);
    drawChart();
    $("coverage").textContent = groupNotes[league] + " A dash means the source has no recorded value. Seasons without data are omitted.";
  } else {
    $("bio").textContent = id ? "This player has no recorded stats in this directory. Search by name or choose another league." : "Use the directory to view season statistics.";
  }
  if (focus) {
    $("profile").focus({preventScroll:true});
    $("profile").scrollIntoView({block:"start", behavior:"instant"});
  }
}

function restore(initial = false) {
  const params = new URLSearchParams(location.search);
  for (const key of ["find","team","position"]) $(key).value = params.get(key) || "";
  current = params.get("player");
  const first = renderList();
  const featured = !current && !$("team").value && !$("find").value && !$("position").value && profiles.get(data.featured?.[division || league]);
  showPlayer(current || featured?.id || first?.id, initial && !!current && matchMedia("(max-width: 760px)").matches);
}

function filter() {
  const first = renderList();
  showPlayer(first?.id);
  history.replaceState(null, "", profileURL(null));
}

async function load() {
  $("retry").hidden = true;
  $("freshness").textContent = "Loading player history…";
  try {
    data = await fetchSnapshot("data/players/" + league + ".json", {validate: payload => validDirectory(payload,league)});
    entries = data.players.filter(p => !division || p.division === division).map(p => ({
      player:p, text:fold([p.name, p.team, teamName(p), p.position].join(" ")),
    })).sort((a,b) => b.player.seasons[0].season.localeCompare(a.player.seasons[0].season) || a.text.localeCompare(b.text));
    profiles = new Map(entries.map(({player}) => [player.id,player]));
    selectOptions("team", new Map(entries.map(({player:p}) => [teamKey(p),teamName(p)])),division ? "All schools" : "All teams");
    selectOptions("position",new Map(entries.filter(({player:p}) => p.position).map(({player:p}) => [p.position,p.position])),"All");
    const date = new Date(data.updatedAt);
    $("freshness").textContent = "Updated " + date.toLocaleString("en-US",{dateStyle:"medium",timeStyle:"short",timeZone:"America/New_York"}) + " ET" +
      (Date.now()-date.getTime()>48*3600000 ? " · Update delayed" : "");
    const source = el("a",data.source.name);
    if (new URL(data.source.url).protocol === "https:") source.href = data.source.url;
    $("source").replaceChildren("Season data from ",source," · Latest recorded team may differ from the current roster.");
    $("content").hidden = false;
    restore(true);
  } catch {
    $("freshness").textContent = "Player history is temporarily unavailable.";
    $("retry").hidden = false;
  }
}
$("find").addEventListener("input", filter);
for (const id of ["team","position"]) $(id).addEventListener("change",filter);
$("clear").onclick = () => { for (const id of ["team","position","find"]) $(id).value = ""; filter(); $("find").focus(); };
$("more").onclick = () => {visible += pageSize; renderList(true);};
$("metric").onchange = drawChart;
$("retry").onclick = load;
$("people").addEventListener("click", event => {
  const link = event.target.closest("a");
  if (!link || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  history.pushState(null, "", link.href);
  showPlayer(link.dataset.id,true);
});
window.addEventListener("popstate", () => { if (entries) restore(); });
load();

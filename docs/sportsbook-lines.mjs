// Scheduled games only. An absent market must never imply an even matchup.
const HOUR = 3600000;
const formatter = new Intl.DateTimeFormat("en-US", {month:"short",day:"numeric",hour:"numeric",minute:"2-digit",timeZone:"America/New_York"});
const price = new Intl.NumberFormat("en-US",{maximumFractionDigits:2,signDisplay:"exceptZero"});

export function pregameMarket(data, league, game, now = Date.now()) {
  const checked = Date.parse(data?.updatedAt);
  const start = Date.parse(game.start || game.kickoff);
  const quote = data?.leagues?.[league]?.[game.id || game.game_id];
  if (data?.schemaVersion !== 1 || !Number.isFinite(checked) || checked > now + 300000 || now - checked > 14*HOUR ||
      !quote || !Array.isArray(quote.books) || !quote.books.length || !Number.isFinite(quote.homeSpread) ||
      (game.status && game.status !== "scheduled") || !Number.isFinite(start) || start <= now ||
      start !== Date.parse(quote.start) || start > checked + 168*HOUR ||
      quote.home !== game.home || quote.away !== game.away) return null;
  const keys = new Set();
  let sum = 0;
  for (const book of quote.books) {
    const key = typeof book?.name === "string" && book.name.toLowerCase().replace(/\s/g,"");
    if (!key || keys.has(key) || !Number.isFinite(book.homeSpread)) return null;
    if (book.updatedAt != null) {
      const stamp = Date.parse(book.updatedAt);
      if (!Number.isFinite(stamp) || stamp > checked || now - stamp > 14*HOUR) return null;
    }
    keys.add(key);
    sum += book.homeSpread;
  }
  if (Math.abs(quote.homeSpread - sum/keys.size) > .005001) return null;
  return quote;
}

export function spreadText(home, away, handicap) {
  return handicap === 0 ? "Pick’em" : (handicap < 0 ? home : away) + " " + price.format(-Math.abs(handicap));
}

let snapshot;
const games = new WeakMap();
const element = (tag,text) => Object.assign(document.createElement(tag),{textContent:text});
function paint(node) {
  const context = games.get(node);
  if (!context) return;
  const {league,game,home,away} = context;
  const quote = pregameMarket(snapshot, league, game);
  const label = league === "MLB" ? "Run line" : league === "NHL" ? "Puck line" : "Spread";
  const state = quote ? snapshot.updatedAt : "empty";
  if (state === context.state) return;
  context.state = state;
  if (!quote) {
    node.replaceChildren(element("span",label + " unavailable"));
    return;
  }
  const details = document.createElement("details");
  const old = node.querySelector("details");
  const focused = old?.contains(document.activeElement);
  details.open = old?.open || false;
  const summary = document.createElement("summary");
  const value = element("strong",spreadText(home,away,quote.homeSpread));
  const count = quote.books.length;
  summary.append(element("span",count > 1 ? label + " avg · " + count + " books" : label + " · " + quote.books[0].name),value);
  const explanation = count > 1 ? "Equal weight for each sportsbook." : "One sportsbook has a verified line.";
  details.append(summary,element("p",explanation + " A minus sign marks the favorite."));
  for (const book of quote.books) {
    const row = element("div",book.name);
    const lines = book.homeSpread === 0 ? "Pick’em" : away + " " + price.format(-book.homeSpread) + " / " + home + " " + price.format(book.homeSpread);
    row.append(element("b",lines));
    details.append(row);
  }
  const sources = (snapshot.sources || []).map(s => s.name).filter(Boolean);
  details.append(element("small", [...sources,"Checked " + formatter.format(new Date(snapshot.updatedAt)) + " ET"].join(" · ")));
  node.replaceChildren(details);
  if (focused) summary.focus({preventScroll:true});
}

export function marketLine(league, game, home = game.home, away = game.away) {
  const node = document.createElement("div");
  node.className = "pregame-line";
  games.set(node, {league, game, home, away});
  paint(node);
  return node;
}

export function watchMarkets() {
  const render = () => document.querySelectorAll(".pregame-line").forEach(paint);
  let last = 0, pending = false;
  async function refresh() {
    if (document.hidden) return;
    render();
    if (pending || Date.now() - last < 300000) return;
    last = Date.now();
    pending = true;
    try {
      const response = await fetch("data/players/spreads.json",{cache:"no-store",signal:AbortSignal.timeout(12000)});
      if (!response.ok) return;
      const next = await response.json();
      if (next.schemaVersion !== 1 || !next.leagues || !Array.isArray(next.sources) ||
          !Number.isFinite(Date.parse(next.updatedAt)) || Date.parse(next.updatedAt) > Date.now() + 300000 ||
          (snapshot && Date.parse(next.updatedAt) < Date.parse(snapshot.updatedAt))) return;
      snapshot = next;
      render();
    } catch { /* Scores remain usable during a line feed outage. */ }
    finally { pending = false; }
  }
  refresh();
  setInterval(refresh,30000);
  document.addEventListener("visibilitychange",refresh);
}

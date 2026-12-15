import {marketLine, watchMarkets} from "./sportsbook-lines.mjs?v=20261215-players1";
import {
  defaultWeek,
  filterOddsGames,
  flattenGames,
  formatMarketVolume,
  formatLine,
  formatPrice,
  formatProbability,
  formatWeather,
  groupMarketRows,
  safeOddsUrl,
  predictionContractRows,
} from "./odds-board.mjs?v=20261027-tools1";
import {startAutoRefresh, fetchSnapshot, snapshotSignature, preserveView} from "./auto-refresh.mjs?v=20260927-refresh1";
import {validateOdds} from "./snapshot-validation.mjs?v=20260927-refresh1";

const DATA_URL = "./data/nfl_odds.json";
const MARKET_ORDER = ["Moneyline", "Spread", "Total"];

const ui = {
  status: document.querySelector("#odds-status"),
  summary: document.querySelector("#odds-summary"),
  week: document.querySelector("#odds-week"),
  provider: document.querySelector("#odds-provider"),
  search: document.querySelector("#odds-search"),
  markets: document.querySelector("#odds-markets"),
  clear: document.querySelector("#odds-clear"),
  games: document.querySelector("#odds-games"),
  loading: document.querySelector("#odds-loading"),
  empty: document.querySelector("#odds-empty"),
  shell: document.querySelector("#odds-games-shell"),
  connection: document.querySelector("#sportsbook-connection"),
  predictionMarkets: document.querySelector("#prediction-markets"),
  predictionSummary: document.querySelector("#prediction-summary"),
  predictionEmpty: document.querySelector("#prediction-empty"),
};

const state = { payload: null, rows: [], week: null, market: "ALL", provider: "ALL", search: "" };

function sportsbookConnection(payload, {now = Date.now(), refreshFailed = false} = {}) {
  const health = payload.source_health?.sportsbooks || {}, status = health.status;
  const feed = health.selected_provider || payload.sources?.sportsbooks?.name || "Sportsbook feed";
  const checked = Date.parse(health.last_success), age = now - checked;
  const recent = Number.isFinite(checked) && age >= -5 * 60000 && age <= 7 * 3600000;
  const retained = (payload.games || []).some(game => (game.rows || []).some(row => row.provider_kind === "sportsbook" && row.retained));
  const current = payload.has_sportsbooks && ["success", "fallback"].includes(status)
    && recent && !retained && !refreshFailed && !["stale", "unavailable", "unknown"].includes(health.freshness);
  if (current) return {
    connected: true,
    title: status === "fallback" ? `${feed} backup comparison snapshot` : `${feed} comparison snapshot`,
    detail: `${status === "fallback" ? "The backup feed supplied this snapshot. " : "The primary feed supplied this snapshot. "}Last successful check ${new Date(checked).toLocaleString()}. Published updates load automatically; displayed prices are saved quotes.`,
  };
  if (status === "not_configured") return {
    connected: false, title: "Full sportsbook price comparison is not configured",
    detail: "Pregame spreads are collected separately. Open a spread to see the books behind it. Averages use one line per book. Filters apply to the market prices below.",
  };
  if (status === "no_upcoming_markets" && !payload.has_sportsbooks) return {
    connected: false, title: "No upcoming sportsbook markets",
    detail: `The provider request succeeded but found no matching upcoming markets.${refreshFailed ? " The latest site update could not load; checking again automatically." : " Published updates load automatically."}`,
  };
  if (payload.has_sportsbooks) return {
    connected: false, title: "Saved sportsbook comparisons",
    detail: `${status === "fallback" ? "Saved backup-feed quotes. " : ""}${refreshFailed ? "The latest site update could not load. " : status === "cached" || status === "failed" || retained ? "The provider refresh failed. " : recent ? "Current provider status is unavailable. " : "A recent successful provider check is not confirmed. "}Previous quotes remain visible${Number.isFinite(checked) ? `; last successful check ${new Date(checked).toLocaleString()}` : " with their original timestamps"}. Updates retry automatically.`,
  };
  return {
    connected: false, title: ["failed", "cached", "partial_failure"].includes(status) ? "Sportsbook refresh unavailable" : "Sportsbook status unavailable",
    detail: "No sportsbook comparisons are available in this snapshot. Public market sources may have different coverage; see Data refresh for provider details.",
  };
}

function renderConnection(refreshFailed = false) {
  const copy = sportsbookConnection(state.payload, {refreshFailed});
  ui.connection.classList.toggle("connected", copy.connected);
  ui.connection.querySelector("strong").textContent = copy.title;
  ui.connection.querySelector("div > span").textContent = copy.detail;
}

function formatKickoff(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Time to be announced";
  return new Intl.DateTimeFormat(undefined, {
    weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
    timeZoneName: "short",
  }).format(date);
}

function providerKind(row) {
  return { sportsbook: "Sportsbook", exchange: "Exchange", reference: "Consensus" }[row.provider_kind] || "Source";
}

function detail(label, value, className = "") {
  const item = document.createElement("div");
  item.className = `odds-game-detail ${className}`.trim();
  const title = document.createElement("span");
  title.textContent = label;
  const text = document.createElement("strong");
  text.textContent = value;
  item.append(title, text);
  return item;
}

function renderLineCell(market, row) {
  const cell = document.createElement("div");
  cell.className = `odds-line-cell source-${row?.provider_kind || "missing"}${row?.is_best ? " best-odds" : ""}`;
  if (!row) {
    cell.classList.add("odds-line-missing");
    cell.textContent = "—";
    return cell;
  }
  const line = document.createElement("strong");
  line.textContent = market === "Moneyline" ? formatPrice(row) : formatLine(row);
  const price = document.createElement("span");
  price.textContent = `${row.retained ? "Saved · " : ""}${market === "Moneyline" ? "To win" : formatPrice(row)}`;
  cell.append(line, price);
  if (row.is_best) {
    const badge = document.createElement("span");
    badge.className = "best-badge";
    badge.textContent = "Best";
    cell.append(badge);
  }
  return cell;
}

function renderMarket(game, market, rows) {
  const section = document.createElement("section");
  section.className = "odds-market-block";
  const heading = document.createElement("h3");
  heading.textContent = market;
  const scroll = document.createElement("div");
  scroll.className = "odds-comparison-scroll";
  scroll.tabIndex = 0;
  scroll.setAttribute("role", "region");
  scroll.setAttribute("aria-label", `${market} odds — scroll to compare both teams`);
  const table = document.createElement("div");
  table.className = "odds-comparison-table";
  table.setAttribute("role", "table");
  table.setAttribute("aria-label", `${market} comparison`);
  const { columns, providers } = groupMarketRows(game, market, rows);

  const head = document.createElement("div");
  head.className = "odds-comparison-row odds-comparison-head";
  head.setAttribute("role", "row");
  ["Sportsbook / source", ...columns.map(column => column.label)].forEach(label => {
    const cell = document.createElement("span");
    cell.setAttribute("role", "columnheader");
    cell.textContent = label;
    head.append(cell);
  });
  table.append(head);

  providers.forEach(providerRow => {
    const row = document.createElement("div");
    row.className = "odds-comparison-row";
    row.setAttribute("role", "row");
    const url = safeOddsUrl(providerRow.provider_url);
    const source = document.createElement(url ? "a" : "span");
    source.className = "odds-comparison-provider";
    if (url) {source.href = url; source.target = "_blank"; source.rel = "noopener noreferrer";}
    const name = document.createElement("strong");
    name.textContent = providerRow.provider;
    const kind = document.createElement("span");
    kind.textContent = providerKind(providerRow);
    source.append(name, kind);
    row.append(source, ...columns.map(column => renderLineCell(market, providerRow.cells[column.selection])));
    table.append(row);
  });
  scroll.append(table);
  section.append(heading, scroll);
  return section;
}

function renderTeam(code, name, logoUrl) {
  const team = document.createElement("div");
  team.className = "odds-team";
  const mark = document.createElement("span");
  mark.className = "odds-team-mark";
  mark.textContent = code;
  if (logoUrl) {
    const image = document.createElement("img");
    image.src = logoUrl;
    image.alt = "";
    image.loading = "lazy";
    image.addEventListener("load", () => mark.classList.add("has-logo"));
    image.addEventListener("error", () => image.remove());
    mark.prepend(image);
  }
  const label = document.createElement("span");
  const fullName = document.createElement("strong");
  fullName.textContent = name;
  const abbreviation = document.createElement("small");
  abbreviation.textContent = code;
  label.append(fullName, abbreviation);
  team.append(mark, label);
  return team;
}

function renderGame(game) {
  const card = document.createElement("article");
  card.className = "odds-game-card";

  const header = document.createElement("header");
  header.className = "odds-game-header";
  const matchup = document.createElement("div");
  matchup.className = "odds-matchup-teams";
  matchup.append(
    renderTeam(game.away, game.away_name, game.away_logo_url),
    Object.assign(document.createElement("span"), { className: "odds-at", textContent: "at" }),
    renderTeam(game.home, game.home_name, game.home_logo_url),
  );
  const week = document.createElement("span");
  week.className = "odds-week-badge";
  week.textContent = `Week ${game.week}`;
  header.append(matchup, week);

  const metadata = document.createElement("div");
  metadata.className = "odds-game-details";
  metadata.append(
    detail("Kickoff", formatKickoff(game.kickoff)),
    detail("Stadium", game.stadium || "Venue to be announced"),
    detail("Field", [game.surface, game.roof].filter(Boolean).join(" · ") || "Details pending"),
  );
  const weather = detail("Weather", `${game.weather?.retained ? "Saved forecast · " : ""}${formatWeather(game.weather)}`, `weather-${game.weather?.status || "pending"}`);
  const weatherUrl = safeOddsUrl(game.weather?.source_url);
  if (weatherUrl) {
    const value = weather.querySelector("strong");
    const link = document.createElement("a");
    link.href = weatherUrl;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = value.textContent;
    value.replaceWith(link);
  }
  metadata.append(weather);

  const markets = document.createElement("div");
  markets.className = "odds-market-grid";
  const grouped = new Map(MARKET_ORDER.map(market => [market, []]));
  game.rows.forEach(row => {
    if (!grouped.has(row.market)) grouped.set(row.market, []);
    grouped.get(row.market).push(row);
  });
  [...grouped.entries()].filter(([, rows]) => rows.length).forEach(([market, rows]) => markets.append(renderMarket(game, market, rows)));
  if (!markets.children.length) {
    const pending = document.createElement("p");
    pending.className = "odds-lines-pending";
    pending.textContent = "No additional market prices available.";
    markets.append(pending);
  }

  card.append(header, metadata, marketLine("NFL",game), markets);
  return card;
}

function renderPredictionMarket(market) {
  const marketUrl = safeOddsUrl(market.url);
  const card = document.createElement(marketUrl ? "a" : "article");
  card.className = "prediction-card";
  if (marketUrl) card.href = marketUrl;
  card.target = "_blank";
  card.rel = "noopener noreferrer";
  const heading = document.createElement("h3");
  heading.textContent = market.title;
  const outcomes = document.createElement("div");
  outcomes.className = "prediction-outcomes";
  const {rows, unavailable} = predictionContractRows(market.contracts);
  rows.forEach(contract => {
    const row = document.createElement("div");
    const label = document.createElement("span");
    label.textContent = contract.question ? `${contract.question} · ${contract.label}` : contract.label;
    const price = document.createElement("strong");
    price.textContent = formatProbability(contract.probability);
    row.append(label, price);
    outcomes.append(row);
  });
  if (!rows.length || unavailable) {
    const note = document.createElement("p"); note.className = "prediction-contract-note";
    note.textContent = "Contract details unavailable · View market";
    outcomes.append(note);
  }
  const meta = document.createElement("div");
  meta.className = "prediction-meta";
  const source = document.createElement("strong");
  source.textContent = market.retained ? "Polymarket · saved ↗" : "Polymarket ↗";
  const volume = document.createElement("span");
  volume.textContent = formatMarketVolume(market.volume);
  meta.append(source, volume);
  card.append(heading, outcomes, meta);
  return card;
}

function renderPredictionMarkets() {
  const markets = state.payload?.prediction_markets || [];
  ui.predictionMarkets.replaceChildren(...markets.map(renderPredictionMarket));
  ui.predictionSummary.textContent = markets.length
    ? `${markets.length} saved NFL markets · probabilities shown only for identified contracts`
    : "No active NFL prediction markets are available in the saved update.";
  ui.predictionEmpty.classList.toggle("hidden", markets.length !== 0);
}

function currentGames() {
  return filterOddsGames(state.payload?.games, state)
    .sort((left, right) => String(left.kickoff).localeCompare(String(right.kickoff)) || left.game_id.localeCompare(right.game_id));
}

function render() {
  const games = currentGames();
  const fragment = document.createDocumentFragment();
  games.forEach(game => fragment.append(renderGame(game)));
  ui.games.replaceChildren(fragment);
  const rows = games.flatMap(game => game.rows);
  const providers = new Set(rows.map(row => row.provider_key)).size;
  ui.summary.textContent = `${games.length} games · ${rows.length} available lines · ${providers} sources`;
  ui.empty.classList.toggle("hidden", games.length !== 0);
}

function populateControls() {
  ui.week.replaceChildren(...state.payload.weeks.map(week => new Option(`Week ${week}`, String(week))));
  if (state.week !== null && !state.payload.weeks.includes(state.week)) ui.week.append(new Option(`Week ${state.week} (no saved data)`, String(state.week)));
  if (state.week !== null) ui.week.value = String(state.week);
  const providers = [...new Map(state.rows.map(row => [row.provider_key, row.provider])).entries()]
    .sort((left, right) => left[1].localeCompare(right[1]));
  ui.provider.replaceChildren(new Option("All sources", "ALL"), ...providers.map(([key, name]) => new Option(name, key)));
  if (state.provider !== "ALL" && !providers.some(([key]) => key === state.provider)) ui.provider.append(new Option(`${state.provider} (no saved data)`, state.provider));
  ui.provider.value = state.provider;
}

function clearFilters() {
  state.market = "ALL";
  state.provider = "ALL";
  state.search = "";
  ui.provider.value = "ALL";
  ui.search.value = "";
  ui.markets.querySelectorAll("[data-market]").forEach(button => button.classList.toggle("active", button.dataset.market === "ALL"));
  ui.markets.querySelectorAll("[data-market]").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.market === "ALL")));
  render();
}

let loadedSignature = null, loadedStatus = "";
async function load(signal) {
    const next = await fetchSnapshot(DATA_URL, {signal, validate: validateOdds});
    const rows = flattenGames(next.games), signature = snapshotSignature(next);
    signal.throwIfAborted();
    state.payload = next; state.rows = rows;
    if (state.week === null) state.week = defaultWeek(state.payload.weeks);
    if (signature !== loadedSignature) {
      preserveView(() => {populateControls(); renderPredictionMarkets(); render();}, [ui.shell]);
      loadedSignature = signature;
    }
    const generated = new Date(state.payload.generated_at);
    loadedStatus = Number.isNaN(generated.getTime())
      ? "Weekly markets loaded"
      : `Snapshot built ${generated.toLocaleString()}`;
    ui.status.textContent = loadedStatus;
    renderConnection();
    ui.loading.classList.add("hidden");
    ui.shell.setAttribute("aria-busy", "false");
}

ui.week.addEventListener("change", event => { state.week = Number(event.target.value); render(); });
ui.provider.addEventListener("change", event => { state.provider = event.target.value; render(); });
ui.search.addEventListener("input", event => { state.search = event.target.value; render(); });
ui.markets.addEventListener("click", event => {
  const button = event.target.closest("[data-market]");
  if (!button) return;
  state.market = button.dataset.market;
  ui.markets.querySelectorAll("[data-market]").forEach(item => item.classList.toggle("active", item === button));
  ui.markets.querySelectorAll("[data-market]").forEach(item => item.setAttribute("aria-pressed", String(item === button)));
  render();
});
ui.clear.addEventListener("click", clearFilters);

watchMarkets();
startAutoRefresh(load, {onError: () => {
  ui.shell.setAttribute("aria-busy", "false");
  ui.status.textContent = state.payload ? `${loadedStatus} · Refresh unavailable; keeping last loaded data` : "Weekly odds unavailable; retrying automatically";
  if (state.payload) renderConnection(true);
  if (!state.payload) {
    ui.connection.classList.remove("connected");
    ui.connection.querySelector("strong").textContent = "Weekly data could not load";
    ui.connection.querySelector("div > span").textContent = "Retrying saved site data automatically. No sportsbook API is called from this page.";
    ui.loading.textContent = "Could not load weekly odds. Retrying automatically.";
  }
}});

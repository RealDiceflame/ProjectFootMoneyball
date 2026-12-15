import {injuryFeed, filterInjuries, injuryCoverage, snapshotFreshness, leagueHeadlineCards} from "./home-data.mjs?v=20261215-tools1";
const $ = id => document.getElementById(id);
const el = (tag, text, className) => { const node = document.createElement(tag); if (text !== undefined) node.textContent = text; if (className) node.className = className; return node; };
const INJURY_PAGE_SIZE = 4;
const SAVED_DATA_STATUS = "Couldn’t refresh · Showing saved data";
const NO_INJURY_REPORTS = "No injury reports available. Missing reports do not mean players are healthy.";
let injuries = [], shown = INJURY_PAGE_SIZE, newsBundle = null, newsBusy = false, newsLastAttempt = 0, newsCardsKey = "";

function portrait(player) {
  const wrapper = el("span", undefined, "home-portrait");
  const initials = el("span", player.player.split(/\s+/).slice(0, 2).map(word => word[0]).join(""));
  initials.setAttribute("aria-hidden", "true"); wrapper.append(initials);
  if (player.photoUrl) {
    const photo = el("img"); photo.alt = `${player.player} portrait`;
    photo.width = 56; photo.height = 56; photo.loading = "lazy"; photo.decoding = "async";
    photo.referrerPolicy = "no-referrer";
    photo.addEventListener("error", () => photo.remove(), {once: true});
    photo.src = player.photoUrl; wrapper.append(photo);
  }
  return wrapper;
}

function injuryDetails(body, row) {
  body.append(el("p", `${row.injury} · ${row.status}`, "home-injury-detail"));
  body.append(el("p", row.currentnessLabel, "home-injury-context"));
  if (row.practice && row.practice !== row.status) body.append(el("p", `Practice: ${row.practice}`, "home-injury-context"));
  const sources = el("div", undefined, "home-injury-source");
  sources.append(el("span", row.reportLabel));
  if (row.url) {
    const source = el("a", "View source ↗"); source.href = row.url;
    source.target = "_blank"; source.rel = "noopener noreferrer"; sources.append(source);
  }
  body.append(sources);
}

function playerSummary(player) {
  const summary = el("div", undefined, "home-player-summary"), body = el("div");
  body.append(el("strong", player.player), el("p", `${player.team} · ${player.pos}`, "home-small"));
  summary.append(portrait(player), body); return summary;
}

function freshnessText(freshness) {
  const label = freshness.label === "Update time unavailable" ? freshness.label : `Updated ${freshness.label}`;
  return `${label}${freshness.stale ? " · Update delayed" : ""}`;
}

function updateInjuryCoverage(bundle, rows) {
  const coverage = injuryCoverage(bundle, rows);
  $("injury-coverage").textContent = coverage.label;
  $("injury-coverage").classList.toggle("stale", coverage.stale);
}

function updateNewsStatus(bundle, cards = leagueHeadlineCards(bundle), refreshFailed = false) {
  const freshness = snapshotFreshness(bundle?.league_news?.updated_at || (!bundle?.league_news ? bundle?.generated_at : null));
  const unavailable = refreshFailed || !bundle || bundle.league_news?.status === "unavailable";
  $("league-news-status").textContent = cards.length
    ? `${cards.length} ${cards.length === 1 ? "story" : "stories"} · ${freshnessText(freshness)}${unavailable ? ` · ${SAVED_DATA_STATUS}` : ""}`
    : "News unavailable.";
  $("league-news-status").classList.toggle("stale", unavailable || freshness.stale);
}

function renderSourcePlayers(bundle, cards = leagueHeadlineCards(bundle)) {
  const list = $("league-news-list"), scroll = list.scrollTop;
  const focused = document.activeElement?.closest("#league-news-list .home-clip");
  // Anchor to a story instead of a pixel when new headlines arrive above a reader.
  // At the top, an unfocused feed should still show the latest lead story.
  const previous = scroll > 0 ? [...list.querySelectorAll(".home-clip")] : [];
  const top = previous.length || focused ? list.getBoundingClientRect().top : 0;
  const anchor = scroll > 0 ? previous.find(link => link.parentElement.getBoundingClientRect().bottom > top) : focused;
  const offset = anchor && anchor.getBoundingClientRect().top - top;
  list.replaceChildren(...cards.map((card, index) => {
    // Preserve chronological order; a missing portrait never changes the lead story.
    const article = el("article", undefined, `home-source-card${index === 0 ? " home-lead-story" : ""}`), link = el("a", undefined, "home-clip");
    link.href = card.url; link.target = "_blank"; link.rel = "noopener noreferrer";
    const title = el("div", undefined, "home-story-copy"), metadata = el("small", `${card.source} · `, "home-story-meta");
    if (card.timestamp) {
      const time = el("time", new Date(card.timestamp).toLocaleString(undefined, {dateStyle: "medium", ...(card.timestamp.includes("T") ? {timeStyle: "short"} : {})}));
      time.dateTime = card.timestamp; metadata.append(time);
    } else metadata.append(el("span", "Publication time unavailable"));
    title.append(metadata, el("h3", card.title));
    const arrow = el("b", "↗"); arrow.setAttribute("aria-hidden", "true"); link.append(title, arrow);
    const players = el("div", undefined, "home-card-players"); players.append(...card.players.map(playerSummary));
    article.append(link); if (card.players.length) article.append(players); return article;
  }));
  updateNewsStatus(bundle, cards);
  if (!cards.length) list.append(el("p", "Try the source links below.", "home-small"));
  if (!focused && !scroll) return;
  const links = [...list.querySelectorAll(".home-clip")];
  const replacement = anchor && links.find(link => link.href === anchor.href);
  list.scrollTop = replacement
    ? list.scrollTop + replacement.getBoundingClientRect().top - list.getBoundingClientRect().top - offset
    : scroll;
  if (focused) (links.find(link => link.href === focused.href) || list).focus({preventScroll: true});
}

function renderInjuries() {
  const focused = document.activeElement?.closest("#home-injury-list article");
  const list = $("home-injury-list");
  const rows = filterInjuries(injuries, $("injury-search").value, $("injury-filter").value);
  $("injury-count").textContent = `${rows.length} report${rows.length === 1 ? "" : "s"}`;
  list.replaceChildren(...rows.slice(0, shown).map(row => {
    const card = el("article", undefined, "home-injury"), body = el("div"), heading = el("div", undefined, "home-injury-heading");
    card.dataset.playerKey = row.key;
    body.append(el("h3", row.player), el("span", `${row.team} · ${row.pos}`, "home-small"));
    const badge = el("span", row.risk ? "RISK" : row.current ? "CURRENT REPORT" : row.freshness === "historical" ? "PAST REPORT" : "UNVERIFIED", `home-badge${row.risk ? " home-risk" : ""}`);
    heading.append(portrait(row), body, badge);
    card.append(heading); injuryDetails(card, row); return card;
  }));
  if (!rows.length) list.append(el("p", injuries.length ? "No reports match your filters." : NO_INJURY_REPORTS, "home-small"));
  $("injury-more").hidden = rows.length <= shown;
  if (focused) {
    // Several players can share a team source URL. Keep focus on the same player.
    const card = [...list.children].find(item => item.dataset.playerKey === focused.dataset.playerKey);
    (card?.querySelector("a") || $("injury-search")).focus({preventScroll: true});
  }
}

async function loadInjuries() {
  if (newsBusy || document.hidden) return;
  newsBusy = true; newsLastAttempt = Date.now();
  try {
    const response = await fetch("data/player_news.json", {cache: "no-store", signal: AbortSignal.timeout(15000)});
    if (!response.ok) throw new Error("Injury snapshot could not be loaded.");
    const bundle = await response.json(), nextInjuries = injuryFeed(bundle);
    if (!Number.isFinite(Date.parse(bundle.generated_at))) throw new Error("Invalid snapshot timestamp");
    const cards = leagueHeadlineCards(bundle), cardKey = JSON.stringify(cards);
    const injuriesChanged = !newsBundle || JSON.stringify(nextInjuries) !== JSON.stringify(injuries);
    const cardsChanged = !newsBundle || cardKey !== newsCardsKey;
    newsCardsKey = cardKey;
    newsBundle = bundle; injuries = nextInjuries;
    updateInjuryCoverage(bundle, injuries);
    const freshness = snapshotFreshness(bundle.generated_at);
    $("injury-freshness").textContent = freshnessText(freshness);
    $("injury-freshness").classList.toggle("stale", freshness.stale);
    for (const id of ["injury-search", "injury-filter", "injury-more"]) $(id).disabled = false;
    if (injuriesChanged) renderInjuries();
    if (cardsChanged) renderSourcePlayers(bundle, cards);
    else updateNewsStatus(bundle, cards);
  } catch {
    if (newsBundle) {
      const saved = injuryFeed(newsBundle);
      if (JSON.stringify(saved) !== JSON.stringify(injuries)) {
        injuries = saved;
        renderInjuries();
      }
      updateInjuryCoverage(newsBundle, injuries);
      const freshness = snapshotFreshness(newsBundle.generated_at);
      $("injury-freshness").textContent = `${freshnessText(freshness)} · ${SAVED_DATA_STATUS}`;
      updateNewsStatus(newsBundle, undefined, true);
      $("injury-freshness").classList.add("stale"); $("league-news-status").classList.add("stale");
      return;
    }
    for (const id of ["injury-search", "injury-filter", "injury-more"]) $(id).disabled = true;
    $("injury-count").textContent = "Reports unavailable";
    $("injury-coverage").textContent = "Report coverage unavailable. Current health unknown.";
    $("injury-freshness").textContent = "Injury reports temporarily unavailable";
    $("injury-freshness").classList.add("stale");
    $("home-injury-list").replaceChildren(el("p", NO_INJURY_REPORTS, "home-small"));
    renderSourcePlayers(null);
  } finally { newsBusy = false; }
}
$("injury-search").addEventListener("input", () => { shown = INJURY_PAGE_SIZE; renderInjuries(); });
$("injury-filter").addEventListener("change", () => { shown = INJURY_PAGE_SIZE; renderInjuries(); });
$("injury-more").addEventListener("click", () => { shown += INJURY_PAGE_SIZE; renderInjuries(); });

// Third-party scripts are optional: opening the disclosure does not grant consent.
// Only the explicit button starts loading, and repeated clicks share one request.
let xFeedPromise = null, xFeedLoaded = false;
function loadXFeed() {
  if (xFeedLoaded || xFeedPromise) return xFeedPromise;
  xFeedPromise = enableXFeed();
  return xFeedPromise;
}
async function enableXFeed() {
  const button = $("load-x-feed");
  button.disabled = true; button.textContent = "Loading NFL posts…";
  $("social-status").textContent = "Loading the NFL on X…";
  const target = $("x-feed"), link = el("a", "View posts from @NFL on X");
  link.className = "twitter-timeline"; link.href = "https://x.com/NFL"; link.target = "_blank"; link.rel = "noopener noreferrer";
  link.dataset.theme = "dark"; link.dataset.height = "560"; link.dataset.dnt = "true"; target.replaceChildren(link);
  try {
    await new Promise((resolve, reject) => {
      const script = document.createElement("script");
      const finish = error => {
        clearTimeout(timeout); script.onload = null; script.onerror = null;
        if (error) {script.remove(); reject(error);} else resolve();
      };
      const timeout = setTimeout(() => finish(new Error("timeout")), 12000);
      script.src = "https://platform.x.com/widgets.js"; script.async = true; script.charset = "utf-8";
      script.onload = () => finish();
      script.onerror = () => finish(new Error("blocked"));
      document.head.append(script);
    });
    // The widget may still be blocked by browser privacy settings after the
    // script loads. Keep the direct source link and avoid claiming posts loaded.
    xFeedLoaded = true;
    button.textContent = "NFL feed enabled";
    $("social-status").textContent = "NFL feed enabled. If posts don’t appear, view them on X.";
  } catch {
    button.disabled = false; button.textContent = "Retry NFL posts";
    $("social-status").textContent = "NFL posts couldn’t load. View them on X.";
  } finally { xFeedPromise = null; }
}
$("load-x-feed").addEventListener("click", loadXFeed);
for (const id of ["injury-search", "injury-filter", "injury-more"]) $(id).disabled = true;
loadInjuries();
// Check our saved file only; visitors never call a news or injury provider.
setInterval(loadInjuries, 60000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && Date.now() - newsLastAttempt >= 60000) loadInjuries();
});

const leagues = ["nfl", "nba", "mlb", "nhl", "cfb"];

export function directoryRoute(search) {
  const params = new URLSearchParams(search);
  const requested = params.get("league")?.toLowerCase();
  const league = leagues.includes(requested) ? requested : "nfl";
  const division = league === "cfb" ? (params.get("division") === "fcs" ? "fcs" : "fbs") : "";
  return {league, division, query: "league=" + league + (division === "fcs" ? "&division=fcs" : "")};
}

export function validDirectory(data, league) {
  if (!data || data.schemaVersion !== 1 || data.league !== league.toUpperCase() ||
      !Number.isFinite(Date.parse(data.updatedAt)) || !Array.isArray(data.groups) || !data.groups.length ||
      !Array.isArray(data.players) || !data.players.length) return false;
  const groups = new Map(data.groups.map(g => [g.id, g.columns.length]));
  const ids = new Set();
  return data.players.every(p => {
    if (!p?.id || !p.name || !p.team || ids.has(p.id) || !p.seasons?.length ||
        (league === "cfb" && !["fbs","fcs"].includes(p.division))) return false;
    ids.add(p.id);
    return p.seasons.every(s => s.season && s.team && s.stats && Object.keys(s.stats).length &&
      Object.entries(s.stats).every(([key, values]) => Array.isArray(values) && values.length === groups.get(key) &&
        values.every(n => n == null || Number.isFinite(n))));
  });
}

export function fold(text) {
  return text.normalize("NFKD").toLowerCase().replace(/[\p{M}'’.\-]/gu, "").trim();
}

export function statText(key, value) {
  if (!Number.isFinite(value)) return "—";
  const digits = ["avg","ops","savePct"].includes(key) ? 3
    : ["era","whip","goalsAgainstAverage"].includes(key) ? 2
    : key.startsWith("avg") || key.endsWith("Pct") || key === "inningsPitched" ? 1 : undefined;
  return value.toLocaleString("en-US", {minimumFractionDigits:digits, maximumFractionDigits:digits ?? 3});
}

export function statSeries(player, group, column) {
  return player.seasons.map(row => ({
    season: row.season, team: row.team, value: row.stats[group]?.[column] ?? null,
  }));
}

// Baseball writes one and two outs as .1 and .2. Only the bar length uses fractional innings.
export function chartPoints(key, rows) {
  const amounts = rows.map(({value:v}) => v == null ? 0 : key === "inningsPitched"
    ? Math.trunc(v) + Math.round((v % 1) * 10) / 3 : v);
  const low = Math.min(0,...amounts), span = Math.max(0,...amounts) - low || 1;
  return amounts.map(v => ({offset: (Math.min(0,v) - low) / span * 100, length: Math.abs(v) / span * 100}));
}

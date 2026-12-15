// All forward-looking views use the same definition of a playable fixture.
// The full-season draft scenario deliberately retains the complete schedule.
const inactive = new Set(['cancelled', 'canceled', 'postponed', 'final', 'completed', 'complete', 'live', 'in_progress', 'in progress']);

export function isUpcomingFixture(game, season, now) {
  const gameSeason = Number(game.season ?? String(game.game_id || '').split('_')[0]);
  return gameSeason === season && (!game.season_type || game.season_type === 'REG')
    && Number.isInteger(game.week) && game.week >= 1 && game.week <= 18
    && !game.completed && !inactive.has(String(game.status).trim().toLowerCase())
    && Date.parse(game.kickoff) > now;
}

export function upcomingGames(inputs, now) {
  return inputs.games.filter(game => isUpcomingFixture(game, inputs.season, now))
    .sort((a, b) => a.week - b.week || Date.parse(a.kickoff) - Date.parse(b.kickoff));
}

import axios from 'axios';

// Same origin: Flask serves the build and the API under /api. In development the CRA proxy
// (src/setupProxy.js) forwards /api to Flask. REACT_APP_API_URL overrides it for a split setup.
const API_BASE_URL = process.env.REACT_APP_API_URL || '/api';

const api = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Every request is about one league: the one picked in the header's league switcher.
const LEAGUE_KEY = 'fantasy.league';

export const getSelectedLeague = () => {
  try {
    return localStorage.getItem(LEAGUE_KEY);
  } catch (e) {
    return null;
  }
};

export const setSelectedLeague = (leagueId) => {
  try {
    if (leagueId) localStorage.setItem(LEAGUE_KEY, leagueId);
    else localStorage.removeItem(LEAGUE_KEY);
  } catch (e) {
    // storage blocked: the backend falls back to the active league
  }
};

api.interceptors.request.use((config) => {
  const leagueId = getSelectedLeague();
  if (leagueId) config.headers['X-League'] = leagueId;
  return config;
});

// Roster freshness: pages load the DB's roster, then ask the backend to refresh MY roster from Yahoo / Fantrax
// (/roster-sync). Every response carries X-Roster-Version (my roster as the DB holds it); a page whose data was
// loaded under another one reloads in place (useRosterRefresh; App.js on coming back to the app).
const rosterVersions = {};   // league -> the version on the latest data response for it (a late reply of another league can't leak in)
api.interceptors.response.use((response) => {
  const v = Number(response.headers?.['x-roster-version']);
  if (!Number.isNaN(v) && !String(response.config?.url || '').includes('roster-sync')) {
    rosterVersions[String(response.config?.headers?.['X-League'] ?? '')] = v;
  }
  return response;
});
export const getRosterVersion = (leagueId) => rosterVersions[String(leagueId ?? '')] ?? 0;

const rosterSyncs = {};   // league -> { at, promise }: one platform refresh per league per 20 s (the server allows one per 15), shared by every component
export const syncRoster = (leagueId) => {
  const key = String(leagueId);
  const hit = rosterSyncs[key];
  if (hit && Date.now() - hit.at < 20000) return hit.promise;
  // {version, changes, status}; a failed call leaves the DB data standing, and the next one asks again
  const promise = api.post('/roster-sync', null, { timeout: 20000 }).then(r => r.data).catch(() => { delete rosterSyncs[key]; return null; });
  rosterSyncs[key] = { at: Date.now(), promise };
  return promise;
};

// The long pull-down (PullToSync): my roster now, the whole league behind it. `running` until that is done.
export const syncLeague = async (leagueId) => {
  const answer = (await api.post('/roster-sync/league')).data;
  rosterSyncs[String(leagueId)] = { at: Date.now(), promise: Promise.resolve(answer) };   // a page opened next compares against this one
  return answer;
};
export const leagueSyncing = async () => (await api.get('/roster-sync/league')).data;   // {running, failed}

// The backend's error message, when it sent one.
// Draft Day tab: targets, max bids and past-auction evidence (the owner's gitignored draft_day.json).
export const getDraftDay = async () => (await api.get('/draft-day')).data;

export const errorMessage = (error) => error?.response?.data?.error || error?.message || 'Request failed';

export const getLeagues = async () => {
  const response = await api.get('/leagues');
  return response.data;
};

export const createLeague = async (name, settings, copyTeamsFrom = null) => {
  const response = await api.post('/leagues', { name, settings, copy_teams_from: copyTeamsFrom });
  return response.data;
};

export const updateLeague = async (leagueId, name, settings, opened) => {
  const response = await api.put(`/leagues/${leagueId}`, { name, settings, opened });
  return response.data;
};

export const activateLeague = async (leagueId) => {
  const response = await api.post(`/leagues/${leagueId}/activate`);
  return response.data;
};

export const deleteLeague = async (leagueId) => {
  const response = await api.delete(`/leagues/${leagueId}`);
  return response.data;
};

export const generateWeeks = async () => {
  const response = await api.get('/leagues/generate-weeks');
  return response.data;
};

export const getPlayers = async () => {
  const response = await api.get('/fantasy');
  return response.data;
};

export const getFantasyTeams = async () => {
  const response = await api.get('/fantasy-teams');
  return response.data;
};

export const createFantasyTeam = async (teamData) => {
  const response = await api.post('/fantasy-teams', teamData);
  return response.data;
};

export const updateFantasyTeam = async (teamId, teamData) => {
  const response = await api.put(`/fantasy-teams/${teamId}`, teamData);
  return response.data;
};

export const deleteFantasyTeam = async (teamId) => {
  const response = await api.delete(`/fantasy-teams/${teamId}`);
  return response.data;
};

// Guillotine: knock a team out (its players become free agents) or undo that.
export const eliminateFantasyTeam = async (teamId, stage = null) => {
  const response = await api.post(`/fantasy-teams/${teamId}/eliminate`, stage ? { stage } : {});
  return response.data;
};

export const restoreFantasyTeam = async (teamId) => {
  const response = await api.post(`/fantasy-teams/${teamId}/restore`);
  return response.data;
};

// price: the auction $ paid (optional; left out, a recorded price is kept)
export const draftPlayer = async (playerName, fantasyTeamId, price = null) => {
  const response = await api.post('/draft-player', {
    player_name: playerName,
    fantasy_team_id: fantasyTeamId,
    ...(price != null && { price })
  });
  return response.data;
};

export const undraftPlayer = async (playerName) => {
  const response = await api.post('/undraft-player', {
    player_name: playerName
  });
  return response.data;
};

// Every team's roster in the current league, with each starter's slot and the starters' average OVR. statType: the
// stats a points league's FPTS a game and ranks come from.
export const getTeamRosters = async (statType) => (await api.get('/team-rosters', { params: { stat_type: statType } })).data;

export const calculateCustomZScores = async (puntCategories, statType = 'projected') => {
  const response = await api.post('/calculate-zscores', {
    punt_categories: puntCategories,
    stat_type: statType
  });
  return response.data;
};

// priceExponent null: the league's own draft.price_exponent. statType: the stats the values rest on.
export const calculateCustomAuctionValues = async (priceExponent, puntCategories = [], statType = 'projected') => {
  const response = await api.post('/calculate-auction-values', {
    ...(priceExponent !== null && { price_exponent: priceExponent }),
    punt_categories: puntCategories,
    stat_type: statType
  });
  return response.data;
};

// The week's matchup (weekStart null: the current week). moves: also the best pickups for the week's
// claims. adds/drops: a what-if roster (repeated query params, which Flask reads with getlist).
export const analyze = async (weekStart = null, timeframe = 'projected', { moves = false, adds = [], drops = [], day = null } = {}) => {
  const params = new URLSearchParams({ timeframe });
  if (weekStart) params.append('week_start', weekStart);
  if (moves) params.append('moves', 'true');
  adds.forEach(p => params.append('add', p));
  drops.forEach(p => params.append('drop', p));
  if (day) params.append('day', day);   // the what-if's claim date: adds play from it, drops until the day before
  const response = await api.get('/analyze', { params });
  return response.data;
};

// Do-not-drop: the Pickup Desk never suggests dropping a flagged player (per league).
export const setUndroppable = async (playerName, undroppable) =>
  (await api.put('/undroppable', { player_name: playerName, undroppable })).data;

// Projections (NBA-wide): team wins by source + the owner's adjustments, player lines by source.
export const getTeamProjections = async () => (await api.get('/projections/teams')).data;
export const setTeamAdjustment = async (team, adjustment) =>
  (await api.put('/projections/teams', { team, adjustment })).data;
export const getPlayerProjections = async (q = '') =>
  (await api.get('/projections/players', { params: { ...(q && { q }) } })).data;
export const setPlayerAdjustment = async (playerId, production, games = null) =>
  (await api.put(`/projections/players/${playerId}`, { production, games })).data;

// Free agents ranked by the categories they'd add in a week (weekStart null: the current week).
export const getPickups = async (weekStart = null, timeframe = 'projected') => {
  const params = { ...(weekStart && { week_start: weekStart }), timeframe };
  const response = await api.get('/pickups', { params });
  return response.data;
};

// The week plan (claim_planner.py): every add, drop and IL move left this week; {supported: false, reason} off Yahoo daily points leagues.
// keep: players of mine a what-if plan may not drop.
export const getPlan = async (weekStart = null, timeframe = 'projected', afterPrevious = false, keep = []) => {
  const params = new URLSearchParams({ timeframe });
  if (weekStart) params.append('week_start', weekStart);
  if (afterPrevious) params.append('after', 'previous');
  keep.forEach(p => params.append('keep', p));
  const response = await api.get('/plan', { params });
  return response.data;
};

// What each swap of that week's plan does to my title chance (title_odds.py): {running} while it is priced.
export const getPlanOdds = async (weekStart = null, timeframe = 'projected') => {
  const params = { ...(weekStart && { week_start: weekStart }), timeframe };
  const response = await api.get('/plan-odds', { params });
  return response.data;
};

// Guillotine: the stage's remaining weeks and the chance my team is cut after it.
export const getStagePlan = async (timeframe = 'projected') => (await api.get('/stage-plan', { params: { timeframe } })).data;

// Trades (trade_board.py): the saved best offers, their statuses; refresh rebuilds (~10 min).
export const getTradeBoard = async () => (await api.get('/trade-board')).data;
export const refreshTradeBoard = async () => (await api.post('/trade-board/refresh')).data;
export const searchTradeBoard = async (player) => (await api.post('/trade-board/search', { player })).data;
export const setTradeOfferStatus = async (t, status) =>
  (await api.post('/trade-board/status', { key: t.key, status, partner: t.partner, give: t.give, get: t.get })).data;

// {add, drop}: what would be sent, and a token; {token, add, drop, bid}: send it (submit_pickup.py). It reads the site first and after.
export const submitPickup = async (body) => (await api.post('/submit-pickup', body, { timeout: 90000 })).data;

// Daily Leaders: date null = the server's default day; refresh asks for a refetch (floored at 2 min).
export const getDailyLeaders = async (date, refresh = false) => {
  const params = {};
  if (date) params.date = date;
  if (refresh) params.refresh = 1;
  return (await api.get('/daily-leaders', { params, timeout: 20000 })).data;   // a hung request must fail: Tonight waits for it
};

// view: 'per_game' (roster strength, schedule-free) or 'week' (this fantasy week's projection)
export const getTeamStandings = async (statType, healthyOnly, view = 'per_game') => {
  const response = await api.get('/team-standings', {
    params: {
      stat_type: statType,
      healthy_only: healthyOnly,
      view
    }
  });
  return response.data;
};

// Player card: game log + Projection / Preseason / Season / Last 10 / Last 5 in the league's categories.
export const getPlayerCard = async ({ id, name }) =>
  (await api.get('/player-card', { params: id ? { id } : { name } })).data;

// Start tab: does a crowded day exist (badge), and who to start on one (start_day.py).
export const getStartDayStatus = async () => (await api.get('/start-day/status')).data;
export const getStartDay = async (day = null) => (await api.get('/start-day', { params: day ? { day } : {} })).data;

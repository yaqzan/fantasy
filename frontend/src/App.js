import React, { useState, useEffect, useRef } from 'react';
import Players from './components/Players';
import Header from './components/Header';
import LineupOptimizer from './components/LineupOptimizer';
import Tonight from './components/Tonight';
import Standings from './components/Standings';
import Trades from './components/Trades';
import LeagueSettings from './components/LeagueSettings';
import DraftDay from './components/DraftDay';
import PullToSync from './components/PullToSync';
import { BottomNav, TopNav, BOTTOM_NAV_HEIGHT } from './components/AppNav';
import { boardLeads } from './dailyLeaders';
import onReturn from './onReturn';
import {
  getPlayers, getFantasyTeams, draftPlayer, undraftPlayer,
  getLeagues, activateLeague, getSelectedLeague, setSelectedLeague, errorMessage, getDraftDay, getStartDayStatus,
  getRosterVersion, syncRoster
} from './services/api';

// Five tabs on every screen (owner, 2026-12-08): [key, label, mode]. mode 'season' = hidden in draft mode, 'draft' =
// only in draft mode (and only with a draft plan). Each tab keeps its own view state per league (useLeagueViewState)
// and follows the league's capabilities, never its platform or id. Merged pages: Start and Live (Daily Leaders) live in
// Tonight (2026-12-09), Projections in Players, Team Standings + Teams in Standings, Weekly Pickups in Matchup. Trades is
// a tab in every league, built out only where the league has Trade Finder (owner, 2026-12-09).
const ALL_TABS = [
  ['draft', 'Draft', 'draft'], ['tonight', 'Tonight', 'season'], ['lineup', 'Matchup', 'season'],
  ['players', 'Players'], ['standings', 'Standings'], ['trades', 'Trades'],
];
// Start (start_day.py): a day with more healthy players than active slots puts "who to start" at the top of Tonight
// and lights its tab. Re-asked every 5 minutes: tip-off or an injury can end the conflict.
function useStartStatus(leagueId, synced) {
  const [status, setStatus] = useState(null);
  const [asked, setAsked] = useState(null);   // the league the status answers (or failed for): until then the tab is undecided
  useEffect(() => {
    setStatus(null); setAsked(null);
    if (!leagueId) return undefined;
    let cancelled = false;
    // a failed poll keeps the last answer: one tunnel blip must not take the tab away
    const load = () => getStartDayStatus().then(s => { if (!cancelled) { setStatus(s); setAsked(leagueId); } }).catch(() => { if (!cancelled) setAsked(leagueId); });
    load();
    const timer = setInterval(() => { if (!document.hidden) load(); }, 300000);
    return () => { cancelled = true; clearInterval(timer); };
  }, [leagueId]);
  useEffect(() => {   // a pull-down sync: the new roster may make or end a conflict
    if (!synced) return undefined;
    let cancelled = false;
    getStartDayStatus().then(s => { if (!cancelled) setStatus(s); }).catch(() => {});
    return () => { cancelled = true; };
  }, [synced]);
  return [status, asked === leagueId];
}

const PHONE = '(max-width: 639px)';   // below Tailwind's sm: the screens with the bottom bar
const LANDING_WAIT_MS = 5000;         // no lineup-conflict answer by then: open on Tonight

// The tab a fresh open lands on; null = not known yet (the loading screen stays up, so no tab is drawn and then swapped).
// Tonight, except on a phone outside game hours with no lineup conflict today: then Matchup (owner, 2026-12-26). A
// conflict or board window that can't be read is Tonight.
function landingTab({ draftMode, draftPlan, boardWindow, startKnown, startStatus }) {
  if (draftMode) return draftPlan ? 'draft' : 'players';
  if (!window.matchMedia(PHONE).matches || boardLeads(boardWindow) !== false) return 'tonight';
  if (!startKnown) return null;
  return startStatus && !startStatus.conflict ? 'lineup' : 'tonight';
}

function App() {
  const [players, setPlayers] = useState([]);
  const [fantasyTeams, setFantasyTeams] = useState([]);
  const [loading, setLoading] = useState(true);
  const [config, setConfig] = useState({});
  // null until landingTab decides, once per page load; /draft opens the Draft Day tab directly (Flask serves index.html
  // for every non-API path).
  const [activeTab, setActiveTabState] = useState(
    window.location.pathname.replace(/\/+$/, '') === '/draft' ? 'draft' : null);
  const setActiveTab = (tab) => {
    setActiveTabState(tab);
    const path = tab === 'draft' ? '/draft' : '/';
    if (window.location.pathname !== path) window.history.replaceState(null, '', path);
  };
  // A team's name tapped on Matchup: Standings opens with that roster. A tab picked from the bar starts it as usual.
  const [focusTeam, setFocusTeam] = useState(null);
  const openTeam = (abv) => { setFocusTeam(abv); setActiveTab('standings'); };
  const pickTab = (tab) => { setFocusTeam(null); setActiveTab(tab); };
  const [leaguesData, setLeaguesData] = useState({ leagues: [], category_catalog: [], defaults: null, point_stats: {}, default_points: {} });
  const [leagueId, setLeagueId] = useState(null);
  const [leagueModal, setLeagueModal] = useState(null); // 'create' | 'edit' | null
  const [loadError, setLoadError] = useState(null);

  const currentLeague = leaguesData.leagues.find(l => l.id === leagueId) || null;
  const caps = config.capabilities || {};

  // Draft mode shows only what matters for drafting. Off unless switched on with the header
  // toggle, which is remembered per league (localStorage). It exists only in draft season (owner, 2026-12-08:
  // player_stats.draft_window, 30 days before opening day to the day before): outside it the switches, the Draft tab and
  // the live draft reload are gone, whatever was stored.
  const [draftModeOverride, setDraftModeOverride] = useState({});
  const storedDraftMode = (() => {
    try { return leagueId ? localStorage.getItem(`fantasy.draftMode.${leagueId}`) : null; } catch (e) { return null; }
  })();
  const draftSeason = Boolean(config.draft_window?.open);
  const draftMode = draftSeason && (draftModeOverride[leagueId] ?? storedDraftMode ?? 'off') === 'on';
  const toggleDraftMode = () => {
    const next = draftMode ? 'off' : 'on';
    setDraftModeOverride(prev => ({ ...prev, [leagueId]: next }));
    try { localStorage.setItem(`fantasy.draftMode.${leagueId}`, next); } catch (e) { /* storage blocked */ }
  };
  const [draftPlanData, setDraftPlanData] = useState(null);
  useEffect(() => {
    setDraftPlanData(null);
    if (leagueId && draftSeason) getDraftDay().then(setDraftPlanData).catch(() => setDraftPlanData(null));
  }, [leagueId, draftSeason]);
  // Each league has its own Draft Day plan, or none (capability draft_plan).
  const draftPlan = draftMode && caps.draft_plan && draftPlanData?.league === leagueId ? draftPlanData : null;

  // A pull-down sync (PullToSync) reports twice: my roster, then the whole league. Matchup and Standings reload in place both
  // times; Tonight and Trades start over on the first only, so nothing blanks half a minute into reading.
  const [synced, setSynced] = useState(0);
  const [restarts, setRestarts] = useState(0);
  const shown = useRef({});   // {league, version}: my roster as the pages hold it
  const [startStatus, startKnown] = useStartStatus(leagueId, synced);
  const startToday = Boolean(startStatus?.supported && startStatus.conflict);
  const TABS = ALL_TABS.filter(([key, , mode]) => (mode === 'season' ? !draftMode : mode === 'draft' ? draftMode && caps.draft_plan : true));
  const dots = { tonight: startToday };
  useEffect(() => {
    if (!loading && activeTab && !TABS.some(([key]) => key === activeTab)) setActiveTab(draftMode && caps.draft_plan ? 'draft' : 'players');
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draftMode, caps.draft_plan, loading]);

  const landing = !loading && activeTab === null && Boolean(currentLeague && config.league);
  useEffect(() => {
    if (!landing) return;
    const tab = landingTab({ draftMode, draftPlan: caps.draft_plan, boardWindow: config.board_window, startKnown, startStatus });
    if (tab) setActiveTab(tab);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [landing, startKnown, startStatus]);
  useEffect(() => {
    if (!landing) return undefined;
    const timer = setTimeout(() => setActiveTab('tonight'), LANDING_WAIT_MS);
    return () => clearTimeout(timer);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [landing]);

  useEffect(() => {
    loadLeagues();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Leagues first: the stored pick if it still exists, else the backend's active league.
  const loadLeagues = async (preferredId = null) => {
    try {
      // The stored league is nearly always the pick: ask for its data now instead of after the league list.
      const stored = preferredId ? null : getSelectedLeague();
      const early = stored ? fetchData() : null;
      early?.catch(() => {});   // reported by loadData when the pick stands
      const data = await getLeagues();
      setLeaguesData(data);
      const ids = data.leagues.map(l => l.id);
      const pick = [preferredId, getSelectedLeague(), data.active].find(id => id && ids.includes(id)) || null;
      setSelectedLeague(pick);
      setLeagueId(pick);
      if (pick) {
        await loadData(true, pick === stored ? early : null);
      } else {
        setLoading(false);
      }
    } catch (error) {
      setLoadError(errorMessage(error));
      setLoading(false);
    }
  };

  const switchLeague = async (id) => {
    setSelectedLeague(id);
    setLeagueId(id);
    setPlayers([]);
    setFantasyTeams([]);
    setFocusTeam(null);
    activateLeague(id).catch(() => {}); // CLI scripts follow the league last picked here
    await loadData();
  };

  const fetchData = () => Promise.all([getPlayers(), getFantasyTeams()]);

  const loadData = async (showLoading = true, started = null) => {
    const id = getSelectedLeague();
    try {
      if (showLoading) setLoading(true);
      setLoadError(null);
      const [playersData, teamsData] = await (started || fetchData());
      if (getSelectedLeague() !== id) return;   // the league was switched meanwhile: its own load fills the page
      setPlayers(playersData.players || []);
      setFantasyTeams(teamsData.teams || []);
      setConfig(playersData.config || {});
      if (shown.current.league !== id) shown.current = { league: id, version: getRosterVersion(id) };
    } catch (error) {
      console.error('Error loading data:', error);
      if (getSelectedLeague() !== id) return;
      shown.current = { league: id, version: null };   // still the old page: coming back to the app loads it again
      setLoadError(errorMessage(error));
    } finally {
      if (showLoading) setLoading(false);
    }
  };

  const handleLeagueSaved = async (id) => {
    setLeagueModal(null);
    setLoading(true);
    await loadLeagues(id);
  };

  const handleLeagueDeleted = async () => {
    setLeagueModal(null);
    setSelectedLeague(null);
    setLoading(true);
    await loadLeagues();
  };

  const refreshData = () => loadData(false);
  const refreshAfter = (action) => async (...args) => {
    try {
      await action(...args);
      await refreshData();
    } catch (error) {
      console.error(error);
      setLoadError(errorMessage(error));
    }
  };

  // Live draft: picks also arrive from outside the page (pull_fantrax.py / pull_yahoo.py draft --watch), so
  // reload the board: every minute in an auction, every 15 s in a snake (60-second picks; the Yahoo sync polls
  // every 20 s; a reload is ~0.3 s). Runs in draft mode, or in draft season when the league has a draft plan (Draft mode
  // off on a phone otherwise showed stale picks). Prices, values and position fit recompute from the fresh rosters.
  const liveDraft = draftMode || (draftSeason && Boolean(caps.draft_plan));
  useEffect(() => {
    if (!liveDraft || !leagueId) return undefined;
    const timer = setInterval(() => { if (!document.hidden) loadData(false); }, caps.auction ? 60000 : 15000);
    return () => clearInterval(timer);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [liveDraft, leagueId, caps.auction]);

  const handleSynced = (whole, version) => {
    if (!whole) { shown.current.version = version; setRestarts(n => n + 1); }
    loadData(false);
    setSynced(n => n + 1);
  };

  // Coming back to the app checks my roster on Yahoo / Fantrax (owner, 2026-12-26: a pickup made there showed only after a
  // reload). Nothing on the page moves unless it changed. Not in a draft: it would take hand-entered players off my board.
  useEffect(() => {
    if (!leagueId || liveDraft) return undefined;
    let gone = false, asking = false;
    const off = onReturn(async () => {
      if (asking || getSelectedLeague() !== leagueId) return;   // another tab switched the league: requests follow that one
      asking = true;
      let answer = null;
      for (let i = 0; i < 3 && !answer && !gone; i++) {
        if (i) await new Promise(r => setTimeout(r, 3000));   // a waking phone's connection
        if (gone || getSelectedLeague() !== leagueId) break;
        answer = await syncRoster(leagueId);
      }
      asking = false;
      if (!gone && answer && shown.current.league === leagueId && answer.version !== shown.current.version) handleSynced(false, answer.version);
    });
    return () => { gone = true; off(); };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [leagueId, liveDraft]);

  if (loading || landing) {
    return (
      <div className="min-h-screen bg-gray-900 flex items-center justify-center">
        <div className="text-center">
          <div className="animate-spin rounded-full h-32 w-32 border-b-2 border-nba-orange mx-auto"></div>
          <p className="mt-4 text-xl text-gray-300">Loading NBA Fantasy Data...</p>
        </div>
      </div>
    );
  }

  const leagueModalView = leagueModal && leaguesData.defaults && (
    <LeagueSettings
      mode={leagueModal}
      league={currentLeague}
      leagues={leaguesData.leagues}
      catalog={leaguesData.category_catalog}
      defaults={leaguesData.defaults}
      rules={leaguesData.rules}
      pointStats={leaguesData.point_stats}
      defaultPoints={leaguesData.default_points}
      teams={leagueModal === 'edit' ? fantasyTeams : []}
      onClose={() => setLeagueModal(null)}
      onSaved={handleLeagueSaved}
      onDeleted={handleLeagueDeleted}
    />
  );

  // League settings open only on this PC; the public site shows no way in (owner, 2026-12-21).
  const editLeague = ['127.0.0.1', 'localhost'].includes(window.location.hostname) ? () => setLeagueModal('edit') : null;

  const header = (
    <Header
      leagues={leaguesData.leagues}
      currentLeague={currentLeague}
      onSwitchLeague={switchLeague}
      onEditLeague={editLeague}
      draftMode={draftMode}
      onToggleDraftMode={draftSeason ? toggleDraftMode : null}
    />
  );

  if (!currentLeague || !config.league) {
    return (
      <div className="min-h-screen bg-gray-900">
        {header}
        <main className="max-w-xl mx-auto px-4 py-16 text-center">
          {loadError ? (
            <p className="text-red-400">{loadError}</p>
          ) : (
            <>
              <h2 className="text-2xl font-semibold text-white mb-3">No league yet</h2>
              <p className="text-gray-400 mb-6">Create a league with its scoring categories, roster rules and schedule, then add its teams.</p>
              <button onClick={() => setLeagueModal('create')} className="btn-primary">Create your first league</button>
            </>
          )}
        </main>
        {leagueModalView}
      </div>
    );
  }

  // Phones: the bottom bar covers the last BOTTOM_NAV_HEIGHT of the screen, so the page ends above it; --nav-h tells
  // full-height boxes (DraftBoard) how much to leave.
  const navPad = `calc(${BOTTOM_NAV_HEIGHT} + env(safe-area-inset-bottom))`;
  return (
    <div className="min-h-screen bg-gray-900 [--nav-h:var(--nav-phone)] sm:[--nav-h:0px]"
         style={{ '--nav-phone': navPad, paddingLeft: 'env(safe-area-inset-left)', paddingRight: 'env(safe-area-inset-right)' }}>
      {header}
      {leagueModalView}
      <PullToSync key={`pull ${leagueId}`} onSynced={handleSynced} />
      <main key={leagueId} className="max-w-full mx-auto px-2 sm:px-4 lg:px-6 pt-2 sm:pt-1 pb-[calc(var(--nav-h)+0.75rem)] sm:pb-4">
        {loadError && (
          <div className="mb-4 p-3 rounded bg-red-900/40 border border-red-700 text-red-200 text-sm">{loadError}</div>
        )}
        <TopNav tabs={TABS} active={activeTab} onSelect={pickTab} dot={dots} right={draftSeason &&
          <button
            onClick={toggleDraftMode}
            title="Draft mode shows only what matters for the draft: no in-season tabs or columns. Only in draft season: 30 days before opening day to the day before."
            className={`mb-1 px-3 py-1 rounded-full text-xs font-medium border whitespace-nowrap flex-shrink-0 ${
              draftMode ? 'bg-nba-orange text-onaccent border-nba-orange' : 'text-gray-400 border-gray-600 hover:text-gray-200'
            }`}
          >
            Draft mode {draftMode ? 'on' : 'off'}
          </button>
        } />

        {activeTab === 'tonight' && <Tonight key={restarts} players={players} config={config} startStatus={startToday ? startStatus : null} />}
        {activeTab === 'lineup' && <LineupOptimizer config={config} onEditLeague={editLeague} synced={synced} onTeam={openTeam} />}
        {activeTab === 'players' && (
          <Players
            players={players}
            fantasyTeams={fantasyTeams}
            config={config}
            draftMode={draftMode}
            draftPlan={draftPlan}
            onDraftPlayer={refreshAfter(draftPlayer)}
            onUndraftPlayer={refreshAfter(undraftPlayer)}
          />
        )}
        {activeTab === 'standings' && <Standings config={config} teams={fantasyTeams} onTeamUpdate={refreshData} refreshTrigger={`${players.length}-${synced}`} focus={focusTeam} />}
        {activeTab === 'trades' && <Trades key={restarts} config={config} />}
        {activeTab === 'draft' && TABS.some(([key]) => key === 'draft') && <DraftDay />}
      </main>
      <BottomNav tabs={TABS} active={activeTab} onSelect={pickTab} dot={dots} />
    </div>
  );
}

export default App;

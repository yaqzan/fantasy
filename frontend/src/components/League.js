import React, { useEffect, useState } from 'react';
import { getTeamStandings, getTeamRosters, undraftPlayer, errorMessage } from '../services/api';
import useLeagueViewState, { statOptions, validStat } from '../useLeagueViewState';
import { selectClass, shortDate } from '../weeks';
import { PlayerName } from './PlayerCard';
import Segmented from './Segmented';
import TeamEditModal from './TeamEditModal';
import TradeFinder from './TradeFinder';
import TradeBoard from './TradeBoard';

// League (owner, 2026-12-08: Team Standings, the Fantasy Teams panel / phone Teams tab and Trade Finder as one tab).
// Standings: every team ranked by roster strength (a power ranking, not the real standings), its category ranks as
// filled chips in the row (green near the top, red near the bottom, grey mid-pack), and a tap on the row opens that
// team's roster in place. Tap a category header to rank by it. Trades: Trade Finder, where the league has it.

// A rank as a chip tone, by where it sits in the league: same green/red/grey family as the Matchup chips.
const rankTone = (rank, n) => {
  const s = n > 1 ? (n - rank) / (n - 1) : 0.5;
  return s >= 0.8 ? 'bg-green-900/70 text-green-300' : s >= 0.6 ? 'bg-green-900/40 text-green-400'
    : s > 0.4 ? 'bg-gray-600/60 text-gray-300' : s > 0.2 ? 'bg-red-900/40 text-red-400' : 'bg-red-900/70 text-red-300';
};
// A player's OVR (50 = an average drafted player).
const ovrTone = (z) => (z >= 75 ? 'text-green-400' : z >= 60 ? 'text-green-600' : z && z <= 25 ? 'text-red-400' : z && z <= 40 ? 'text-red-600' : 'text-gray-400');

const formatValue = (value, meta, category) => {
  if (value === null || value === undefined) return '-';
  if (meta?.percent) return (value * 100).toFixed(1);
  if (category === 'PLUS_MINUS') return `${value > 0 ? '+' : ''}${value.toFixed(1)}`;
  if (category === 'TECH' || category === 'WIN%') return value.toFixed(2);
  return value.toFixed(1);
};

const Roster = ({ roster, rosterSize, hasSlots, onEdit, onRemove }) => {
  const players = roster?.players || [];
  return (
    <div className="sticky left-0 w-[calc(100vw-1rem)] sm:w-auto sm:max-w-[calc(100vw-3rem)] px-3 py-2.5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-gray-400 mb-2">
        {roster && <span title="The starters' average OVR (50 = an average drafted player)">Starters OVR <span className="font-semibold text-gray-200">{roster.score}</span></span>}
        <span className={players.length > rosterSize ? 'text-red-400' : ''} title={`Roster spots used (the league has ${rosterSize})`}>{players.length}/{rosterSize} players</span>
        {hasSlots && roster?.open_slots?.length > 0 && <span className="text-red-400" title="Starting slots no healthy player on this roster can fill">no {roster.open_slots.join(' ')}</span>}
        <button onClick={onEdit} className="ml-auto px-2 py-0.5 rounded border border-gray-600 text-gray-300 hover:text-white hover:border-gray-400">Edit team</button>
      </div>
      {!roster ? <div className="text-xs text-gray-500">Loading roster...</div> : players.length === 0 ? <div className="text-xs text-gray-500">Empty roster.</div> : (
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-x-6 gap-y-1">
          {players.map(p => (
            <div key={p.player_name} className="group flex items-center gap-2 text-sm min-w-0">
              <span className={`w-7 shrink-0 text-right tabular-nums font-semibold ${ovrTone(p.z_score)}`}>{p.z_score || '-'}</span>
              {hasSlots && <span className="w-8 shrink-0 text-[10px] text-gray-500" title="Starting slot">{p.slot || 'BN'}</span>}
              <PlayerName name={p.player_name} className="truncate text-gray-200" />
              {p.is_injured && <span className="shrink-0 px-1 rounded-full text-[10px] font-semibold bg-red-600 text-white">O</span>}
              <button onClick={() => onRemove(p.player_name)} title="Take him off this roster"
                      className="ml-auto shrink-0 px-1 text-gray-500 hover:text-red-400 opacity-0 group-hover:opacity-100 [@media(hover:none)]:opacity-50">
                &times;
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

const League = ({ config, teams, onTeamUpdate, refreshTrigger }) => {
  const caps = config?.capabilities || {};
  const points = caps.scoring === 'points';
  const hasSlots = Boolean(caps.positions?.length);
  const rosterSize = config?.league?.settings?.roster?.size || 13;
  const sections = [['standings', 'Standings'], ...(caps.trade_finder ? [['offers', 'Offers'], ['trades', 'Trades']] : [])];
  const [view, setViewState] = useLeagueViewState(config?.league?.id, 'standings', {
    statType: config?.default_stat_type || 'projected', healthy: true, view: 'per_game', section: 'standings',
  }, validStat(config));
  const section = sections.some(([k]) => k === view.section) ? view.section : 'standings';
  const [standings, setStandings] = useState(null);
  const [rosters, setRosters] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState(() => new Set(teams.filter(t => t.abbreviation === config?.MY_TEAM_ABV).map(t => t.id)));
  const [sortKey, setSortKey] = useState(null);   // a category to rank by; null = overall
  const [editing, setEditing] = useState(undefined);   // undefined = closed, null = new team, else the team

  // The team list is re-created on every App reload (every 15 s in a league with a draft plan): key the fetches on
  // what can change the numbers (who, eliminated, rosters), not on the array.
  const teamKey = teams.map(t => `${t.id}:${t.eliminated_stage || ''}`).join(',');
  useEffect(() => {
    if (section !== 'standings') return undefined;
    let cancelled = false;
    setLoading(true); setError(null);
    getTeamStandings(view.statType, view.healthy, view.view)
      .then(d => { if (!cancelled) setStandings(d); })
      .catch(e => { if (!cancelled) setError(errorMessage(e)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [section, view.statType, view.healthy, view.view, teamKey, refreshTrigger]);
  useEffect(() => {
    if (!teams.length) return undefined;
    let cancelled = false;
    getTeamRosters().then(d => { if (!cancelled) setRosters(d.teams || {}); }).catch(e => console.error('Error loading rosters:', e));
    return () => { cancelled = true; };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [teamKey, refreshTrigger]);

  const toggle = (id) => setOpen(prev => { const next = new Set(prev); next.has(id) ? next.delete(id) : next.add(id); return next; });
  const remove = async (name, team) => {
    if (!window.confirm(`Take ${name} off ${team.name}? He becomes a free agent here (the next platform sync puts him back if he is still on that roster).`)) return;
    try { await undraftPlayer(name); onTeamUpdate(); } catch (e) { alert(`Error: ${errorMessage(e)}`); }
  };

  const switcher = sections.length > 1 && (
    <Segmented options={sections} value={section} onChange={(s) => setViewState({ section: s })} />
  );
  if (section === 'trades') {
    return (
      <div className="py-2">
        <div className="mb-3">{switcher}</div>
        <TradeFinder config={config} />
      </div>
    );
  }
  if (section === 'offers') {
    return (
      <div className="py-2">
        <div className="mb-3">{switcher}</div>
        <TradeBoard />
      </div>
    );
  }

  const data = standings;
  const categories = data?.categories || [];
  const metaOf = Object.fromEntries((data?.category_meta || []).map(m => [m.key, m]));
  const n = data?.teams?.length || 0;
  const ranked = data?.teams || [];
  const rows = sortKey ? [...ranked].sort((a, b) => a.category_rankings[sortKey] - b.category_rankings[sortKey]) : ranked;
  const listed = new Set(ranked.map(r => r.team.id));
  const out = teams.filter(t => !listed.has(t.id));   // eliminated (guillotine) teams: left out of the ranking
  const stage = data?.stage;
  const choppedFrom = !sortKey && stage?.stage && stage.eliminated ? n - stage.eliminated : Infinity;
  const playoffTeams = !sortKey ? data?.playoffs?.teams || 0 : 0;
  const mine = (t) => t.abbreviation === config?.MY_TEAM_ABV;
  const cols = categories.length + 1;

  const teamCell = (t, rank, sub, extra = '') => (
    <td className={`sticky left-0 z-[1] px-2 py-1.5 w-[10.5rem] min-w-[10.5rem] max-w-[10.5rem] sm:w-60 sm:min-w-[15rem] sm:max-w-[15rem] ${mine(t) ? 'bg-row-mine' : 'bg-gray-800'} ${extra}`}>
      <div className="flex items-center gap-2 min-w-0">
        {rank != null
          ? <span className={`shrink-0 w-6 h-6 rounded-full flex items-center justify-center text-xs font-bold ${rankTone(rank, n)}`}>{rank}</span>
          : <span className="shrink-0 w-6 h-6 rounded-full flex items-center justify-center text-[9px] font-bold bg-red-900/70 text-red-300">OUT</span>}
        <div className="min-w-0">
          <div className={`truncate text-sm font-medium ${mine(t) ? 'text-mine' : 'text-white'}`}>{t.name || t.abbreviation}</div>
          <div className="truncate text-[11px] text-gray-500">{sub}</div>
        </div>
        <svg className={`ml-auto shrink-0 w-3.5 h-3.5 text-gray-500 transition-transform ${open.has(t.id) ? 'rotate-90' : ''}`} fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
        </svg>
      </div>
    </td>
  );
  const subLine = (t, r) => [
    t.owner_name && t.owner_name !== t.name ? t.owner_name : null,
    rosters?.[t.id] ? `OVR ${rosters[t.id].score}` : null,
    r && !points ? `rank sum ${r.total_rank_sum}` : null,
    view.view === 'week' && r ? `${r.games} games` : null,
  ].filter(Boolean).join(' · ');
  const rosterRow = (t) => open.has(t.id) && (
    <tr key={`${t.id}-roster`} className="bg-gray-900/40">
      <td colSpan={cols} className="p-0">
        <Roster roster={rosters?.[t.id]} rosterSize={rosterSize} hasSlots={hasSlots}
                onEdit={() => setEditing(t)} onRemove={(name) => remove(name, t)} />
      </td>
    </tr>
  );

  return (
    <div className="py-2">
      <div className="flex flex-wrap items-center gap-2 sm:gap-3 mb-2">
        {switcher}
        <Segmented options={[['per_game', 'Per game'], ['week', 'This week']]} value={view.view} onChange={(v) => setViewState({ view: v })} />
        <select value={view.statType} onChange={(e) => setViewState({ statType: e.target.value })} className={`${selectClass} max-w-[12rem]`}>
          {statOptions(config).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
        <label className="flex items-center" title="Leave injured players out of each team's lineup">
          <input type="checkbox" checked={view.healthy} onChange={(e) => setViewState({ healthy: e.target.checked })}
                 className="h-4 w-4 text-nba-orange focus:ring-nba-orange border-gray-600 rounded bg-gray-700" />
          <span className="ml-2 text-sm text-gray-300">Healthy</span>
        </label>
      </div>
      {data && (
        <p className="text-[11px] text-gray-500 mb-2">
          {view.view === 'week'
            ? `Projected for ${shortDate(data.week_start)} to ${shortDate(data.week_end)}, games teams actually play${config?.league?.settings?.roster?.daily_lineups ? `, each day's best ${data.active_slots} (bench fills empty days)` : ', starters only'}.`
            : `One game of each team's best ${data.active_slots}.`}
          {' '}{points ? 'Ranked by fantasy points.' : 'Ranked by the sum of category ranks.'} Roster strength, not the real standings.
          {playoffTeams > 0 && <> Top {playoffTeams} make the playoffs{data.playoffs.first_week ? ` (week ${data.playoffs.first_week} on)` : ''} (<span className="text-green-400">green line</span>).</>}
          {stage?.stage && (stage.eliminated
            ? !sortKey && <> Stage {stage.stage} of {stage.stages} (weeks {stage.first_week}-{stage.last_week}) cuts the bottom {stage.eliminated} by stage record (<span className="text-red-400">red</span>, if it went by this ranking).</>
            : <> Stage {stage.stage} of {stage.stages}: the final.</>)}
        </p>
      )}
      {error && <div className="mb-2 p-3 rounded bg-red-900/40 border border-red-700 text-red-200 text-sm">{error}</div>}
      {!data && !loading && !error && <div className="py-8 text-center text-gray-400">No standings yet.</div>}
      {!data && loading && <div className="py-8 flex justify-center"><div className="animate-spin rounded-full h-8 w-8 border-b-2 border-nba-orange" /></div>}
      {data && (
        <div className={`overflow-x-auto thin-scrollbar bg-gray-800 rounded-lg shadow-xl ${loading ? 'opacity-60' : ''}`}>
          <table className="min-w-full">
            <thead>
              <tr className="border-b border-gray-700">
                <th className="sticky left-0 z-[2] bg-gray-800 px-2 py-2 text-left text-[11px] font-semibold uppercase tracking-wide text-gray-400">
                  {sortKey ? <button onClick={() => setSortKey(null)} className="text-nba-orange">Overall &larr;</button> : 'Team'}
                </th>
                {categories.map(c => (
                  <th key={c} className="px-1 py-2 text-center">
                    <button onClick={() => setSortKey(sortKey === c ? null : c)} title={`Rank by ${data.category_names?.[c] || c}`}
                            className={`text-[11px] font-semibold uppercase tracking-wide whitespace-nowrap ${sortKey === c ? 'text-nba-orange' : 'text-gray-400 hover:text-gray-200'}`}>
                      {data.category_names?.[c] || c}
                    </button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-700/70">
              {rows.map((r, i) => {
                const t = r.team;
                const chopped = i >= choppedFrom;
                return (
                  <React.Fragment key={t.id}>
                    <tr onClick={() => toggle(t.id)}
                        className={`cursor-pointer hover:bg-gray-700/40 ${mine(t) ? 'bg-row-mine' : ''} ${chopped ? 'bg-red-900/20' : ''} ${i === playoffTeams - 1 ? 'border-b-2 border-b-green-500' : ''}`}>
                      {teamCell(t, sortKey ? r.category_rankings[sortKey] : i + 1, subLine(t, r), chopped ? 'border-l-4 border-red-500' : '')}
                      {categories.map(c => {
                        const rank = r.category_rankings[c];
                        return (
                          <td key={c} className="px-1 py-1.5 text-center">
                            <div className={`inline-flex flex-col items-center min-w-[3rem] rounded px-1.5 py-0.5 ${rankTone(rank, n)} ${sortKey && sortKey !== c ? 'opacity-60' : ''}`}
                                 title={`${data.category_names?.[c] || c}: rank ${rank} of ${n}`}>
                              <span className="text-xs sm:text-sm font-semibold tabular-nums leading-tight">
                                {formatValue(r.category_totals[c], metaOf[c], c)}{metaOf[c]?.percent ? '%' : ''}
                              </span>
                              <span className="text-[10px] opacity-75 leading-none tabular-nums">{rank}</span>
                            </div>
                          </td>
                        );
                      })}
                    </tr>
                    {rosterRow(t)}
                  </React.Fragment>
                );
              })}
              {out.map(t => (
                <React.Fragment key={t.id}>
                  <tr onClick={() => toggle(t.id)} className="cursor-pointer opacity-50 hover:opacity-80">
                    {teamCell(t, null, t.eliminated_stage ? `Out after stage ${t.eliminated_stage}` : 'Not ranked')}
                    <td colSpan={categories.length} />
                  </tr>
                  {rosterRow(t)}
                </React.Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="mt-2 flex justify-end">
        <button onClick={() => setEditing(null)} className="text-xs text-gray-500 hover:text-gray-300" title="Teams come from the platform syncs; add one by hand only if a sync can't">+ Add team</button>
      </div>
      {editing !== undefined && (
        <TeamEditModal team={editing} playerCount={editing ? (rosters?.[editing.id]?.players || []).length : 0}
                       guillotine={Boolean(caps.guillotine)} onClose={() => setEditing(undefined)}
                       onSaved={() => { setEditing(undefined); onTeamUpdate(); }} />
      )}
    </div>
  );
};

export default League;

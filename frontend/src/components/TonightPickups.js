import React from 'react';
import useLeagueViewState from '../useLeagueViewState';
import { PlayerName } from './PlayerCard';
import OwnerChip from './OwnerChip';
import { DayPill } from './WaiverChip';
import { TOOLBAR, SWITCH, FilterChip, ChipGap } from './Toolbar';
import { nbaAbbr } from './DailyLeaders';

// Tonight: who plays well tonight, built for a phone. Every player whose team has a posted NBA lineup carries a
// `rotation` payload (nba_rotation.py + role_minutes.py; app._rotation_json): his chance to play (p), minutes if he plays
// (mif: the week minutes clock + the role change, the optimizer's minutes) against his usual (base), mif against what
// his projection carries (opp), and in points leagues the expected FPTS if he
// plays (fpts) and the gain over his projection (gain), plus a one-line reason (why: "Duren out (back ~Nov 9): +8 min").
// `surge` (role_minutes.surges, any player): last 3 games' minutes vs his earlier games, the cause and how much usually holds.
// Surge players whose team plays tonight but whose lineup sheet is not out (a bench player before the full sheet posts)
// get a second list below, "Lineup not posted yet": no minutes or FPTS yet, ranked by the size of the jump.
// Ranked by FPTS if he plays (points) or by the minutes change (categories). Unconfirmed lineup = row dimmed + dashed "Unconfirmed" stamp.
const checkboxClass = 'h-4 w-4 text-nba-orange focus:ring-nba-orange border-gray-600 rounded bg-gray-700';
const LIMIT = 60;
const PILL = 'px-1.5 py-px rounded-full text-[10px] font-semibold whitespace-nowrap';
const sign = (n, d = 1) => `${n > 0 ? '+' : ''}${n.toFixed(d)}`;

// A player on waivers can't be added tonight: dimmed like Player Rankings, with a day pill. A bid placed tonight is what
// lands the day he clears, so the ones clearing today or tomorrow also get the yellow left trim (bid now).
// `waiver_until` is the day he clears (YYYY-MM-DD).
const bidTonight = (p) => p.waiver_until && new Date(`${p.waiver_until}T12:00`) - new Date().setHours(12, 0, 0, 0) <= 864e5;
const waiverRow = (p) => (bidTonight(p) ? 'border-l-4 border-yellow-500' : '');
const dimFor = (p, taken, confirmed) => (p.waiver_until ? 'opacity-40' : taken ? 'opacity-50' : confirmed ? '' : 'opacity-70');

// `scoreboard`: tonight's tiles (Tonight.js), placed as the live board places them: in the toolbar (`inline`, 8 games or
// fewer) or on their own row under it until 1800px. `game`: the tapped tile, only its players.
const TonightPickups = ({ players, config, scoreboard, inline, game, onClear }) => {
  const points = config.capabilities?.scoring === 'points';
  const [view, setView] = useLeagueViewState(config.league?.id, 'tonight', { freeOnly: true, likely: true, sort: points ? 'expected' : 'minutes' });
  const mineAbv = config.MY_TEAM_ABV;
  const rows = players.filter(p => p.rotation && !p.rotation.inactive && !p.is_injured);
  const asOf = config.rotation_as_of?.slice(11, 16);
  const key = (p) => (view.sort === 'minutes' || !points ? p.rotation.opp
    : view.sort === 'gain' ? p.rotation.gain
      : p.rotation.fpts);
  const inGame = (p) => !game || game.teams.some(t => nbaAbbr(t.abbr) === nbaAbbr(p.team_abv));
  const free = (p) => inGame(p) && (!view.freeOnly || (!p.drafted && p.fantasy_team?.abbreviation !== mineAbv));
  const waiting = players
    .filter(p => !p.rotation && p.surge && p.plays_today && !p.is_injured && free(p))
    .sort((a, b) => b.surge.min - a.surge.min);
  const shown = rows
    .filter(free)
    .filter(p => !view.likely || p.rotation.p >= 0.8)
    .filter(p => key(p) != null)
    .sort((a, b) => key(b) - key(a))
    .slice(0, LIMIT);

  const sortSelect = (className) => (
    <select value={view.sort} onChange={(e) => setView({ sort: e.target.value })}
            className={`px-2 py-1 bg-gray-700 border border-gray-600 rounded-md text-white text-sm ${className}`}>
      <option value="expected">Sort: FPTS</option>
      <option value="gain">Sort: FPTS gain</option>
      <option value="minutes">Sort: minutes gain</option>
    </select>
  );
  const posted = rows.length ? `${rows.length} players on teams with a posted lineup${asOf ? `, as of ${asOf}` : ''}`
    : 'No lineups posted yet. The NBA publishes them a few hours before tip-off; this fills in on its own.';

  return (
    <div>
      {/* Desktop: the shared toolbar row (Toolbar.js). Phones: the checkboxes below. */}
      <div className={`hidden ${TOOLBAR} sm:min-h-[60px] sm:mb-1.5`}>
        <div className="flex flex-col justify-center w-56 shrink-0 h-[42px]" title={posted}>
          <h3 className="text-xs uppercase tracking-wide text-gray-400">Pickups tonight</h3>
          <span className="text-[11px] text-gray-500 truncate">
            {rows.length ? `${rows.length} with a posted lineup${asOf ? `, ${asOf}` : ''}` : 'No lineups posted yet'}
          </span>
        </div>
        <FilterChip on={view.freeOnly} onClick={() => setView({ freeOnly: !view.freeOnly })} title="Hide players on any roster">Available</FilterChip>
        <ChipGap />
        {points ? sortSelect(`${SWITCH} shrink-0`) : <span className={`shrink-0 ${SWITCH}`} aria-hidden="true" />}
        <FilterChip on={view.likely} onClick={() => setView({ likely: !view.likely })} title="At least an 80% chance of playing tonight">Likely to play</FilterChip>
        {scoreboard && <div className={`hidden ${inline ? 'sm:flex' : 'min-[1800px]:flex'} flex-1 min-w-[9rem]`}>{scoreboard}</div>}
        {game && <button onClick={onClear} className="ml-auto text-xs text-nba-orange px-1">Clear</button>}
      </div>
      {scoreboard && !inline && <div className="hidden sm:block min-[1800px]:hidden mb-1.5">{scoreboard}</div>}
      <div className="space-y-3 sm:space-y-0">
        <div className="flex sm:hidden flex-wrap items-center gap-x-4 gap-y-2">
          <label className="flex items-center" title="Hide players on any roster">
            <input type="checkbox" checked={view.freeOnly} onChange={(e) => setView({ freeOnly: e.target.checked })} className={checkboxClass} />
            <span className="ml-2 text-sm text-gray-300">Free agents</span>
          </label>
          <label className="flex items-center" title="At least an 80% chance of playing tonight">
            <input type="checkbox" checked={view.likely} onChange={(e) => setView({ likely: e.target.checked })} className={checkboxClass} />
            <span className="ml-2 text-sm text-gray-300">Likely to play</span>
          </label>
          {points && sortSelect('')}
          {game && <button onClick={onClear} className="px-1.5 py-1 rounded-full border border-gray-600 text-xs font-medium text-gray-300">Clear</button>}
        </div>
        <div className="sm:hidden text-[11px] text-gray-500">{posted}</div>
        <div className="bg-gray-800 rounded-lg shadow-xl divide-y divide-gray-700 max-w-3xl">
          {shown.map(p => {
            const r = p.rotation;
            const mine = p.fantasy_team?.abbreviation === mineAbv;
            const taken = p.fantasy_team?.abbreviation && !mine;
            const gain = points ? r.gain : null;
            return (
              <div key={p.name} className={`px-3 py-2 flex items-start gap-3 ${mine ? 'bg-row-mine' : ''} ${dimFor(p, taken, r.confirmed)} ${waiverRow(p)}`}>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5 min-w-0 flex-wrap">
                    <PlayerName id={p.id} name={p.name} className={`font-medium ${mine ? 'text-mine' : 'text-white'}`} />
                    <span className="text-[11px] text-gray-400">{p.positions?.length ? p.positions.join('/') : p.position} · {p.team_abv}</span>
                    {r.starter && <span className="px-1.5 py-px rounded-full text-[10px] font-semibold text-white bg-emerald-700">{r.promoted ? 'Starting' : 'Starter'}</span>}
                    {p.injury_status && p.injury_status !== 'NA' && <span className={`${PILL} text-white bg-amber-600`}>{p.injury_status}</span>}
                    {r.p < 1 && <span className={`${PILL} text-white bg-gray-600`}>{Math.round(r.p * 100)}% to play</span>}
                    {!r.confirmed && <span className={`${PILL} text-gray-300 border border-dashed border-gray-500`}>Unconfirmed</span>}
                    {taken && <OwnerChip person={p.fantasy_team.owner_name} team={p.fantasy_team.name} />}
                    {p.waiver_until && <DayPill day={p.waiver_until} />}
                  </div>
                  {r.why && r.opp >= 0.5 && <div className="text-xs text-emerald-400/90 mt-0.5">{r.why}</div>}
                  <div className="text-[11px] text-gray-500 mt-0.5">
                    Projected {r.mif} min
                    {p.surge && <> · <span className={p.surge.kind === 'back' ? 'text-gray-300' : 'text-green-400'}>{p.surge.recent}m last 3 ({sign(p.surge.min)})</span></>}
                  </div>
                </div>
                <div className="text-right shrink-0 tabular-nums">
                  {points && r.fpts != null ? (
                    <>
                      <div className="text-lg font-semibold text-gray-100 leading-tight">{r.fpts.toFixed(1)}</div>
                      <div className={`text-xs ${gain >= 2 ? 'text-green-400 font-semibold' : gain <= -2 ? 'text-red-400' : 'text-gray-400'}`}>{gain == null ? '' : `${sign(gain)} FPTS`}</div>
                    </>
                  ) : (
                    <div className={`text-lg font-semibold leading-tight ${r.opp >= 2 ? 'text-green-400' : r.opp <= -2 ? 'text-red-400' : 'text-gray-200'}`}>{sign(r.opp)}m</div>
                  )}
                  {points && <div className="text-[11px] text-gray-500">{sign(r.opp)} min</div>}
                </div>
              </div>
            );
          })}
          {waiting.length > 0 && (
            <>
              <div className="px-3 py-2 text-[11px] text-gray-500">Lineup not posted yet, but his minutes are up lately</div>
              {waiting.map(p => {
                const mine = p.fantasy_team?.abbreviation === mineAbv;
                const taken = p.fantasy_team?.abbreviation && !mine;
                return (
                  <div key={p.name} className={`px-3 py-2 ${mine ? 'bg-row-mine' : ''} ${dimFor(p, taken, false)} ${waiverRow(p)}`}>
                    <div className="flex items-center gap-1.5 min-w-0 flex-wrap">
                      <PlayerName id={p.id} name={p.name} className={`font-medium ${mine ? 'text-mine' : 'text-white'}`} />
                      <span className="text-[11px] text-gray-400">{p.positions?.length ? p.positions.join('/') : p.position} · {p.team_abv}</span>
                      <span className={`${PILL} text-gray-300 border border-dashed border-gray-500`}>Unconfirmed</span>
                      {taken && <OwnerChip person={p.fantasy_team.owner_name} team={p.fantasy_team.name} />}
                      {p.waiver_until && <DayPill day={p.waiver_until} />}
                    </div>
                    <div className="text-[11px] mt-0.5">
                      <span className={p.surge.kind === 'back' ? 'text-gray-300' : 'text-green-400'}>{p.surge.recent}m last 3 ({sign(p.surge.min)})</span>
                    </div>
                  </div>
                );
              })}
            </>
          )}
          {rows.length > 0 && !shown.length && !waiting.length && <div className="px-3 py-4 text-sm text-gray-400">Nobody matches these filters.</div>}
        </div>
      </div>
    </div>
  );
};

export default TonightPickups;

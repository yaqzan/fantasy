import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { getDailyLeaders, errorMessage } from '../services/api';
import useLeagueViewState from '../useLeagueViewState';
import { PlayerName } from './PlayerCard';
import OwnerChip from './OwnerChip';
import WaiverChip from './WaiverChip';
import Segmented from './Segmented';
import { TOOLBAR, SWITCH, FilterChip } from './Toolbar';
import { BOX_COLUMNS, OWNER_FILTERS, orderColumns, paceMark, valueClass, fptsClass, paceDeltaClass, inGame, cellText, zAura, keepRow, isMine, ownerKey, orderGames, ownerKeys, toggleOwner, sortRows, defaultSort, playerRanks, worstDrag, standsOut } from '../dailyLeaders';

// 🔥/🧊 (daily_leaders.signals 'streak', 'trend'): the same read as Player Rankings' badge, his minutes over his last
// few games (the week clock) against his running projection, in FPTS a game in points leagues. Held for the next week.
const trendTip = (p) => {
  const t = p.trend;
  if (!t) return undefined;
  const pts = t.fpts != null;
  const d = pts ? t.fpts : t.min;
  return `Next few games: ${d > 0 ? '+' : ''}${d.toFixed(1)} ${pts ? 'FPTS' : 'minutes'} a game against his running projection `
    + `(${t.week} minutes a game lately vs ${t.proj}). Trends like this have held for the next week, not the rest of the season.`;
};

// Every stat line of a day, live, ranked by the selected league's scoring (points leagues: their
// fantasy points; category leagues: summed per-category z, see daily_leaders.py). My players are
// highlighted, other teams' dimmed, free agents plain. The server refetches ESPN at most every
// a minute while games are on (a background poller, page open or not); the page re-asks when new data can exist.
const shiftDate = (iso, days) => {
  const d = new Date(`${iso}T12:00:00`);
  d.setDate(d.getDate() + days);
  return d.toISOString().slice(0, 10);
};
// Month grid that picks on tap (the native date dialog needs an OK press on phones).
// Days outside min..max (the season) are greyed and dead.
const pad2 = (n) => String(n).padStart(2, '0');
const DatePopover = ({ value, today, min, max, onPick, onClose }) => {
  const [ym, setYm] = useState(() => {
    const [y, m] = (value || today || new Date().toISOString().slice(0, 10)).split('-').map(Number);
    return { y, m: m - 1 };
  });
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);
  const first = new Date(Date.UTC(ym.y, ym.m, 1));
  const lead = first.getUTCDay();
  const count = new Date(Date.UTC(ym.y, ym.m + 1, 0)).getUTCDate();
  const iso = (d) => `${ym.y}-${pad2(ym.m + 1)}-${pad2(d)}`;
  const step = (n) => setYm(({ y, m }) => { const t = new Date(Date.UTC(y, m + n, 1)); return { y: t.getUTCFullYear(), m: t.getUTCMonth() }; });
  const monthKey = `${ym.y}-${pad2(ym.m + 1)}`;
  const canPrev = !min || monthKey > min.slice(0, 7);
  const canNext = !max || monthKey < max.slice(0, 7);
  const cells = [...Array(lead).fill(null), ...Array.from({ length: count }, (_, i) => i + 1)];
  return (
    <>
      <div className="fixed inset-0 z-40" onClick={onClose} />
      <div className="absolute left-1/2 -translate-x-1/2 top-full mt-1 z-50 w-72 max-w-[92vw] rounded-lg bg-gray-800 border border-gray-600 shadow-2xl p-2" role="dialog" aria-label="Pick a date">
        <div className="flex items-center justify-between mb-1">
          <button onClick={() => step(-1)} disabled={!canPrev} aria-label="Previous month"
                  className="w-11 h-11 text-lg text-gray-300 hover:text-white disabled:opacity-30">‹</button>
          <span className="text-sm font-medium text-white">
            {first.toLocaleDateString('en-US', { month: 'long', year: 'numeric', timeZone: 'UTC' })}
          </span>
          <button onClick={() => step(1)} disabled={!canNext} aria-label="Next month"
                  className="w-11 h-11 text-lg text-gray-300 hover:text-white disabled:opacity-30">›</button>
        </div>
        <div className="grid grid-cols-7 text-center text-[11px] text-gray-400 mb-1">
          {['S', 'M', 'T', 'W', 'T', 'F', 'S'].map((d, i) => <span key={i}>{d}</span>)}
        </div>
        <div className="grid grid-cols-7 gap-y-0.5">
          {cells.map((d, i) => {
            if (!d) return <span key={i} />;
            const v = iso(d);
            const off = (min && v < min) || (max && v > max);
            return (
              <button key={i} disabled={off} onClick={() => onPick(v)}
                      className={`h-10 rounded-full text-sm tabular-nums touch-manipulation ${
                        v === value ? 'bg-nba-orange text-onaccent font-semibold'
                          : off ? 'text-gray-600'
                          : `hover:bg-gray-700 ${v === today ? 'text-nba-orange font-semibold' : 'text-white'}`}`}>{d}</button>
            );
          })}
        </div>
      </div>
    </>
  );
};
const clock = (iso) => (iso ? new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) : '');

// ESPN's abbreviations that differ from NBA's (logo files are named by NBA's)
// Also our players' BRK / CHO / PHO, so a team matches its game.
const LOGO_ABBR = { GS: 'GSW', NO: 'NOP', NY: 'NYK', SA: 'SAS', UTAH: 'UTA', WSH: 'WAS', PHO: 'PHX', BRK: 'BKN', CHO: 'CHA' };
export const nbaAbbr = (abbr) => LOGO_ABBR[abbr] || abbr;
export const TeamLogo = ({ abbr, className = 'w-4 h-4' }) => (
  <img src={`/logos/${nbaAbbr(abbr)}.svg`} alt="" loading="lazy" className={`${className} shrink-0 object-contain`}
       onError={(e) => { e.currentTarget.style.visibility = 'hidden'; }} />
);

// Tap a selected scoreboard chip: score, status and TV channels. Close with the X, a tap outside or Escape.
export const GameModal = ({ game, onClose }) => {
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  const [away, home] = [game.teams.find(t => !t.home), game.teams.find(t => t.home)];
  const scored = game.state !== 'pre';
  const lines = [['National', 'national'], [away.abbr, 'away'], [home.abbr, 'home']]
    .map(([label, m]) => [label, (game.broadcasts || []).filter(b => b.market === m).flatMap(b => b.names)])
    .filter(([, names]) => names.length);
  const team = (t) => (
    <div className="flex flex-col items-center gap-1 w-20">
      <TeamLogo abbr={t.abbr} className="w-12 h-12" />
      <span className="font-semibold text-white">{t.abbr}</span>
      {scored && <span className={`text-2xl tabular-nums ${game.state === 'post' && !t.winner ? 'text-gray-400' : 'text-white'}`}>{t.score}</span>}
    </div>
  );
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" onClick={onClose} role="dialog" aria-modal="true">
      <div className="relative w-full max-w-sm rounded-lg bg-gray-800 border border-gray-600 p-4 shadow-xl" onClick={(e) => e.stopPropagation()}>
        <button onClick={onClose} aria-label="Close" autoFocus
                className="absolute top-1 right-1 w-10 h-10 text-2xl leading-none text-gray-300 hover:text-white touch-manipulation">×</button>
        <div className="flex items-center justify-center gap-4 pt-2">{team(away)}<span className="text-gray-500 text-sm">@</span>{team(home)}</div>
        <div className={`mt-2 text-center text-sm ${game.state === 'in' ? 'text-red-400' : 'text-gray-400'}`}>
          {game.state === 'pre' ? clock(game.start) : game.detail}
        </div>
        <div className="mt-3 border-t border-gray-700 pt-3">
          <div className="text-xs uppercase tracking-wide text-gray-500 mb-1">Where to watch</div>
          {lines.length ? lines.map(([label, names]) => (
            <div key={label} className="flex gap-2 py-0.5 text-sm">
              <span className="w-16 shrink-0 text-gray-400">{label}</span><span className="text-white">{names.join(', ')}</span>
            </div>
          )) : <div className="text-sm text-gray-500">Not announced yet</div>}
        </div>
      </div>
    </div>
  );
};

const GameChip = ({ game, selected, dimmed, onOpen }) => {
  const [away, home] = [game.teams.find(t => !t.home), game.teams.find(t => t.home)];
  const scored = game.state !== 'pre';
  const side = (t) => (
    <span className={`flex justify-between gap-2 ${game.state === 'post' && !t.winner ? 'text-gray-400' : 'text-white'}`}>
      <span className="flex items-center gap-1"><TeamLogo abbr={t.abbr} />{t.abbr}</span>{scored && <span className="tabular-nums">{t.score}</span>}
    </span>
  );
  return (
    <button onClick={onOpen} aria-pressed={selected} title={selected ? 'Tap again: TV channels' : 'Tap: show only this game\'s players'}
            className={`shrink-0 text-left rounded px-1.5 py-0.5 text-[11px] leading-tight min-w-[4.5rem] sm:text-xs sm:px-2 sm:py-1 sm:min-w-[5.5rem] border transition-opacity ${
              selected ? 'bg-gray-700 border-nba-orange ring-1 ring-nba-orange'
                : `bg-gray-800 ${game.state === 'in' ? 'border-gray-500' : 'border-gray-700'}`
            } ${dimmed ? 'opacity-50' : game.state === 'post' ? 'opacity-75' : ''}`}>
      {side(away)}{side(home)}
      <div className={`mt-0.5 flex items-center gap-1 ${game.state === 'in' ? 'text-red-400' : 'text-gray-400'}`}>
        <span className={`shrink-0 w-[7px] h-[7px] rounded-full ${game.state === 'pre' ? 'border-[1.5px] border-gray-400' : game.state === 'in' ? 'bg-red-500' : 'bg-gray-500'}`} />
        <span className="truncate">{game.state === 'pre' ? clock(game.start) : game.detail}</span>
      </div>
    </button>
  );
};

export const INLINE_GAMES = 8;   // this many games or fewer sit in the toolbar row

// A day's games as one scrolling row (the board's, and tonight's over the pickups). Tap: pick the game; tap the picked
// one: its TV channels.
export const Scoreboard = ({ games, gameId, onPick, onInfo }) => (
  <div className="flex gap-1.5 overflow-x-auto thin-scrollbar">
    {orderGames(games).map(g => (
      <GameChip key={g.id} game={g} selected={g.id === gameId} dimmed={gameId !== null && g.id !== gameId}
                onOpen={() => (g.id === gameId ? onInfo(g.id) : onPick(g.id))} />
    ))}
  </div>
);

// Where his game stands, in the sub-line under the name: four quarter pips (the current one
// pulses red while he is on the floor, plain grey on the bench) and the clock; a finished game
// shows only the muted result. Overtime: all four filled, clock says OT.
const GameProgress = ({ p }) => {
  if (p.dnp) {
    return <span className="shrink-0 px-1 rounded border border-dashed border-gray-500 text-[10px] font-semibold text-gray-400"
                 title={p.dnp_reason || 'Did not play'}>DNP</span>;
  }
  if (p.game_state === 'post') {
    return p.game_result ? <span className="text-gray-500 tabular-nums" title="Final score">{p.game_result}</span> : null;
  }
  if (p.game_state !== 'in' || !p.game_period) return null;
  const q = p.game_period;
  const half = q === 2 && ['0.0', '0:00'].includes(String(p.game_clock)); // ESPN reports halftime as period 2, clock 0.0
  const on = half ? false : p.on_court;                    // nobody is on the floor at halftime: no red pulse
  return (
    <span className="flex items-center gap-1 shrink-0" title={half ? 'Halftime' : on ? 'On the floor' : on === false ? 'On the bench' : undefined}>
      <span className="flex gap-px">
        {[1, 2, 3, 4].map(i => (
          <i key={i} className={`block w-[7px] sm:w-[9px] h-[5px] rounded-[1px] ${
            i < q || q > 4 ? 'bg-gray-400' : i === q ? (on ? 'bg-red-500 animate-pulse' : 'bg-gray-400') : 'bg-gray-600'}`} />
        ))}
      </span>
      <span className={`tabular-nums ${on ? 'text-red-400 font-semibold' : ''}`}>{q > 4 ? 'OT ' : ''}{half ? 'HALF' : p.game_clock}</span>
    </span>
  );
};

const SORTS = [['val', 'Best'], ['pace', 'Pace']];

// Tonight's live board (Tonight.js). `onBoard(window, tonight)` passes on the server's board_window and tonight's games after
// every load, whichever day is shown; nothing after a failed one. A new `wake` number makes it load again. `tilesAbove` is the
// date whose scoreboard the page already shows on top: the board leaves its own out for that day. Past phone widths the board
// shows only the lines that stand out (standsOut) until "Show all".
const DailyLeaders = ({ players, config, onBoard, wake, tilesAbove }) => {
  const points = config?.capabilities?.scoring === 'points';
  const [{ owner: savedOwner, sort: pickedSort }, setView] = useLeagueViewState(config?.league?.id, 'daily', { owner: 'all' });
  const ownerFilter = ownerKeys(savedOwner).join(',') || 'all'; // one or several chips; the old Pickups chip is Available now
  const ownerOn = ownerKeys(savedOwner);
  const [day, setDay] = useState(null);      // null = the server's default (today once games tip)
  const [infoId, setInfoId] = useState(null); // the selected game's TV-channel modal is open
  const [gameId, setGameId] = useState(null); // a tapped scoreboard: only its players
  const [showAll, setShowAll] = useState(false); // past the standsOut cut; per visit, never stored
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState(null);
  const timer = useRef(null);

  const [justChecked, setJustChecked] = useState(false); // a manual refresh that found nothing newer
  const fetchedAt = useRef(null);
  const load = useCallback(async (refresh = false) => {
    try {
      refresh ? setRefreshing(true) : setLoading(true);
      const fresh = await getDailyLeaders(day, refresh);
      if (refresh && fresh.fetched_at === fetchedAt.current) {
        setJustChecked(true);
        setTimeout(() => setJustChecked(false), 4000);
      }
      fetchedAt.current = fresh.fetched_at;
      setData(fresh);
      setError(null);
      onBoard?.(fresh.board_window, fresh.tonight);
    } catch (e) {
      setError(errorMessage(e));
      setData(d => d && { ...d });   // a new object sets the timer below again: one failed request must not end the refresh
      onBoard?.();
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [day, onBoard]);

  useEffect(() => { load(); }, [load, wake]);
  useEffect(() => { setGameId(null); setInfoId(null); }, [day]);

  // While games are unfinished, ask again just after the server's next refetch (at least a
  // minute apart); skipped while the browser tab is hidden, caught up when it shows again. Tonight's tiles count too: a
  // finished day on the board has no refetch of its own.
  useEffect(() => {
    clearTimeout(timer.current);
    const due = [data?.next_refresh_at, data?.tonight?.next_refresh_at].filter(Boolean).map(t => Date.parse(t));
    if (!due.length) return undefined;
    const next = Math.min(...due);
    const wait = Math.max(60_000, next - Date.now() + 10_000);
    timer.current = setTimeout(() => { if (!document.hidden) load(); }, wait);
    const onShow = () => { if (!document.hidden && Date.now() > next) load(); };
    document.addEventListener('visibilitychange', onShow);
    return () => { clearTimeout(timer.current); document.removeEventListener('visibilitychange', onShow); };
  }, [data, load]);

  const shown = data?.date || day;
  const tiled = Boolean(tilesAbove) && data?.date === tilesAbove;
  useEffect(() => { if (tiled) setGameId(null); }, [tiled]);   // no tiles here to unpick it with
  const [minDay, maxDay] = data?.season_range || [];
  // Tap the date for the native calendar (min/max keep it inside the season); hold it for today.
  const [pickerOpen, setPickerOpen] = useState(false);
  const holdTimer = useRef(null);
  const held = useRef(false);
  const endHold = () => clearTimeout(holdTimer.current);
  const startHold = () => {
    held.current = false;
    holdTimer.current = setTimeout(() => {
      held.current = true;
      if (data) setDay(data.today);
    }, 450);
  };
  const columns = orderColumns(points ? BOX_COLUMNS : (data?.categories || config?.categories || []).map(c => ({ key: c.key, label: c.label, name: c.name })));
  const sort = pickedSort || defaultSort(data?.preseason);
  const game = (data?.games || []).find(g => g.id === gameId) || null;
  const pool = (data?.players || []).filter(p => inGame(game, p));
  const matched = sortRows(ownerFilter, pool.filter(p => keepRow(ownerFilter, p)), sort);
  const phone = window.matchMedia?.('(max-width: 639px)').matches;   // phones get the whole box score (owner, 2026-12-25)
  const cutting = !phone && !showAll && ownerOn.length === 0 && gameId === null;
  const rows = cutting ? matched.filter(standsOut(pool, points)) : matched;
  const hidden = matched.length - rows.length;
  const byPace = sort === 'pace';
  const ranks = useMemo(() => playerRanks(players), [players]);
  const counts = pool.reduce((acc, p) => ({ ...acc, [ownerKey(p)]: (acc[ownerKey(p)] || 0) + 1 }), {});

  const signed = (v) => (points ? v.toFixed(1) : `${v > 0 ? '+' : ''}${v.toFixed(1)}`);
  const status = data && (
    <span className="text-gray-400 text-[11px] sm:text-xs flex items-center gap-1.5 whitespace-nowrap">
      {data.live && <span className="inline-block w-2 h-2 rounded-full bg-red-500 animate-pulse" />}
      {data.next_refresh_at
        ? <>{clock(data.fetched_at)}<span className="hidden 2xl:inline"> · next {clock(data.next_refresh_at)}</span></>
        : data.games.length ? 'Final' : 'No games'}
      {data.next_refresh_at && (
        <button onClick={() => load(true)} disabled={refreshing} aria-label="Refresh"
                className="text-nba-orange disabled:opacity-50 px-1" title="Refetch now (the server fetches at most once a minute, so a second click soon after changes nothing)">
          {refreshing ? '…' : justChecked ? <span className="text-gray-400 text-[11px]">Up to date</span> : '↻'}
        </button>
      )}
    </span>
  );

  // Phones: one pinned column carries rank, name, team, minutes and owner; the score is pinned
  // next to it, so the category cells scroll under both. Dimming is on the cell contents: an
  // opacity on the row would let scrolled cells show through the pinned ones.
  // Phone widths fill a 400px screen with player + Val + five stat columns (PTS REB A-TO STL BLK); the
  // rest scroll. Val fits only the number: the pace arrow sits in the cell's corner on phones.
  // Points leagues: FPTS is the primary column in every sort (wider, bold; pace goes under it in Pace
  // order), paid for by narrower stat columns, which hold plain 1-2 digit counts there:
  // 166 + 48 + 5 x 32 = 374px, against 166 + 38 + 5 x 36 = 384px for categories.
  const filtering = ownerOn.length > 0 || gameId !== null;
  const clearFilters = () => { setView({ owner: 'all' }); setGameId(null); };
  const confirmed = Boolean(data?.stats_refresh?.done) && ['refreshed', 'already refreshed'].includes(data.stats_refresh.last);
  const averages = (data?.espn_folded?.folded > 0 || data?.stats_refresh) && {
    confirmed,
    folded: data.espn_folded?.folded > 0 ? 'include tonight (ESPN)' : 'not updated yet',
    official: !data.stats_refresh ? '' : ` · official NBA ${data.stats_refresh.done
      ? (confirmed ? 'confirmed' : data.stats_refresh.last)
      : data.stats_refresh.running ? 'updating…' : 'pending'}`,
  };
  const inlineBoard = (data?.games?.length || 0) > 0 && data.games.length <= INLINE_GAMES;
  const scoreboard = !tiled && <Scoreboard games={data?.games || []} gameId={gameId} onPick={setGameId} onInfo={setInfoId} />;
  const PLAYER_W ='w-[10.375rem] min-w-[10.375rem] max-w-[10.375rem] sm:w-60 sm:min-w-[15rem] sm:max-w-[15rem]';
  const VALUE_W = points
    ? 'w-[3rem] min-w-[3rem] max-w-[3rem] sm:w-20 sm:min-w-[5rem] sm:max-w-none left-[10.375rem] sm:left-60'
    : 'w-[2.375rem] min-w-[2.375rem] max-w-[2.375rem] sm:w-16 sm:min-w-[4rem] sm:max-w-none left-[10.375rem] sm:left-60';
  const STAT_W = points ? 'min-w-[2rem] px-0.5 sm:min-w-0 sm:px-2' : 'min-w-[2.25rem] px-0.5 sm:min-w-0 sm:px-2';
  const infoGame = (data?.games || []).find(g => g.id === infoId) || null;
  return (
    <div className="py-2 sm:px-2 sm:py-1">
      {infoGame && (
        <GameModal game={infoGame} onClose={() => setInfoId(null)} />
      )}
      {/* Phones: date stepper, the two owner chips (tap the lit one to go back to everything)
          and the sort toggle share ONE row. Status text and Today link are desktop-only: on a phone the date
          turns orange on today, and tapping the date from another day jumps back to today.
          Desktop: the shared toolbar row (Toolbar.js), date stepper in the lead slot; what comes and goes (Today,
          Clear) sits at the right end so nothing shifts. The scoreboard fills the middle; with more games than
          INLINE_GAMES it drops to its own scrolling row below, except from 1800px, where it always fits or scrolls. */}
      <div className={`flex items-center justify-between gap-0.5 mb-2 sm:mb-1.5 sm:min-h-[60px] ${TOOLBAR}`}>
        <div className="relative shrink-0 flex items-center bg-gray-700 border border-gray-600 rounded-md text-sm sm:text-base sm:w-56 sm:h-[42px]">
          <button onClick={() => shown && (!minDay || shown > minDay) && setDay(shiftDate(shown, -1))}
                  className="px-3 sm:px-3 py-2.5 min-w-[2.75rem] text-gray-300 hover:text-white rounded-l-md touch-manipulation" aria-label="Previous day">‹</button>
          {/* Tap: the calendar, limited to the season (preseason to playoffs). Hold: back to today.
              The transparent date input sits ON the label and takes the tap itself (a real touch
              on the input opens the picker on phones; showPicker() covers desktop). */}
          <div className="relative flex items-center sm:flex-1 sm:justify-center"
               title={data && shown !== data.today ? 'Tap: pick a date. Hold: back to today' : 'Tap: pick a date'}>
          <span className={`py-2.5 font-medium min-w-[4.75rem] sm:min-w-[6.5rem] sm:flex-1 text-center select-none ${
                    data && shown === data.today ? 'text-nba-orange sm:text-white' : 'text-white'}`}>
            {shown ? (() => {
              const d = new Date(`${shown}T12:00:00`);
              return <>
                <span className="sm:hidden">{d.toLocaleDateString('en-US', { weekday: 'short' })} {d.getDate()}</span>
                <span className="hidden sm:inline">{d.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' })}</span>
              </>;
            })() : '…'}
          </span>
          <button aria-label="Pick a date" aria-expanded={pickerOpen}
                  onClick={() => { if (held.current) { held.current = false; return; } setPickerOpen(o => !o); }}
                  onPointerDown={startHold} onPointerUp={endHold} onPointerLeave={endHold} onPointerCancel={endHold}
                  onContextMenu={(e) => e.preventDefault()}
                  className="absolute inset-0 w-full h-full cursor-pointer touch-manipulation" />
          {pickerOpen && shown && (
            <DatePopover value={shown} today={data?.today} min={minDay} max={maxDay}
                         onPick={(v) => { setDay(v); setPickerOpen(false); }} onClose={() => setPickerOpen(false)} />
          )}
          </div>
          <button onClick={() => shown && (!maxDay || shown < maxDay) && setDay(shiftDate(shown, 1))}
                  className="px-3 sm:px-3 py-2.5 min-w-[2.75rem] text-gray-300 hover:text-white rounded-r-md touch-manipulation" aria-label="Next day">›</button>
        </div>
        {OWNER_FILTERS.filter(([key]) => key !== 'all').map(([key, label, short]) => (
          <FilterChip key={key} on={ownerOn.includes(key)} onClick={() => setView({ owner: toggleOwner(ownerFilter, key) })}>
            <span className="sm:hidden">{short}</span><span className="hidden sm:inline">{label}</span>{counts[key] ? <span className="hidden sm:inline opacity-70"> {counts[key]}</span> : ''}
          </FilterChip>
        ))}
        {filtering && (
          <button onClick={clearFilters}
                  className="sm:hidden shrink-0 px-1.5 py-1 rounded-full border border-gray-600 text-xs font-medium text-gray-300 hover:text-white">
            Clear
          </button>
        )}
        <div className="shrink-0 flex sm:hidden rounded-full border border-gray-600 text-xs overflow-hidden">
          {SORTS.map(([key, label]) => (
            <button key={key} onClick={() => setView({ sort: key })}
                    className={`px-2 py-1 ${sort === key ? 'bg-gray-600 text-white' : 'text-gray-400'}`}>{label}</button>
          ))}
        </div>
        <div className="hidden sm:flex shrink-0"
             title="Best: what he put up tonight in this league's scoring. Pace: how far ahead of his own per-minute norm.">
          <Segmented options={SORTS} value={sort} onChange={(key) => setView({ sort: key })} className={SWITCH} />
        </div>
        <div className={`hidden ${inlineBoard ? 'sm:flex' : 'min-[1800px]:flex'} flex-1 min-w-[9rem]`}>{scoreboard}</div>
        <div className="hidden sm:flex items-center gap-2 ml-auto">
          {data && shown !== data.today && (
            <button onClick={() => setDay(data.today)} className="text-xs text-nba-orange px-1">Today</button>
          )}
          {filtering && <button onClick={clearFilters} className="text-xs text-nba-orange px-1">Clear</button>}
          <div className="flex flex-col items-end">
            {status}
            {averages && (
              <span className="text-[11px] text-gray-500 whitespace-nowrap" title={`Season averages: ${averages.folded}${averages.official}`}>
                Averages {averages.confirmed ? 'official' : data.espn_folded?.folded > 0 ? '+ ESPN' : 'not updated'}
              </span>
            )}
          </div>
        </div>
      </div>

      {averages && (
        <div className="sm:hidden text-[11px] text-gray-400 mb-2">
          Season averages: {averages.folded}{averages.official}
        </div>
      )}

      {!tiled && data?.games?.length > 0 && (
        <div className={`${inlineBoard ? 'sm:hidden' : 'min-[1800px]:hidden'} flex gap-1.5 overflow-x-auto pb-1 mb-2 sm:mb-1.5`}>{scoreboard}</div>
      )}

      {error && <div className="text-red-400 text-sm mb-2">{error}</div>}

      {loading && !data ? (
        <div className="flex justify-center py-8">
          <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-nba-orange" />
        </div>
      ) : rows.length === 0 ? (
        <div className="text-center py-8 text-gray-400">
          {data?.games?.length && data.games.every(g => g.state === 'pre')
            ? `No game has tipped yet (first at ${clock(orderGames(data.games)[0].start)})`
            : hidden > 0 ? 'Nobody standing out yet' : 'No stat lines'}
        </div>
      ) : (
        <div className={`overflow-x-auto bg-gray-800 rounded-lg shadow-xl ${loading ? 'opacity-60' : ''}`}>
          <table className="min-w-full text-xs sm:text-sm">
            <thead>
              <tr>
                <th className={`table-header sticky left-0 z-20 px-2 ${PLAYER_W}`}>Player</th>
                <th className={`table-header sticky z-20 text-center px-0.5 tracking-normal sm:tracking-wider border-r border-gray-700 ${VALUE_W}`}
                    title={points ? `This league's fantasy points${byPace ? '; under it, SDs ahead of his own per-minute norm (the order)' : ''}`
                      : byPace ? 'SDs ahead of his own per-minute norm'
                      : "Summed category z: how far this game moved a week's matchup, category by category"}>
                  {points ? 'FPTS' : byPace ? 'Pace' : 'Best'}
                </th>
                {columns.map(c => <th key={c.key} title={c.name} className={`table-header text-center whitespace-nowrap tracking-normal sm:tracking-wider ${STAT_W}`}>{c.label}</th>)}
              </tr>
            </thead>
            <tbody>
              {rows.map(p => {
                const mine = isMine(p);
                const fade = p.owner === 'taken' || (mine && p.owner !== 'mine') ? 'opacity-40' : ''; // gold but dim: mine only in another league
                const bg = mine ? 'bg-row-mine' : 'bg-gray-800 group-hover:bg-row-hover';
                const drag = points ? null : worstDrag(p, columns);
                return (
                  <tr key={p.espn_id} className="group border-t border-gray-700">
                    <td className={`sticky left-0 z-10 px-2 py-1.5 ${PLAYER_W} ${bg} ${mine ? 'shadow-[inset_3px_0_0_rgb(var(--mine))]' : ''}`}>
                      <div className={`flex items-center gap-1.5 ${fade}`}>
                        <div className="w-5 shrink-0 flex flex-col items-center gap-0.5">
                          <span className="text-gray-500 tabular-nums text-[11px] leading-none" title="Player rank">{ranks.get(p.player_id) ?? '–'}</span>
                          {p.owner === 'taken' && <OwnerChip person={p.owner_person} team={p.owner_name} />}
                          {p.owner === 'free' && p.waiver_until && <WaiverChip day={p.waiver_until} />}
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1 min-w-0">
                            <PlayerName id={p.player_id} name={p.name} className={`font-medium truncate min-w-0 ${mine ? 'text-mine' : p.vs_me ? 'text-opp' : 'text-white'}`} />
                            {p.streak && <span className="shrink-0 text-[11px]" title={trendTip(p)}>{p.streak === 'hot' ? '🔥' : '🧊'}</span>}
                          </div>
                          <div className="text-[11px] text-gray-400 flex items-center gap-1 whitespace-nowrap overflow-hidden">
                            <span>{p.team}<span className="hidden sm:inline"> vs {p.opp}</span> · </span>
                            <span className={p.minutes_up ? 'text-green-400 font-semibold' : ''}
                                  title={p.min_usual ? `Usual ${p.min_usual} min` : undefined}>{p.dnp ? 0 : p.MIN}<span className="sm:hidden">m</span><span className="hidden sm:inline"> mins</span></span>
                            <GameProgress p={p} />
                            {drag && <span className="text-red-400 font-semibold" title={`${drag.label} cost ${drag.z} z`}>−{drag.label}</span>}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td className={`sticky z-10 text-center px-0.5 tabular-nums whitespace-nowrap border-r border-gray-700 ${VALUE_W} ${bg} ${
                      points ? 'text-[13px] sm:text-base font-bold' : 'text-[11px] sm:text-sm font-semibold'}`}>
                      {points ? (p.dnp ? <span className={`${fade} text-gray-500`}>–</span> : (
                        <span className={`${fade} ${fptsClass(p.value_z)}`}>
                          {signed(p.value)}
                          {byPace ? (
                            <span className={`block leading-none text-[10px] sm:text-xs font-semibold ${paceDeltaClass(p.pace)}`}
                                  title="SDs ahead of his own per-minute norm">
                              {p.pace == null ? '–' : `${p.pace > 0 ? '+' : ''}${p.pace.toFixed(1)}`}
                            </span>
                          ) : (() => {
                            const mark = paceMark(p, points);
                            return mark && <span className={`absolute top-1 right-0.5 leading-none text-[9px] sm:static sm:text-[10px] sm:ml-0.5 ${mark.cls}`} title={mark.title}>{mark.glyph}</span>;
                          })()}
                        </span>
                      )) : byPace ? (
                        <span className={`${fade} ${p.pace >= 1.5 ? 'text-sky-400' : p.pace <= -1.5 ? 'text-amber-400' : 'text-white'}`}
                              title={`Best ${signed(p.value)}`}>
                          {p.pace == null ? '–' : `${p.pace > 0 ? '+' : ''}${p.pace.toFixed(1)}`}
                        </span>
                      ) : p.dnp ? <span className={`${fade} text-gray-500`}>–</span> : <span className={`${fade} ${valueClass(p.value, points)}`}>
                        {signed(p.value)}
                        {(() => {
                          const mark = paceMark(p, points);
                          return mark && <span className={`absolute top-1 right-0.5 leading-none text-[9px] sm:static sm:text-[10px] sm:ml-0.5 ${mark.cls}`} title={mark.title}>{mark.glyph}</span>;
                        })()}
                      </span>}
                    </td>
                    {columns.map(c => {
                      // Label small on top, value under it. No cell fill: a stat that moved the needle (1 SD+)
                      // is tinted on a gradient and glows at the high end (zAura), so a taken row's bad night still shows through its dimming.
                      const aura = p.dnp ? null : zAura(p.z?.[c.key]);
                      return (
                        <td key={c.key}
                            className={`text-center tabular-nums whitespace-nowrap ${STAT_W} text-gray-200 ${mine ? 'bg-row-mine' : ''}`}
                            title={p.z?.[c.key] != null ? `${c.name || c.label}: z ${p.z[c.key] > 0 ? '+' : ''}${p.z[c.key]}` : c.name}>
                          <div className={`leading-none ${fade}`}>
                            <div className="text-[9px] uppercase tracking-wide opacity-50 mb-0.5">{c.label}</div>
                            <div className="text-sm" style={aura ? { color: aura.color, textShadow: aura.glow, fontWeight: aura.weight } : undefined}>
                              {p.dnp ? '–' : cellText(c.key, p)}
                            </div>
                          </div>
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {hidden > 0 && (
        <button onClick={() => setShowAll(true)} className="mt-2 w-full py-2 text-xs text-nba-orange hover:text-orange-300">
          Show all {matched.length}
        </button>
      )}
    </div>
  );
};

export default DailyLeaders;

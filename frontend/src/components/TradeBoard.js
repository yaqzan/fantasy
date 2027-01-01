import React, { useCallback, useEffect, useState } from 'react';
import { getTradeBoard, getSelectedLeague, refreshTradeBoard, searchTradeBoard, setTradeOfferStatus, syncRoster, errorMessage } from '../services/api';
import { PlayerName } from './PlayerCard';

// Trades (trade_board.py via /api/trade-board): best x-for-(x-1) offers with no scrub (drops due: spare players too), by my title odds (category leagues:
// by expected weekly wins, board `units` 'wins'). Offered hides
// open offers sharing a player or the partner; Declined frees them; accepted is read off the rosters.
const pct = (x) => `${(x * 100).toFixed(1)}%`;
const ago = (s) => (s == null ? '' : s < 3600 ? `${Math.max(1, Math.round(s / 60))}m` : s < 86400 ? `${Math.round(s / 3600)}h` : `${Math.round(s / 86400)}d`);
const btn = 'px-1.5 py-0.5 rounded border text-xs';

const pts = (x) => `${x > 0 ? '+' : ''}${(x * 100).toFixed(1)}`;
const signed = (x, d) => `${x > 0 ? '+' : ''}${x.toFixed(d)}`;
const tone = (x) => (x > 0.001 ? 'text-green-300' : x < -0.001 ? 'text-red-300' : 'text-gray-400');

const ExternalIcon = () => (
  <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" /><path d="M14 4h6v6" /><path d="M20 4l-9 9" />
  </svg>
);

const OfferRow = ({ t, status, onStatus, tied, base, owner, act, bar = 0.1, units }) => {
  const o = t.odds;
  const wins = units === 'wins';
  const offered = status === 'offered', declined = status === 'declined', accepted = status === 'accepted';
  const feeds = o && o.partner_title_after - o.partner_title_before;
  const sees = t.market && t.market.get > 0 ? t.market.they / t.market.get : null;   // their gain in the room's view
  return (
    <div className={`relative flex flex-wrap items-center gap-x-2 gap-y-1 rounded pl-2 py-1.5 text-sm min-w-0 ${t.url && !accepted ? 'pr-9' : 'pr-2'}
      ${accepted ? 'bg-green-900/40' : offered ? 'bg-gray-800/70 ring-1 ring-nba-orange' : 'bg-gray-800/70'} ${declined || tied ? 'opacity-40' : ''}`}>
      {t.url && !accepted && (
        <a href={t.url} target="_blank" rel="noreferrer" title="Open on Yahoo" aria-label="Open on Yahoo" className="absolute right-1 top-1 p-1 rounded text-gray-400 hover:text-gray-100">
          <ExternalIcon />
        </a>
      )}
      {accepted ? <span className="text-xs text-green-300">Accepted</span> : (
        <>
          <button onClick={() => onStatus(t, offered ? 'open' : 'offered')}
            className={`${btn} ${offered ? 'bg-nba-orange text-onaccent border-nba-orange' : 'border-gray-600 text-gray-300'}`}>
            {offered ? 'Offered' : 'Mark offered'}
          </button>
          <button onClick={() => onStatus(t, declined ? 'open' : 'declined')} title="Declined"
            className={`${btn} ${declined ? 'border-red-400 text-red-300' : 'border-gray-600 text-gray-500'}`}>✕</button>
        </>
      )}
      <span className="font-semibold text-nba-orange" title={t.partner_name}>{owner || t.partner}</span>
      {act && act.level !== 'active' && (
        <span className={`rounded px-1 text-[11px] ${act.level === 'inactive' ? 'bg-red-900/60 text-red-200' : 'bg-yellow-900/60 text-yellow-200'}`}
          title={act.last ? `Lineup set ${act.days} of the last 14 days; last ${act.last}` : 'No lineup move in 14 days'}>
          {act.level === 'inactive' ? 'inactive' : `sets ${act.days}/14d`}
        </span>
      )}
      <span className="min-w-0 text-gray-300">
        {t.give.map((p, i) => <span key={p}>{i > 0 && ', '}<PlayerName name={p} /></span>)}
        <span className="text-gray-500"> → </span>
        {t.get.map((p, i) => <span key={p} className="font-semibold text-gray-100">{i > 0 && ', '}<PlayerName name={p} /></span>)}
        {t.cut?.length > 0 && <span className="text-xs text-gray-500"> (cuts {t.cut.join(', ')})</span>}
        {t.drop?.length > 0 && <span className="text-xs text-yellow-300"> (you drop {t.drop.join(', ')})</span>}
      </span>
      <span className="ml-auto flex items-baseline gap-2 tabular-nums text-xs">
        {sees != null && <span className="text-gray-500" title={`Their view: get ${t.market.give.toFixed(wins ? 1 : 0)}, give ${t.market.get.toFixed(wins ? 1 : 0)}, cut ${(t.market.give - t.market.get - t.market.they).toFixed(wins ? 1 : 0)}; needs ${pts(bar)}%`}>they see <span className={sees >= bar - 1e-9 ? 'text-gray-200' : 'text-red-300'}>{pts(sees)}%</span></span>}
        {!wins && t.partner_week < 0 && <span className="text-red-300" title="Their lineup, FPTS/wk">lineup {Math.round(t.partner_week)}</span>}
        {o && base ? (
          <>
            <span className="text-gray-500">title {pct(base.title)} → <b className={`text-sm ${tone(o.title - base.title)}`}>{pct(o.title)}</b></span>
            {o.playoff_fpts != null && <span className="text-gray-500" title="Your points a week in the playoff weeks">playoff pts <span className={o.playoff_fpts > 0 ? 'text-green-300' : o.playoff_fpts < 0 ? 'text-red-300' : 'text-gray-400'}>{signed(o.playoff_fpts, 0)}</span></span>}
            <span className="text-gray-500" title={`${owner || t.partner} title odds ${pct(o.partner_title_before)} → ${pct(o.partner_title_after)}`}>them <span className={feeds > 0.001 ? 'text-red-300' : 'text-gray-400'}>{pts(feeds)}%</span></span>
          </>
        ) : t.me && <span className="text-gray-400" title={wins ? `${signed(t.me.cats, 2)} categories/wk` : 'FPTS/wk'}>{signed(t.me.week, wins ? 3 : 0)}{wins ? ' wins' : ''}/wk</span>}
      </span>
    </div>
  );
};

const TradeBoard = () => {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [query, setQuery] = useState('');
  const [showDeclined, setShowDeclined] = useState(false);
  const [showTied, setShowTied] = useState(true);   // offers a pending one blocks: greyed, not gone (owner 2027-01-01)
  const [showInactive, setShowInactive] = useState(false);

  const load = useCallback(() => getTradeBoard().then(setData).catch(e => setError(errorMessage(e))), []);
  useEffect(() => {   // on opening, and back from Yahoo: show the board, ask Yahoo what's been sent, show it again
    const look = () => { if (document.visibilityState === 'visible') { load(); syncRoster(getSelectedLeague()).then(load, () => {}); } };
    look();
    document.addEventListener('visibilitychange', look);
    return () => document.removeEventListener('visibilitychange', look);
  }, [load]);
  useEffect(() => {   // a build is running: look again every 20 s until it lands
    if (!data?.running && !data?.search_running) return undefined;
    const id = setInterval(load, data?.search_running ? 5000 : 20000);
    return () => clearInterval(id);
  }, [data?.running, data?.search_running, load]);

  const onStatus = (t, status) => {
    setData(d => ({ ...d, statuses: { ...d.statuses, [t.key]: status } }));
    setTradeOfferStatus(t, status).catch(e => { setError(errorMessage(e)); load(); });
  };
  const search = (p) => searchTradeBoard(p).then(() => setData(d => ({ ...d, search_running: true }))).catch(e => setError(errorMessage(e)));
  const refresh = () => refreshTradeBoard().then(() => setData(d => ({ ...d, running: true }))).catch(e => setError(errorMessage(e)));

  if (data && data.supported === false) return <div className="text-sm text-gray-400">{data.reason}</div>;
  const b = data?.board;
  const statuses = data?.statuses || {};
  const st = (t) => statuses[t.key] || 'open';
  // only offers that raise my title odds (pending and accepted ones always show)
  const all = (b?.trades || []).filter(t => !t.odds || !b.base || t.odds.title > b.base.title || ['offered', 'accepted'].includes(st(t)));
  const leaving = (t) => [...t.give, ...(t.drop || [])];
  const tiedPlayers = new Set(all.filter(t => ['offered', 'accepted'].includes(st(t))).flatMap(leaving));
  const tiedPartners = new Set(all.filter(t => st(t) === 'offered').map(t => t.partner));
  const tied = (t) => st(t) === 'open' && (leaving(t).some(p => tiedPlayers.has(p)) || tiedPartners.has(t.partner));
  const rank = { accepted: 0, offered: 1, open: 2, declined: 3 };
  const q = query.trim().toLowerCase();
  const hit = (t) => !q || [...t.give, ...t.get].some(p => p.toLowerCase().includes(q));
  // a manager who stopped setting lineups won't answer: hidden unless shown (pending/accepted ones always show)
  const away = (t) => b?.activity?.[t.partner]?.level === 'inactive' && !['offered', 'accepted'].includes(st(t));
  const rows = [...all].sort((x, y) => rank[st(x)] - rank[st(y)]).filter(hit)
    .filter(t => (showDeclined || st(t) !== 'declined') && (showTied || !tied(t)) && (showInactive || !away(t)));
  const nInactive = all.filter(away).length;
  const nDeclined = all.filter(t => st(t) === 'declined').length;
  const nTied = all.filter(tied).length;
  const targets = data?.targets || [];
  const players = [...new Set([...all.flatMap(t => [...t.give, ...t.get]), ...targets])].sort();
  const target = targets.find(p => p.toLowerCase() === q);   // an exact pick of another team's player: a full search for him
  const found = data?.search && target && data.search.want === target ? data.search : null;
  const owner = (abv) => data?.owners?.[abv];
  const barOf = (p, src) => data?.bars?.[p] ?? src?.min_market ?? 0.1;   // each manager's learned bar, live (trade_board.partner_bars)
  return (
    <div className="min-w-0 max-w-4xl">
      <div className="flex flex-wrap items-center gap-2 text-xs text-gray-400">
        {b?.base && <span className="text-sm text-gray-100">Title now {pct(b.base.title)} <span className="text-gray-400">· playoffs {pct(b.base.playoff)}</span></span>}
        <input list="trade-players" value={query} onChange={e => setQuery(e.target.value)} placeholder="Player"
          className="w-40 rounded bg-gray-800 border border-gray-600 px-1.5 py-0.5 text-xs text-gray-200" />
        <datalist id="trade-players">{players.map(p => <option key={p} value={p} />)}</datalist>
        {target && (!found || data?.search_stale) && (
          <button onClick={() => search(target)} disabled={data?.search_running} className={`${btn} border-gray-600 disabled:opacity-50`}>
            {data?.search_running ? 'Searching…' : `All offers for ${target}`}
          </button>
        )}
        {nTied > 0 && (
          <span className="inline-flex" title="Sendable: no player or team from a pending offer">
            {[[false, 'Sendable'], [true, `All (+${nTied})`]].map(([v, label]) => (
              <button key={label} onClick={() => setShowTied(v)}
                className={`px-1.5 py-0.5 border text-xs first:rounded-l last:rounded-r ${showTied === v ? 'bg-gray-600 border-gray-400 text-gray-100' : 'border-gray-600'}`}>{label}</button>
            ))}
          </span>
        )}
        {nInactive > 0 && <button onClick={() => setShowInactive(s => !s)} title="Offers to managers with no lineup move in 14 days"
          className={`${btn} ${showInactive ? 'border-gray-400 text-gray-200' : 'border-gray-600'}`}>Inactive {nInactive}</button>}
        {nDeclined > 0 && <button onClick={() => setShowDeclined(s => !s)} className={`${btn} ${showDeclined ? 'border-gray-400 text-gray-200' : 'border-gray-600'}`}>Declined {nDeclined}</button>}
        <button onClick={refresh} disabled={data?.running} className={`ml-auto ${btn} border-gray-600 disabled:opacity-50`}
          title={b ? `Built ${ago(data.age_seconds)} ago` : undefined}>
          {data?.running ? 'Building…' : `↻ ${b ? ago(data.age_seconds) : ''}`}
        </button>
      </div>
      {b && <div className="mt-1 text-[11px] text-gray-500">{b.drops ? `${b.drops} drops due · offering ${(b.spare || []).join(', ')}` : <>Scrubs (&lt;{b.scrub_line}): {b.scrubs.join(', ') || 'none'}</>}{data.stale ? ' · rosters changed' : ''}{b.note ? ` · ${b.note}` : ''}</div>}
      {error && <div className="mt-2 text-xs text-red-300">{error}</div>}
      {!b && !error && <div className="mt-2 text-xs text-gray-400">{data?.running ? 'Building…' : 'Loading…'}</div>}
      {found && (
        <div className="mt-2 space-y-1">
          <div className="text-xs text-gray-400">Every offer for {found.want}{found.trades.length ? '' : ': none the room accepts'}</div>
          {found.trades.filter(t => showInactive || !away(t)).map(t => <OfferRow key={t.key} t={t} status={statuses[t.key]} onStatus={onStatus} tied={tied(t)} base={found.base} owner={owner(t.partner)} act={(found.activity || b?.activity)?.[t.partner]} bar={barOf(t.partner, found)} units={found.units} />)}
        </div>
      )}
      {b && !all.length && <div className="mt-2 text-xs text-gray-400">{b.base ? 'No offer raises your title odds' : 'No offers'}</div>}
      <div className="mt-2 space-y-1">
        {rows.map(t => <OfferRow key={t.key} t={t} status={statuses[t.key]} onStatus={onStatus} tied={tied(t)} base={b?.base} owner={owner(t.partner)} act={b?.activity?.[t.partner]} bar={barOf(t.partner, b)} units={b?.units} />)}
      </div>
    </div>
  );
};

export default TradeBoard;

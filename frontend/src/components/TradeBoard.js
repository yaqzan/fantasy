import React, { useCallback, useEffect, useState } from 'react';
import { getTradeBoard, refreshTradeBoard, setTradeOfferStatus, errorMessage } from '../services/api';
import { PlayerName } from './PlayerCard';

// Offer board (trade_board.py via /api/trade-board): the best trades that gain me a roster spot without offering a scrub,
// ranked by my title chances. Offered = sent and waiting: every other offer that shares one of my players or the partner is
// hidden, so what is left can go out at the same time. Declined frees them again; an accepted one is picked up from the rosters.
const pct = (x) => `${(x * 100).toFixed(1)}%`;
const signed = (x, digits = 0) => `${x > 0 ? '+' : ''}${x.toFixed(digits)}`;
const tone = (x) => (x > 0 ? 'text-green-300' : x < 0 ? 'text-red-300' : 'text-gray-400');
const ago = (s) => (s == null ? '' : s < 3600 ? `${Math.max(1, Math.round(s / 60))} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} d ago`);

const Chip = ({ children, cls = 'bg-gray-900 text-gray-300', title }) => (
  <span className={`rounded px-1.5 py-0.5 text-[11px] tabular-nums ${cls}`} title={title}>{children}</span>
);

const OfferRow = ({ t, status, base, onStatus, tied }) => {
  const o = t.odds;
  const declined = status === 'declined';
  const accepted = status === 'accepted';
  const offered = status === 'offered';
  const partnerUp = o && o.partner_title_after - o.partner_title_before;
  return (
    <div className={`rounded px-2 py-2 text-sm min-w-0 ${accepted ? 'bg-green-900/40 border border-green-700' : offered ? 'bg-gray-800/70 border border-nba-orange' : 'bg-gray-800/70'} ${declined || tied ? 'opacity-50' : ''}`}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        {!accepted && (
          <button onClick={() => onStatus(t, offered ? 'open' : 'offered')}
            title={offered ? 'Take it back to open' : 'Sent: hides every other offer that uses these players or this partner'}
            className={`px-1.5 py-0.5 rounded border text-xs ${offered ? 'bg-nba-orange text-onaccent border-nba-orange' : 'border-gray-600 text-gray-300'}`}>
            {offered ? 'Offered' : 'Offer'}
          </button>
        )}
        {!accepted && (
          <label className="flex items-center gap-1 text-xs text-gray-400 cursor-pointer" title="Tick when they say no: it moves to the bottom and its players are free again">
            <input type="checkbox" checked={declined} onChange={e => onStatus(t, e.target.checked ? 'declined' : 'open')} />
            Declined
          </label>
        )}
        {accepted && <Chip cls="bg-green-800 text-green-100" title="Seen on the rosters: you hold what you'd get and none of what you'd give">Accepted</Chip>}
        <span className="font-semibold text-nba-orange" title={t.partner_name}>{t.partner}</span>
        <span className="text-[11px] text-gray-500 truncate">{t.partner_name}</span>
        {o ? (
          <span className="ml-auto font-bold tabular-nums text-gray-100" title="My title chance after the trade (now in the header), with the freed spot streamed at the trade finder's value; in brackets at half of it">
            title {pct(o.title)} <span className="text-xs font-normal text-gray-400">({pct(o.title_half)})</span>
          </span>
        ) : t.gone ? null : (
          <span className={`ml-auto font-bold tabular-nums ${tone(t.me.week)}`} title="Not run through the season odds: my FPTS per week from the trade finder">{signed(t.me.week)}/wk</span>
        )}
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 min-w-0">
        <span className="text-[11px] uppercase text-gray-500">give</span>
        {t.give.map((p, i) => <span key={p} className="text-gray-100">{i > 0 && '+ '}<PlayerName name={p} /></span>)}
        <span className="text-gray-500" aria-hidden="true">-&gt;</span>
        <span className="text-[11px] uppercase text-gray-500">get</span>
        {t.get.map((p, i) => <span key={p} className="font-semibold text-gray-100">{i > 0 && '+ '}<PlayerName name={p} /></span>)}
      </div>
      {t.gone ? (
        <div className="mt-1.5 text-[11px] text-gray-400">No longer on the board (the last rebuild dropped it): kept while it is pending.</div>
      ) : (
      <div className="mt-1.5 flex flex-wrap items-center gap-1">
        {o && base && <Chip cls={`bg-gray-900 ${tone(o.playoff - base.playoff)}`} title="My playoff chance after the trade (half the spot's value in brackets)">playoffs {pct(o.playoff)} ({pct(o.playoff_half)})</Chip>}
        {o && <Chip cls={`bg-gray-900 ${tone(o.playoff_fpts)}`} title="Model FPTS per playoff week the trade adds, the freed spot included">playoff weeks {signed(o.playoff_fpts)}/wk</Chip>}
        {o && <Chip cls={`bg-gray-900 ${partnerUp > 0.01 ? 'text-red-300' : partnerUp < -0.01 ? 'text-green-300' : 'text-gray-400'}`} title="The partner's title chance before and after: red = the trade feeds a contender">their title {pct(o.partner_title_before)} -&gt; {pct(o.partner_title_after)}</Chip>}
        <Chip cls={`bg-gray-900 ${tone(t.me.week)}`} title="Trade finder: my FPTS per week over the next three full weeks (lineup + freed spot)">{signed(t.me.week)}/wk (lineup {signed(t.me.swap)}, spot {signed(t.me.slot)})</Chip>
        <Chip cls={`bg-gray-900 ${tone(t.market.they)}`} title="What the room thinks the partner gains (0-100, steep in rank)">room: they {signed(t.market.they)}</Chip>
        <Chip cls={`bg-gray-900 ${tone(t.partner_week)}`} title="Their lineup FPTS per week, no claims">their lineup {signed(t.partner_week)}/wk</Chip>
        {t.cut.length > 0 && <Chip title="They have one player too many: they cut him">they cut {t.cut.join(', ')}</Chip>}
      </div>
      )}
    </div>
  );
};

const TradeBoard = () => {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [showDeclined, setShowDeclined] = useState(false);
  const [showBlocked, setShowBlocked] = useState(false);

  const load = useCallback(() => getTradeBoard().then(setData).catch(e => setError(errorMessage(e))), []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {   // a build is running: look again every 20 s until it lands
    if (!data?.running) return undefined;
    const id = setInterval(load, 20000);
    return () => clearInterval(id);
  }, [data?.running, load]);

  const onStatus = (t, status) => {
    setData(d => ({ ...d, statuses: { ...d.statuses, [t.key]: status } }));
    setTradeOfferStatus(t, status).catch(e => { setError(errorMessage(e)); load(); });
  };
  const refresh = () => refreshTradeBoard().then(() => setData(d => ({ ...d, running: true }))).catch(e => setError(errorMessage(e)));

  if (data && data.supported === false) return <div className="text-sm text-gray-400">{data.reason}</div>;
  const b = data?.board;
  const statuses = data?.statuses || {};
  const all = b?.trades || [];
  const st = (t) => statuses[t.key] || 'open';
  // what pending offers tie up: my players in them and their partners (one pending offer per team)
  const pending = all.filter(t => st(t) === 'offered');
  // players in an accepted trade are gone too; a partner is only tied while an offer to him is pending
  const tiedPlayers = new Set(all.filter(t => ['offered', 'accepted'].includes(st(t))).flatMap(t => t.give));
  const tiedPartners = new Set(pending.map(t => t.partner));
  const blocked = (t) => st(t) === 'open' && (t.give.some(p => tiedPlayers.has(p)) || tiedPartners.has(t.partner));
  const rank = { accepted: 0, offered: 1, open: 2, declined: 3 };
  const sorted = [...all].sort((x, y) => rank[st(x)] - rank[st(y)]);
  const rows = sorted.filter(t => (showDeclined || st(t) !== 'declined') && (showBlocked || !blocked(t)));
  const declinedCount = all.filter(t => st(t) === 'declined').length;
  const blockedCount = all.filter(blocked).length;
  return (
    <div className="bg-gray-700 rounded-lg border border-gray-600 p-2 sm:p-3 min-w-0 max-w-4xl">
      <div className="flex flex-wrap items-center gap-2">
        <div className="text-sm font-semibold text-gray-100">Offer board</div>
        {b?.base && <span className="text-xs text-gray-300">now: title {pct(b.base.title)}, playoffs {pct(b.base.playoff)}</span>}
        <button onClick={refresh} disabled={data?.running}
          className="ml-auto px-2 py-0.5 rounded border border-gray-600 text-xs text-gray-300 disabled:opacity-50">
          {data?.running ? 'Rebuilding (~5 min)...' : 'Rebuild'}
        </button>
      </div>
      <p className="text-xs text-gray-400 mt-1">
        Trades that gain you a roster spot (2 for 1, 3 for 2) with no scrub in the offer, best first by your title chance. Press Offer
        when you send one: the list then shows only offers you can send at the same time (no shared player, a different team). Tick
        Declined when they say no; an accepted trade shows up here once the rosters sync.
      </p>
      {b && (
        <p className="text-[11px] text-gray-500 mt-1">
          Scrub = under {b.scrub_line} FPTS/game (the best free agent off waivers, {b.best_free_agent} {b.best_free_agent_fpg}, plus {Math.round((b.scrub_margin - 1) * 100)}%):
          {' '}{b.scrubs.join(', ') || 'none'}. Built {ago(data.age_seconds)}{data.stale ? ' on older rosters' : ''} · {all.length} offers · the partner gains at least {b.min_market} by the room's values.
          {b.note && ` ${b.note}`}
        </p>
      )}
      {pending.length > 0 && (
        <p className="text-xs text-gray-300 mt-1">
          Waiting on {pending.length} offer{pending.length > 1 ? 's' : ''} ({[...tiedPartners].join(', ')}): showing only offers without {[...tiedPlayers].join(', ')}.
        </p>
      )}
      {error && <div className="mt-2 text-xs text-red-300">Offer board: {error}</div>}
      {!b && !error && <div className="mt-2 text-xs text-gray-400">{data?.running ? 'Building the board (about 5 minutes)...' : 'Loading...'}</div>}
      <div className="mt-2 space-y-1.5">
        {rows.map(t => <OfferRow key={t.key} t={t} status={statuses[t.key]} base={b?.base} onStatus={onStatus} tied={blocked(t)} />)}
      </div>
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1">
        {blockedCount > 0 && (
          <button onClick={() => setShowBlocked(s => !s)} className="text-xs text-gray-400 underline"
            title="Offers that use a player or a partner from an offer you are waiting on">
            {showBlocked ? 'Hide' : 'Show'} {blockedCount} tied up by pending offers
          </button>
        )}
        {declinedCount > 0 && (
          <button onClick={() => setShowDeclined(s => !s)} className="text-xs text-gray-400 underline">
            {showDeclined ? 'Hide' : 'Show'} {declinedCount} declined
          </button>
        )}
      </div>
      {b && (
        <p className="text-[11px] text-gray-500 mt-2">
          Title and playoff chances: 40,000 seasons from today's standings and Yahoo's schedule, each team's weekly model scaled by how its real scores
          compare. The first number streams the freed spot at the trade finder's value, the one in brackets at half: an offer that only wins at full value
          depends on you streaming that spot every week. Red "their title" = the trade makes a contender stronger.
        </p>
      )}
    </div>
  );
};

export default TradeBoard;

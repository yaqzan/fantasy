import React, { useEffect, useRef, useState } from 'react';
import { getPlan, getSelectedLeague, errorMessage } from '../services/api';
import useRosterRefresh from '../useRosterRefresh';
import { weekdayLetter, shortDate } from '../weeks';
import { PlayerName } from './PlayerCard';

const pct = (x) => `${Math.round(x * 100)}%`;
const chanceClass = (x) => x >= 0.55 ? 'bg-green-900/70 text-green-300' : x <= 0.45 ? 'bg-red-900/70 text-red-300' : 'bg-gray-600 text-gray-300';
const TX = {
  add: { label: '+', cls: 'bg-green-900/70 text-green-300' },
  drop: { label: '-', cls: 'bg-red-900/70 text-red-300' },
  il_in: { label: 'IL-in', cls: 'bg-gray-600 text-gray-200' },
  il_out: { label: 'IL-out', cls: 'bg-gray-600 text-gray-200' },
};

// The week plan (claim_planner.py via /api/plan): every add, drop and IL move left this week. Rolling: only today's
// moves are firm, the rest is re-made each morning. Loads on its own after the page (`ready`), so it never delays
// it, and hides itself where the planner does not apply (supported: false).
// A contested add is a FAAB bid: what the room pays for his level, and what beats every rival's top bid so far
// (waiver_bids.py). bid === true: nothing to price from (no FAAB synced).
const BidChip = ({ bid }) => {
  const priced = typeof bid === 'object';
  const label = !priced ? 'bid' : bid.bid != null ? `bid $${bid.bid}` : `bid ≤$${bid.tops}`;
  const title = priced ? `Beats every top so far: $${bid.tops} (${bid.by})${bid.left != null ? `, you have $${bid.left}` : ''}` : 'FAAB bid';
  return <span className="ml-1 rounded px-1 border border-yellow-500/60 bg-yellow-500/15 text-yellow-300" title={title}>{label}</span>;
};

// When to make an add (claim_timing.py): a role change at once, a fill-in by the last tip-off that costs nothing, after a
// look at the teammate whose return ends his minutes (red dot: out, amber: questionable).
const TimingChip = ({ timing, today }) => {
  if (timing.early) return <span className="ml-1 rounded px-1 border border-nba-orange text-gray-100 font-semibold" title="Role change">{today ? 'now' : 'early'}</span>;
  const at = timing.by ? new Date(timing.by).toLocaleString('en-US', { weekday: 'short', hour: 'numeric', minute: '2-digit' }) : weekdayLetter(timing.day);
  return (
    <span className="ml-1 text-gray-300">
      by {at}
      {timing.check.map(({ name, out }) => (
        <span key={name} className="ml-1.5 inline-block text-gray-100" title={`${out ? 'Out' : 'Questionable'}. Back = fewer minutes`}>
          <span className={`inline-block w-2 h-2 mr-1 rounded-full ${out ? 'bg-red-500' : 'bg-amber-400'}`} role="img" aria-label={out ? 'Out' : 'Questionable'} />{name}
        </span>
      ))}
    </span>
  );
};

// Every add on today's row can wait: nothing has to be done yet.
const canWait = (day) => {
  const adds = day.transactions.filter(tx => tx.type === 'add');
  return adds.length > 0 && !day.transactions.some(tx => tx.type.startsWith('il_')) && adds.every(tx => tx.timing && !tx.timing.early && tx.timing.day !== day.date);
};

const WeekPlan = ({ week, statType, ready, title = 'Week plan', afterPrevious = false }) => {
  const [plan, setPlan] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);
  const [bump, setBump] = useState(0);
  const silent = useRef(false);   // a roster refresh reloads the plan under the old one instead of blanking it

  useEffect(() => {
    if (!silent.current) setPlan(null);
    silent.current = false;
    setError(null);
    if (!ready) return undefined;
    let cancelled = false;
    setLoading(true);
    getPlan(week, statType, afterPrevious)
      .then(result => { if (!cancelled) setPlan(result); })
      .catch(err => { if (!cancelled) setError(errorMessage(err)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [week, statType, ready, afterPrevious, bump]);
  useRosterRefresh(getSelectedLeague(), !!plan, () => { silent.current = true; setBump(b => b + 1); });

  if (plan && !plan.supported) return null;
  if (!plan && !loading && !error) return null;
  return (
    <div className="bg-gray-700 rounded-lg border border-gray-600 p-2 sm:p-3 mb-4 min-w-0">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
        <span className="font-semibold text-gray-100">{title}{plan && plan.opponent ? <span className="font-normal text-gray-400"> {shortDate(plan.week_start)}-{shortDate(plan.week_end)} v {plan.opponent}</span> : null}</span>
        {plan && (
          <span className="flex items-center gap-1 text-xs text-gray-300">
            Win chance now <span className={`rounded px-1 py-0.5 font-semibold tabular-nums ${chanceClass(plan.now.win_chance)}`}>{pct(plan.now.win_chance)}</span>
            <span aria-hidden="true">-&gt;</span> plan <span className={`rounded px-1 py-0.5 font-bold tabular-nums ${chanceClass(plan.plan.win_chance)}`}>{pct(plan.plan.win_chance)}</span>
            <span className={plan.plan.win_chance >= plan.now.win_chance ? 'text-green-300' : 'text-red-300'}>{plan.plan.win_chance >= plan.now.win_chance ? '+' : ''}{((plan.plan.win_chance - plan.now.win_chance) * 100).toFixed(1)}</span>
            <span className="text-gray-400 tabular-nums" title="Expected points: now, with the plan (opponent's week)">{plan.now.points.toFixed(0)} -&gt; {plan.plan.points.toFixed(0)} v {plan.opponent_points.toFixed(0)}</span>
          </span>
        )}
        {plan && <span className="text-xs text-gray-400">{plan.claims_left}/{plan.claims_per_week} claims</span>}
      </div>
      {plan && plan.continues_from && <div className="text-xs text-gray-400 mt-1">Starts from the roster the plan above ends with.</div>}
      {loading && !plan && <div className="text-xs text-gray-400 mt-2">Planning the week...</div>}
      {error && <div className="text-xs text-red-300 mt-2">Week plan: {error}</div>}
      {plan && (
        <>
          <div className="mt-2 space-y-1">
            {plan.days.map(day => (
              <div key={day.date} className={`flex items-start gap-2 rounded px-1.5 py-1 text-xs ${day.today ? 'bg-gray-800 border border-nba-orange' : ''}`}>
                <span className="w-7 shrink-0 font-semibold text-gray-200 pt-0.5" title={shortDate(day.date)}>{weekdayLetter(day.date)}</span>
                <div className="flex flex-wrap gap-1 min-w-0 flex-1">
                  {day.today && <span className="rounded px-1.5 py-0.5 bg-nba-orange text-onaccent font-semibold">{canWait(day) ? 'Can wait' : 'Do today'}</span>}
                  {day.frozen && <span className="text-amber-300 py-0.5" title="Frozen: a healthy player is in IL, so no lineup changes or adds">🔒</span>}
                  {day.transactions.map((tx, i) => (
                    <span key={i} className={`rounded px-1.5 py-0.5 break-words min-w-0 ${TX[tx.type].cls}`} title={tx.note}>
                      {TX[tx.type].label} <PlayerName name={tx.player} />
                      {tx.bid && <BidChip bid={tx.bid} />}
                      {tx.timing && <TimingChip timing={tx.timing} today={day.today} />}
                    </span>
                  ))}
                  {!day.transactions.length && !day.frozen && !day.today && <span className="text-gray-500 py-0.5">-</span>}
                  {day.today && !day.transactions.length && <span className="text-gray-400 py-0.5">nothing today</span>}
                </div>
              </div>
            ))}
          </div>
          {plan.warnings.map((w, i) => <p key={i} className="text-xs text-amber-300 mt-1.5">{w}</p>)}
        </>
      )}
    </div>
  );
};

export default WeekPlan;

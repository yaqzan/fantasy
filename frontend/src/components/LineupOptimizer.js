import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { analyze, getPickups, getPlan, getSelectedLeague, getStagePlan, setUndroppable, errorMessage } from '../services/api';
import useRosterRefresh from '../useRosterRefresh';
import usePlanOdds from '../usePlanOdds';
import useLeagueViewState, { statOptions, validStat } from '../useLeagueViewState';
import { WeekSelect, defaultWeekStart, parseDay, selectClass, shortDate, weekDays } from '../weeks';
import RosterStatus from './RosterStatus';
import { ThisWeek, NextWeek } from './matchup/Top';
import Moves, { dueText, resetText, Hold, Move, PlanDays } from './matchup/Moves';
import { Calendar, Night } from './matchup/Lineup';
import Roster, { FindFreeAgent } from './matchup/Roster';
import { clockTime, dayDate, dayLong, dayShort, signed } from './matchup/parts';
import '../matchup.css';
import { canSubmit, platformLink } from './matchup/platformLink';

// The Matchup page (owner's design, 2026-12-26; .claude/docs/frontend.md "Matchup page"): who is winning, the moves, the lineup night by
// night, the roster. One scroll on a phone, side by side on a wide screen. Every number is the server's: /api/analyze (both weeks),
// /api/plan (points leagues' moves), /api/pickups + what-ifs (category leagues' claim). The only maths here is the week chance from the
// category chances.
const NIGHTS = 10;      // nights ahead a strip shows
const DAY_MS = 86400000;
const dayStart = (iso) => parseDay(iso).getTime();
const CLOSE_NIGHT = 9;  // points a night under which neither side is ahead

// Chance of taking more than half of the categories (Poisson-binomial); a points league's one category is the week.
const weekChance = (side, points) => {
  const chances = Object.values(side?.categories || {}).map(c => c.chance);
  if (!chances.length || chances.some(c => c == null)) return null;
  if (points) return chances[0];
  const dist = chances.reduce((d, p) => { const n = new Array(d.length + 1).fill(0); d.forEach((v, i) => { n[i] += v * (1 - p); n[i + 1] += v * p; }); return n; }, [1]);
  return dist.slice(Math.floor(chances.length / 2) + 1).reduce((a, b) => a + b, 0);
};
const OUT_STATUS = ['O', 'INJ', 'OFS'];
const change = (d) => { const v = Math.round(d * 100); return v ? `${signed(v)}%` : 'same'; };
const txOf = (plan, type) => (plan?.days || []).flatMap(d => d.transactions.filter(t => t.type === type).map(t => ({ ...t, date: d.date })));

const LineupOptimizer = ({ config, onEditLeague, synced, onTeam }) => {
  const league = config.league;
  const weeks = useMemo(() => league?.weeks || [], [league]);
  const points = config.capabilities?.scoring === 'points';
  const labels = Object.fromEntries((config.categories || []).map(c => [c.key, c]));
  const roster = league?.settings?.roster || {};
  const slots = roster.slots?.length ? roster.slots : Array(roster.active || 0).fill('UTIL');
  const [view, setView] = useLeagueViewState(league?.id, 'lineup', { statType: config.default_stat_type || 'projected' },
    (picked) => { const out = validStat(config)(picked); delete out.week; return out; });
  const stat = view.statType;
  // The current week until 11 pm on its last day, then the next (owner, 2026-12-08); a week picked by hand lasts for this visit only.
  const [chosen, setChosen] = useState(null);
  const [now, setNow] = useState(() => new Date());   // a tab left open crosses 11 pm on its own
  useEffect(() => { const id = setInterval(() => setNow(new Date()), 60000); return () => clearInterval(id); }, []);
  const week = chosen || defaultWeekStart(weeks, now);
  const nextWeek = weeks[weeks.findIndex(w => w.start === week) + 1]?.start || null;
  // The matchups after this one that the page shows (owner, 2026-12-26): a guillotine's are the rest of the stage, else next week.
  const at = weeks.findIndex(w => w.start === week);
  let stageEnd = 0;   // the week number the shown week's stage ends on
  (config.capabilities?.guillotine ? league?.settings?.elimination?.stage_weeks || [] : []).some(n => (stageEnd += n) > at);
  const inStage = stageEnd > at;
  const showNext = !inStage || stageEnd > at + 1;
  const thirdWeek = inStage && stageEnd > at + 2 ? weeks[at + 2]?.start || null : null;

  const [data, setData] = useState(null);
  const [next, setNext] = useState(null);
  const [third, setThird] = useState(null);       // a guillotine stage's third matchup
  const [plans, setPlans] = useState({});         // kept names joined -> {plan, next} ({error} when the plan failed)
  const [kept, setKept] = useState([]);           // players of mine a what-if may not drop, for this visit
  const [picks, setPicks] = useState(null);       // category leagues: /api/pickups of the week the next claim lands in
  const [after, setAfter] = useState(null);       // ... and of the next week, while this week's claim is unused and the reset is close
  const [candidate, setCandidate] = useState(null);   // the pickup chosen by hand
  const [whatIfs, setWhatIfs] = useState({});
  const [stage, setStage] = useState(null);
  const [night, setNight] = useState(null);
  const [error, setError] = useState(null);
  const [reload, setReload] = useState(0);
  const quiet = useRef(false);                    // a roster refresh reloads under the old page
  const run = useRef(0);                          // the load the page's answers belong to
  const asked = useRef(new Set());

  useEffect(() => {
    const id = ++run.current, mine = () => run.current === id;
    asked.current = new Set();
    if (!quiet.current) { setData(null); setNext(null); setThird(null); setPlans({}); setPicks(null); setAfter(null); setStage(null); setKept([]); setCandidate(null); setNight(null); }
    const reset = quiet.current;
    quiet.current = false;
    setError(null); setWhatIfs({});
    analyze(week, stat).then(d => { if (mine()) { if (reset) { setPlans({}); setPicks(null); setAfter(null); } setData({ ...d, id }); } }).catch(err => { if (mine()) setError(errorMessage(err)); });
    if (nextWeek) analyze(nextWeek, stat).then(d => { if (mine()) setNext(d); }).catch(() => { if (mine()) setNext(null); });
    if (thirdWeek) analyze(thirdWeek, stat).then(d => { if (mine()) setThird(d); }).catch(() => { if (mine()) setThird(null); });
    else setThird(null);
    const token = run;
    return () => { token.current++; };
  }, [week, nextWeek, thirdWeek, stat, reload]);
  useRosterRefresh(getSelectedLeague(), !!data, () => { quiet.current = true; setReload(n => n + 1); });
  const seen = useRef(synced);
  useEffect(() => { if (seen.current !== synced) { seen.current = synced; quiet.current = true; setReload(n => n + 1); } }, [synced]);

  // The plan of both weeks with `names` kept; asked once per set, for the page or for the price of keeping someone.
  const keyOf = (names) => [...names].sort().join('|');
  const loadPlans = useCallback((names) => {
    const id = run.current, key = keyOf(names);
    if (asked.current.has(`plan ${key}`)) return;
    asked.current.add(`plan ${key}`);
    const put = (patch) => { if (run.current === id) setPlans(all => ({ ...all, [key]: { ...all[key], ...patch } })); };
    getPlan(week, stat, false, names).then(plan => {
      put({ plan });
      if (!plan.supported || !nextWeek) { put({ next: null, settled: true }); return undefined; }
      return getPlan(nextWeek, stat, true, names).then(after => put({ next: after.supported ? after : null, settled: true }));
    }).catch(err => put({ error: errorMessage(err), settled: true }));   // stays asked: an open card would ask again on every render; Refresh retries
  }, [week, nextWeek, stat]);
  const settled = !!data && (!week || data.week_start === week);   // the page's own answer, not the last week's on its way out
  useEffect(() => { if (settled && points) loadPlans(kept); }, [data, settled, points, kept, loadPlans]);

  // Title chance per swap: asked once the plan is up (it never waits on this), then again while the server is still at it.
  const shown = !kept.length && plans['']?.plan;
  const odds = usePlanOdds(shown?.supported ? shown : null, week, stat);   // the moves stand without it
  // undefined = still being priced, null = no number for it
  const titleOf = (add, drop) => (kept.length ? null : !odds ? undefined : odds.moves?.find(m => m.add === add && m.drop === drop)?.title ?? null);

  // Category leagues: the claim still to make, this week's while one is left, else next week's (none after the last week).
  const claimWeek = settled && (data.claims_left > 0 ? week : nextWeek);
  useEffect(() => {
    if (!claimWeek || points) return;
    const id = run.current;
    getPickups(claimWeek, stat).then(p => { if (run.current === id && p.week_start === claimWeek) setPicks(p); }).catch(err => { if (run.current === id) setPicks({ error: errorMessage(err) }); });
  }, [claimWeek, points, stat, data?.id]);   // eslint-disable-line react-hooks/exhaustive-deps
  const guillotine = !!config.capabilities?.guillotine;
  // One-pickup leagues, this week's claim unused in the last two days: the race at the reset is shown beside it.
  const raceNear = (resets) => now.getTime() >= resets - 2 * DAY_MS && now.getTime() < resets;
  const aheadOn = !points && !!nextWeek && claimWeek === week && league?.settings?.waivers?.claims_per_week === 1 && raceNear(dayStart(nextWeek));
  useEffect(() => {
    if (!aheadOn) return;
    const id = run.current;
    getPickups(nextWeek, stat).then(p => { if (run.current === id && p.week_start === nextWeek) setAfter(p); }).catch(() => {});   // this week's card stands without it
  }, [aheadOn, nextWeek, stat, data?.id]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!data || !guillotine) return;
    const id = run.current;
    getStagePlan(stat).then(s => { if (run.current === id) setStage(s); }).catch(() => { if (run.current === id) setStage({}); });   // no stage in play
  }, [data?.id, guillotine, stat]);   // eslint-disable-line react-hooks/exhaustive-deps

  // Guillotine: the stage plan's pick and backup, not this week's ranking, so the card waits for the plan.
  const planned = guillotine ? stage?.cards?.[claimWeek] : null;
  const card = !claimWeek || (guillotine && !stage) ? null : planned || (picks?.week_start === claimWeek ? picks.claims : null);
  // One-pickup leagues: from two days before the weekly reset until a day after it, an unused claim is a race for free agents.
  const resets = card?.resets ? Date.parse(card.resets) : null;
  const raceOn = !!resets && now.getTime() >= resets - 2 * DAY_MS && now.getTime() < resets + DAY_MS;
  // in the race, a player still on waivers at the reset is out: he takes a bid, not a midnight grab
  const claims = (card?.claims || []).filter(c => !(raceOn && c.on_waivers)).slice(0, 5).map(c => ({ ...c, drops: c.drops.filter(d => !kept.includes(d.drop)) }));
  const base = card?.win_chance;
  const claimOf = (c) => c?.drops[0] && { add: c.add, date: c.date, due: c.due, by: c.by, ...c.drops[0], instead: c.drops[1] };
  const picked = claims.find(c => c.add === candidate);
  const best = claimOf(picked || claims[0]);
  // A guillotine stage's first week: no pick until the cut teams' players have been bid on.
  const holding = !!card?.hold && now.getTime() < Date.parse(card.hold);
  const claim = !holding && best && (picked || (planned && best.add === card.claims[0].add) || best.win_chance > base + 0.001) ? best : null;
  const racing = !!claim && raceOn;
  const backup = racing ? claims.find(c => c.add !== claim.add)?.add : null;
  // That race's pick and backup: not the player (nor the drop) this week's claim takes.
  const aheadPlan = aheadOn && guillotine ? stage?.cards?.[nextWeek] : null;
  const aheadCard = !aheadOn || (guillotine && !stage) ? null : aheadPlan || (after?.week_start === nextWeek ? after.claims : null);
  const aheadClaims = !aheadCard?.resets || aheadCard.hold || !raceNear(Date.parse(aheadCard.resets)) ? [] : (aheadCard.claims || [])
    .filter(c => !c.on_waivers && c.add !== claim?.add)
    .map(c => claimOf({ ...c, drops: c.drops.filter(d => !kept.includes(d.drop) && (!d.drop || d.drop !== claim?.drop)) })).filter(Boolean).slice(0, 5);
  const ahead1 = aheadClaims[0] && ((aheadPlan && aheadClaims[0].add === aheadCard.claims[0].add) || aheadClaims[0].win_chance > aheadCard.win_chance + 0.001) ? aheadClaims[0] : null;
  const claimKey = claim && `${claim.add}|${claim.drop}|${claim.date}`;
  useEffect(() => {
    if (!claimKey || asked.current.has(claimKey)) return;
    asked.current.add(claimKey);
    const id = run.current;
    analyze(claimWeek, stat, { adds: [claim.add], drops: claim.drop ? [claim.drop] : [], day: claim.date })
      .then(r => { if (run.current === id && !r.what_if?.error) setWhatIfs(all => ({ ...all, [claimKey]: r.what_if })); })
      .catch(() => {});   // the page keeps the numbers with no claim; Refresh retries
  }, [claimKey]);   // eslint-disable-line react-hooks/exhaustive-deps

  // The claim carries into every matchup after its week (no day: he is mine from the start).
  const laterKeys = !points && claimKey ? [nextWeek, thirdWeek].filter(w => w && w > claimWeek).map(w => `${w}|${claimKey}`) : [];
  useEffect(() => {
    const id = run.current;
    laterKeys.filter(key => !asked.current.has(key)).forEach(key => {
      asked.current.add(key);
      analyze(key.split('|')[0], stat, { adds: [claim.add], drops: claim.drop ? [claim.drop] : [] })
        .then(r => { if (run.current === id && !r.what_if?.error) setWhatIfs(all => ({ ...all, [key]: r.what_if })); })
        .catch(() => {});
    });
  }, [laterKeys.join()]);   // eslint-disable-line react-hooks/exhaustive-deps

  const toggleLock = (name) => {
    const flagged = data.undroppable.includes(name);
    if (kept.includes(name)) setKept(kept.filter(n => n !== name));
    else if (onEditLeague) setUndroppable(name, !flagged).then(() => { quiet.current = true; setReload(n => n + 1); }).catch(err => setError(errorMessage(err)));
    else setKept([...kept, name]);   // the public site can't store it: a what-if for this visit
  };

  const controls = (
    <div className="mx-controls">
      <WeekSelect weeks={weeks} value={week} onChange={setChosen} />
      <select value={stat} onChange={(e) => setView({ statType: e.target.value })} className={selectClass} aria-label="Stats">
        {statOptions(config).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select>
      <button onClick={() => setReload(n => n + 1)} className="btn-secondary text-sm">Refresh</button>
    </div>
  );
  const problem = error && (
    <div className="my-3 p-3 rounded bg-red-900/40 border border-red-700 text-red-200 text-sm flex items-center justify-between gap-2">
      <span>{error}</span>
      {onEditLeague && <button onClick={onEditLeague} className="btn-secondary text-xs shrink-0">League settings</button>}
    </div>
  );
  if (!data) return <div className="mx">{problem || <div className="mx-wait" role="status" aria-label="Loading" />}{controls}</div>;

  const held = plans[keyOf(kept)] || {};
  const plan = held.plan?.supported ? held.plan : null, planNext = held.next || null;
  const what = claimKey ? whatIfs[claimKey] : null;
  const carried = (w) => (claimKey && w ? whatIfs[`${w}|${claimKey}`] : null);
  const what1 = claimWeek === week ? what : null, what2 = claimWeek === nextWeek ? what : carried(nextWeek);
  const progress = data.progress || {};
  const today = progress.today || data.week_start;
  const nameOf = (d, v) => (d.opponent === 'league average' ? 'League avg' : v?.person || d.opponent || 'No opponent');

  // ---- the two matchups: every number has the moves in it; `before` = my chance without them (`was`: the category side with no claim)
  const matchup = (d, side, p, v, was) => {
    const theirs = d.opponent === 'league average' ? null : d.scheduled_opponent;
    const picks = d.progress?.today > d.week_end ? [] : [d.claims_left, d.opponent_claims_left];
    const go = [() => onTeam(config.MY_TEAM_ABV), theirs ? () => onTeam(theirs) : null];   // the names' way to Standings
    if (points) {
      const f = side.categories.FPTS || {};
      const fair = f.theirs != null;
      const projected = p ? [p.plan.points, fair ? p.opponent_points : null] : [f.mine, f.theirs];
      return { points, go, picks, who: nameOf(d, v), projected, chance: !fair ? null : p ? p.plan.win_chance : f.chance, started: [f.now_mine, f.now_theirs],
        before: fair && p?.days.some(x => x.transactions.length) ? p.now.win_chance : null };
    }
    const n = d.categories.length, cats = side.categories, fair = side.expected != null;
    return { points, go, picks, who: nameOf(d, v), projected: [fair ? side.expected : 0, fair ? n - side.expected : null], chance: weekChance(side, false),
      started: d.current.leading == null ? [] : [d.current.leading, n - d.current.leading],
      before: was && fair ? weekChance(was, false) : null,
      cats: fair && Object.keys(cats).sort((a, b) => cats[b].chance - cats[a].chance).map(k => ({
        key: k, label: labels[k]?.label || k, chance: cats[k].chance, mine: cats[k].now_mine ?? cats[k].mine, theirs: cats[k].now_theirs ?? cats[k].theirs })) };
  };
  const view1 = plan?.view || what1?.view || data.view, view2 = planNext?.view || what2?.view || next?.view;
  const top = matchup(data, what1 || data.current, plan, data.view, what1 && data.current);
  // not beside a what-if's numbers: a kept player's plan is not priced
  if (!kept.length && odds?.teams) top.titles = [config.MY_TEAM_ABV, data.opponent === 'league average' ? null : data.scheduled_opponent].map(t => odds.teams[t]);
  const fresh = !progress.started || top.started[0] == null;
  const canonOff = [['', data.canon?.diff_mine], ['their ', data.canon?.diff_theirs]].flatMap(([w, o]) => Object.entries(o || {}).filter(([, v]) => Math.abs(v) > 0.0015).map(([k, v]) => `${w}${k} ${v > 0 ? '+' : ''}${v}`));
  const notes = [
    data.opponent === 'league average' && data.scheduled_opponent && `${data.scheduled_opponent} has no roster yet`,
    progress.partial && 'some box scores missing',
    progress.started && progress.canon === false && 'played lineups guessed',
    progress.started && progress.canon === true && canonOff.length > 0 && !(progress.live > 0) && `differs from the league site: ${canonOff.join(', ')}`,
  ].filter(Boolean);
  const second = next && matchup(next, what2 || next.current, planNext, next.view, what2 && next.current);
  const what3 = carried(thirdWeek);
  const last = thirdWeek && third?.week_start === thirdWeek ? matchup(third, what3 || third.current, null, third.view, what3 && third.current) : null;
  const stageRow = !chosen && stage?.weeks ? { cut: stage.cut_chance, ends: shortDate(stage.weeks[stage.weeks.length - 1].end) } : null;

  // ---- nights
  const nightsOf = (v, isNext) => (v?.nights || []).map(n => {
    const d = v.days.find(x => x.date === n.date) || {}, side = (k) => (d[k] ? d[k].got + d[k].left : 0);
    const pair = !n.theirs ? null : points ? [side('mine'), side('theirs')] : [n.mine.players.length, n.theirs.players.length];
    return { ...n, next: isNext, points: points ? [side('mine'), side('theirs')] : null, margin: pair && pair[0] - pair[1], near: points ? CLOSE_NIGHT : 0 };
  });
  const nights = [...nightsOf(view1, false), ...nightsOf(view2, true)];
  const ahead = nights.filter(n => n.date >= today).map(n => n.date).slice(0, NIGHTS);
  const split = nights.find(n => n.next)?.date;
  const selected = nights.find(n => n.date === night) || nights[0];
  const plays = (team) => [...(data.team_days[team] || []), ...(next?.team_days[team] || [])];
  const people = { ...next?.people, ...data.people };
  const info = (v, name) => ({ name, team: people[name]?.[0], positions: people[name]?.[1], hurt: [], up: 0, nights: {}, known: !!v?.players?.[name], ...v?.players?.[name] });   // known: false = the plan could not draw its nights
  const stripNext = nextWeek ? { days: weekDays(nextWeek, weeks.find(w => w.start === nextWeek).end), plays } : null;
  const daysLeft = weekDays(data.week_start, data.week_end).filter(d => d >= today);

  // ---- moves
  // only a player on my team now can be handed over as the drop: one the plan has yet to add is left for the site to ask
  // (and never submitted from here without its drop)
  const onMine = (name) => ([...data.roster, ...data.il].includes(name) ? name : null);
  const linkTo = (add, drop) => {
    const mine = !!onMine(drop), link = platformLink(league?.settings, data.yahoo_ids, add, mine ? drop : null);
    return link && (mine || !drop) && canSubmit() ? { ...link, move: { add, drop } } : link;
  };
  const keepOf = (name) => {
    if (!data.roster.includes(name)) return null;
    const names = [...kept, name], got = plans[keyOf(names)] || {};
    const dropped = (p) => txOf(p, 'drop').map(t => t.player);
    const other = got.plan?.supported && plan ? dropped(got.plan).filter(n => !dropped(plan).includes(n)) : [];
    const line = got.error || (!got.settled ? '…' : !got.plan?.supported ? got.plan?.reason : [other.length ? `drops ${other.join(', ')} instead` : '', `this week ${change(got.plan.plan.win_chance - plan.plan.win_chance)}`,
      got.next && planNext ? `next week ${change(got.next.plan.win_chance - planNext.plan.win_chance)}` : ''].filter(Boolean).join(', '));
    return { line, load: () => loadPlans(names), run: () => setKept(names) };
  };
  const pairs = !plan ? [] : plan.view?.moves || txOf(plan, 'add').map((t, i) => ({ add: t.player, drop: txOf(plan, 'drop')[i]?.player || null, date: t.date, gain: null, alternatives: [] }));
  const planMoves = () => {
    const adds = Object.fromEntries(txOf(plan, 'add').map(t => [t.player, t]));
    return pairs.map(m => {
      const tx = adds[m.add] || {}, date = tx.timing && !tx.timing.early ? tx.timing.day : m.date;
      const until = txOf(plan, 'drop').find(t => t.player === m.add)?.date;   // dropped again this week: only the nights he is mine
      return { id: m.add, date, link: linkTo(m.add, m.drop), at: tx.timing?.early ? '' : tx.timing?.by || '', due: dueText(tx.timing), bid: tx.bid, gain: m.gain, title: titleOf(m.add, m.drop || null), add: info(plan.view, m.add), drop: m.drop && info(plan.view, m.drop),
        waiver: tx.bid && !tx.timing ? m.date : null, days: daysLeft.filter(d => d >= date && (!until || d < until)), next: until ? null : stripNext, gone: { days: daysLeft.filter(d => d >= date), next: stripNext }, keep: m.drop && keepOf(m.drop),
        others: m.alternatives.map(a => ({ name: a.name, link: linkTo(a.name, m.drop), p: info(plan.view, a.name), diff: a.win_chance - plan.plan.win_chance })) };
    });
  };
  const claimMoves = () => {
    const v = card, thisWeek = claimWeek === week, days = (thisWeek ? daysLeft : stripNext.days).filter(d => d >= claim.date);
    const open = racing && now.getTime() >= resets;
    return [{ id: claim.add, date: !racing ? claim.due : open ? today : claimWeek, at: '', backup, link: linkTo(claim.add, claim.drop),
      due: racing ? (open ? 'Now' : resetText(card.resets)) : claim.by ? dueText({ by: claim.by }) : '', gain: claim.win_chance - base, add: info(v, claim.add), drop: claim.drop && info(v, claim.drop),
      days, next: thisWeek ? stripNext : null, gone: { days, next: thisWeek ? stripNext : null },
      keep: claim.drop && { line: `${claim.instead ? `drops ${claim.instead.drop} instead` : 'no claim then'}, ${change((claim.instead?.win_chance ?? base) - claim.win_chance)}`,
        run: () => setKept([...kept, claim.drop]) },
      others: claims.map(claimOf).filter(c => c && c.add !== claim.add)
        .map(c => ({ name: c.add, p: info(v, c.add), diff: c.win_chance - claim.win_chance, onPick: () => setCandidate(c.add) })) }];
  };
  // its button is always the link: sent from here before the reset, it would spend this week's claim
  const aheadMove = ahead1 && { id: `reset ${ahead1.add}`, date: nextWeek, at: '', due: resetText(aheadCard.resets), backup: aheadClaims[1]?.add, link: platformLink(league?.settings, data.yahoo_ids, ahead1.add, onMine(ahead1.drop)),
    gain: ahead1.win_chance - aheadCard.win_chance, add: info(aheadCard, ahead1.add), drop: ahead1.drop && info(aheadCard, ahead1.drop), days: stripNext.days, next: null, gone: { days: stripNext.days, next: null },
    others: aheadClaims.slice(1).map(c => ({ name: c.add, p: info(aheadCard, c.add), diff: c.win_chance - ahead1.win_chance })) };
  const moves = points ? (plan ? planMoves() : []) : claim ? claimMoves() : [];
  // Drops no pickup takes the spot of: a player back from IL that day does (the plan names no pairs: in its order), else a line of their own.
  // One dropped out of an IL slot (the plan's own IL moves before that day counted) frees no spot for him.
  const paired = new Set(pairs.map(m => m.drop));
  const free = txOf(plan, 'drop').filter(t => !paired.has(t.player)).map(t => ({ name: t.player, title: titleOf(null, t.player), date: t.date }));
  const inIl = (name, date) => {
    const last = [...txOf(plan, 'il_in').map(t => ({ ...t, il: true })), ...txOf(plan, 'il_out')].filter(t => t.player === name && t.date < date).sort((a, b) => a.date.localeCompare(b.date)).pop();
    return last ? !!last.il : data.il.includes(name);
  };
  const back = txOf(plan, 'il_out').map(t => {
    const i = free.findIndex(d => d.date === t.date && !inIl(d.name, d.date));
    return { name: t.player, text: 'back', date: t.date, drop: i < 0 ? null : free.splice(i, 1)[0] };
  });
  const side = !plan ? [] : [...back, ...txOf(plan, 'il_in').map(t => ({ name: t.player, text: 'to IL', date: t.date })), ...free.map(d => ({ ...d, text: 'drop' }))];
  if (!plan && roster.il_slots > data.il.length) data.roster.filter(n => OUT_STATUS.includes(data.injury[n])).forEach(n => side.push({ name: n, text: 'out: to IL', date: today }));
  const claimLater = !points && claimWeek !== week && !racing, dueNow = claimLater ? [] : moves;   // next week's claim opens under Next week, until it is a race
  // each line carries its own date; "Now" and a race for the reset ("Sun midnight") say it all themselves
  const dayOf = (date) => (date === progress.today ? 'Today' : dayDate(date));
  const slip = (n) => ({ ...n, day: dayOf(n.date), days: daysLeft.filter(d => d >= n.date), next: stripNext,
    p: ['back', 'drop'].includes(n.text) ? info(plan?.view, n.name) : null, drop: n.drop && { ...n.drop, p: info(plan?.view, n.drop.name) } });
  const byDue = (a, b) => a.date.localeCompare(b.date) || a.at.localeCompare(b.at) || (b.title || 0) - (a.title || 0) || (b.gain || 0) - (a.gain || 0);
  const items = [...[...dueNow].sort(byDue).map(m => ({ date: m.date, m: { ...m, day: racing || m.due === 'Now' ? null : dayOf(m.date) } })), ...side.map(n => ({ date: n.date, n: slip(n) })), ...(aheadMove ? [{ date: nextWeek, m: aheadMove }] : [])]
    .sort((a, b) => a.date.localeCompare(b.date));   // a day's pickups before its other lines
  const planDays = (p) => (p?.days || []).map(d => {
    const names = (type) => d.transactions.filter(t => t.type === type).map(t => t.player);
    return { date: d.date, adds: names('add').map(n => info(p.view, n)), drops: names('drop').map(n => info(p.view, n)), back: names('il_out'), il: names('il_in') };
  }).filter(d => d.adds.length || d.drops.length || d.back.length || d.il.length);
  const left = data.claims_left ?? 0;
  const waiting = points ? !held.settled && !plan && !held.plan : !picks || (guillotine && !stage);
  const strips = { points, stripDays: ahead, teamDays: Object.fromEntries(Object.keys({ ...data.team_days, ...next?.team_days }).map(t => [t, plays(t)])) };
  const over = progress.today > data.week_end;   // a finished week has no moves
  // shown where the pick would be: under Moves once its week is here or the reset is close, else under Next week
  const bids = holding && picks?.week_start === claimWeek ? picks.claims : null;   // the full ranking, not the stage plan's few
  const hold = holding ? <Hold text={`Hold for the ${clockTime(card.hold).replace(':00', '')} bids`} price={bids?.price}
    targets={(bids?.claims || []).filter(c => c.on_waivers).slice(0, 5).map(c => {
      const best = c.drops.filter(d => !kept.includes(d.drop))[0];
      return best && { add: c.add, drop: best.drop, link: platformLink(league?.settings, data.yahoo_ids, c.add, best.drop), gain: best.win_chance - bids.win_chance };
    }).filter(Boolean)} /> : null;
  const holdNow = holding && (claimWeek === week || now.getTime() >= Date.parse(card.resets) - 2 * DAY_MS);
  const movesSection = !over && (
    <Moves kept={kept} onUndo={(n) => setKept(kept.filter(k => k !== n))}
      items={items} {...strips}
      loading={waiting && (left > 0 || (!points && daysLeft.length <= 2))} error={held.error || picks?.error || (held.plan && !held.plan.supported ? held.plan.reason : null)}
      warnings={plan?.warnings || []} hold={holdNow ? hold : null} />
  );
  const later = planDays(planNext);
  const nextMoves = hold && !holdNow ? hold : later.length ? <PlanDays days={later} /> : claimLater && moves.length ? moves.map(m => <Move key={m.id} m={{ ...m, day: dayDate(m.date) }} {...strips} />) : null;

  // ---- roster
  const when = (type, name) => [...txOf(plan, type), ...txOf(planNext, type)].find(t => t.player === name)?.date
    || (!points && type === 'drop' && claim?.drop === name ? claim.date : null);
  const values = (name) => (!points ? null : Object.fromEntries(nights.flatMap(n => {
    const p = n.mine.players.find(x => x.name === name);
    return p ? [[n.date, Math.round(p.pts)]] : n.mine.sit.includes(name) ? [[n.date, '–']] : [];
  })));
  const say = (d) => (d < split || !split ? dayShort(d) : dayDate(d));
  const own = [...data.roster, ...data.il].map(name => {
    const il = data.il.includes(name), drop = when('drop', name), back = when('il_out', name), status = data.injury[name];
    const move = moves.find(m => m.drop?.name === name), gone = move?.date || drop;
    return { name, avg: people[name]?.[2], il, leaving: !!gone, locked: data.undroppable.includes(name) || kept.includes(name), fixed: data.undroppable.includes(name) && !onEditLeague,
      note: [il ? 'IL' : OUT_STATUS.includes(status) ? 'out' : status ? 'questionable' : '', back && `back ${say(back)}`, gone && `drop ${say(gone)}`].filter(Boolean).join(', '),
      plays: plays(people[name]?.[0]).filter(d => (!il || (back && d >= back)) && (!gone || d < gone)), values: values(name) };
  }).sort((a, b) => a.il - b.il || (b.avg ?? 0) - (a.avg ?? 0));
  const coming = moves.map(m => {
    const drop = when('drop', m.id);
    return { name: m.id, add: true, avg: people[m.id]?.[2], note: `add ${say(m.date)}${drop ? `, drop ${say(drop)}` : ''}`, plays: plays(m.add.team).filter(d => d >= m.date && (!drop || d < drop)), values: values(m.id) };
  });
  const isNew = (name, date) => moves.some(m => m.id === name && date >= m.date) || txOf(planNext, 'add').some(t => t.player === name && date >= t.date);
  const due = [...moves.map(m => m.date), ...txOf(planNext, 'add').map(t => t.date)];

  const format = (key, value) => {
    if (value == null) return '-';
    if (labels[key]?.percent) return value.toFixed(3).replace(/^0/, '');
    return key === 'WIN%' ? value.toFixed(1) : String(Math.round(value));
  };
  return (
    <div className="mx">
      <RosterStatus key={synced} />
      {problem}
      <div className="mx-cols">
        <div>
          <ThisWeek format={format} m={{ ...top, fresh, now: fresh ? top.projected : top.started, days: view1?.days, notes }} stage={showNext ? null : stageRow} />
          {showNext && second ? <NextWeek m={second} stage={last ? null : stageRow}>{nextMoves}</NextWeek>
            : nextMoves && <div className="mx-top mx-quiet mx-plan"><span className="mx-cap">Next week</span>{nextMoves}</div>}
          {last && <NextWeek m={last} label={`Week ${at + 3}`} stage={stageRow} />}
          {movesSection}
        </div>
        <div className="mx-side2">
          <section aria-label="Lineup">
            {/* category leagues: tonight's games only, no heading, night strip or counts (owner, 2026-12-30) */}
            {points && <><h3 className="mx-head"><b>Lineup</b></h3><Calendar nights={nights} selected={selected?.date} onSelect={setNight} due={due} /></>}
            {selected && <h4 className="mx-when">{selected.date === progress.today ? 'Tonight' : selected.date < today ? 'Last night' : dayLong(selected.date)}</h4>}
            {selected && <Night night={selected} who={selected.next ? second?.who : top.who} go={(selected.next ? second : top)?.go} points={points} today={progress.today || ''} slots={slots} isNew={isNew} />}
          </section>
          <section aria-label="Roster">
            <h3 className="mx-head"><b>Roster</b></h3>
            <Roster rows={[...coming, ...own]} days={ahead} split={split} onLock={toggleLock} />
            <FindFreeAgent names={data.free_agents} people={people} days={ahead} split={split} plays={plays} linkTo={(name) => platformLink(league?.settings, data.yahoo_ids, name)} />
            {controls}
          </section>
        </div>
      </div>
    </div>
  );
};

export default LineupOptimizer;

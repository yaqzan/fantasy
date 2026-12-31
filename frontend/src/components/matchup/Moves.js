import React, { useEffect, useState } from 'react';
import { PlayerName } from '../PlayerCard';
import WaiverChip from '../WaiverChip';
import { submitMove } from './platformLink';
import { aura, clockTime, Cup, dayDate, dayShort, Dot, Hurt, Lock, signed, Strip, teamStyle, tone } from './parts';

const SWING = 2;   // under 2 between "sits" and "plays" the teammate is not worth a mark on the night

// A contested add is a FAAB bid (waiver_bids.py): what beats every rival's top bid so far. true = no FAAB synced to price from.
const Bid = ({ bid }) => {
  const priced = typeof bid === 'object';
  return (
    <span className="mx-bid" title={priced ? `Beats every top so far: $${bid.tops} (${bid.by})${bid.left != null ? `, you have $${bid.left}` : ''}` : 'FAAB bid'}>
      {!priced ? 'bid' : bid.bid != null ? `bid $${bid.bid}` : `bid ≤$${bid.tops}`}
    </span>
  );
};

// Out to Yahoo / Fantrax to make the move, or with `link.move` make it from here (platformLink.js). `small`: under an alternative, off
// its name's line; else on the drop's line.
export const Go = ({ link, name, small }) => {
  const [state, setState] = useState('Add');   // the button's word; 'site' = the link after all
  if (!link) return null;
  const look = small ? 'mx-go-small' : 'mx-go';
  if (!link.move || state === 'site') return <a className={look} href={link.url} target="_blank" rel="noreferrer" aria-label={`Add ${name} on ${link.site}`} onClick={(e) => e.stopPropagation()}>Add {'\u2197'}</a>;
  const go = (e) => {
    e.stopPropagation();   // always: a second tap must not close the card under the answer (so aria-disabled, not disabled)
    if (state === 'Add') { setState('\u2026'); submitMove(link.move, link.site).then(setState); }
  };
  return <button type="button" className={look} aria-disabled={state !== 'Add'} aria-label={`${state} ${name}`} onClick={go}>{state}</button>;
};

const Diff = ({ d }) => { const v = Math.round(d * 100); return <span className={tone(v)}>{v ? `${signed(v)}%` : 'same'}</span>; };

const delta = (v) => { const n = Math.round(v); return n ? <em className={n > 0 ? 'mx-up' : 'mx-dn'}>{signed(n)}</em> : null; };

// The night's number (points; minutes in a category league) and the teammate who moves it, if one does.
const read = (night, points) => {
  if (!night) return null;
  const i = points ? 0 : 1, v = points ? night.pts : night.min, w = night.swing;
  return { v, out: night.out, w: !night.out && w && w.sits[i] - w.plays[i] >= SWING ? { ...w, sit: w.sits[i] - v, play: w.plays[i] - v } : null };
};

const Tiles = ({ p, days, points, next }) => (!Object.keys(p.nights).length ? null :
  <span className={`mx-tiles ${days.length > 3 ? 'mx-row' : ''}`}>
    <span className={days.length > 3 ? 'mx-seven' : ''} style={{ '--n': Math.min(7, days.length) }}>
      {days.map(d => {
        const n = read(p.nights[d], points);
        return (
          <span key={d} className={`mx-tile ${!n || n.out ? 'mx-none' : ''}`}>
            <small>{dayShort(d)}{n?.w && <Dot out={n.w.out} />}</small>
            <b>{!n ? '·' : n.out ? 'out' : <>{Math.round(n.v)}{!points && <u>m</u>}</>}</b>
            {n?.w && <span className="mx-swing">{delta(n.w.sit)}{delta(n.w.play)}</span>}
          </span>
        );
      })}
    </span>
    {next && <span className="mx-nextdays"><small>next week</small><Strip days={next.days} plays={next.plays(p.team)} /></span>}
  </span>
);

// His next four games, a day each: this week's lit, then next week's faint (owner, 2026-12-29). The dot: a teammate moves that night.
const SLOTS = 4;
const Days = ({ p, days, points, next }) => {
  if (!p.known) return <span />;
  const now = days.filter(d => p.nights[d] && !p.nights[d].out), later = next ? next.days.filter(d => next.plays(p.team).includes(d)) : [];
  const shown = [...now, ...later].slice(0, SLOTS), soon = shown.slice(now.length), say = (list) => list.map(dayDate).join(', ');
  return (
    <span className="mx-days" role="img" aria-label={`Plays ${say(now) || 'no more this week'}${soon.length ? `; next week ${say(soon)}` : ''}`}>
      {shown.map((d, i) => {
        const w = i < now.length && read(p.nights[d], points).w;
        return <i key={d} className={`${i < now.length ? 'mx-on' : ''} ${i && i === now.length ? 'mx-split' : ''}`}>{dayShort(d).slice(0, 2)}{w && <Dot out={w.out} />}</i>;
      })}
    </span>
  );
};

const status = (r) => [r.injury, r.out ? (r.back ? `back ${dayDate(r.back)}` : 'out') : 'questionable'].filter(Boolean).join(', ');

// Who the dot is and what the two numbers mean, in one line.
const Key = ({ p, days, points }) => {
  if (!p.hurt.length) return null;
  const w = days.map(d => read(p.nights[d], points)?.w).find(Boolean);
  const r = (w && p.hurt.find(h => h.name === w.name)) || p.hurt[0];
  return (
    <span className="mx-key">
      <Dot out={r.out} /><span><b>{r.name}</b> <small>{status(r)}{p.hurt.length > 1 ? ` +${p.hurt.length - 1}` : ''}</small></span>
      {w ? <span className="mx-end">sits {delta(w.sit) || <em>same</em>} plays {delta(w.play) || <em>same</em>}</span>
        : p.up > 0 && <span className="mx-end"><em style={aura(p.up / 4)}>+{Math.round(p.up)} min</em> lately</span>}
    </span>
  );
};

const total = (p, days, points) => {
  if (!p.known) return [];
  const played = days.map(d => p.nights[d]).filter(n => n && !n.out);
  return points ? [Math.round(played.reduce((a, n) => a + n.pts, 0)), 'pts'] : [played.length, `game${played.length === 1 ? '' : 's'}`];
};
const Total = ({ p, days, points }) => {
  if (!Object.keys(p.nights).length) return null;
  const [n, unit] = total(p, days, points);
  return <span className="mx-total"><b>{n}</b> {unit}</span>;
};

const others = (list, days, team_days) => list.map(o => (
  <OtherRow key={o.name} {...o} days={days} plays={(team_days[o.p?.team] || []).concat(o.extra?.[o.p?.team] || [])} />
));
const OtherRow = ({ name, p, diff, days, plays, onPick, link }) => {
  const Row = onPick ? 'button' : 'div';
  return (
    <Row className="mx-other" onClick={onPick}>
      <span className="mx-line"><span className="mx-name">{onPick ? name : <PlayerName name={name} />}</span><small>{p?.positions}</small><Strip days={days} plays={plays} blue /><span className="mx-num"><Diff d={diff} /></span></span>
      {(p?.hurt.length > 0 || link) && <span className="mx-hurts"><span>{p && <Hurt rows={p.hurt} />}</span><Go link={link} name={name} small /></span>}
    </Row>
  );
};

// What the swap does to my title chance over the rest of the season, in points of it. undefined = still being priced.
const Title = ({ t }) => {
  if (t === null) return null;
  const v = Math.round((t || 0) * 1000) / 10;
  return <span className="mx-cupped" title="To win the title: rest of season, this swap alone"><Cup />{t === undefined ? '…' : v ? <em className={tone(v)}>{v > 0 ? '+' : '−'}{Math.abs(v).toFixed(1)}%</em> : '0%'}</span>;
};

// worth its place on a slip: not 0.0
const titled = (t) => !!t && Math.round(t * 1000) !== 0;

// Enter / Space on the block itself, not on a name or link inside it.
const tapped = (open, flip) => ({ role: 'button', tabIndex: 0, 'aria-expanded': open, onClick: flip,
  onKeyDown: (e) => { if ((e.key === 'Enter' || e.key === ' ') && e.target === e.currentTarget) { e.preventDefault(); flip(); } } });

// A line of the timeline in two rows: date and deadline, who comes in over who goes, each with his next games, then the two numbers.
// `wide`: [name, sub] too long for the size the others get. No `day`: the deadline is the date ("Now", "Sun midnight").
const Slip = ({ day, due, name, sub, wide, days, dropDays, top, foot }) => {
  const [head, ...rest] = day ? [day, due] : due.split(' ');
  return (
    <span className="mx-slip">
      <b className={`mx-date ${day ? '' : 'mx-now'}`}>{head}</b><b className={`mx-sname ${wide[0] ? 'mx-tight' : ''}`}>{name}</b>{days || <span />}<span className="mx-right">{top}</span>
      <span className="mx-due">{day ? due : rest.join(' ')}</span><span className={`mx-sdrop ${wide[1] ? 'mx-tight' : ''}`}>{sub}</span>{dropDays || <span />}<small className="mx-right">{foot}</small>
    </span>
  );
};
const tooWide = (name, sub) => [name.length > 19, (sub || '').length > 24];

// One pickup: a slip. Tapped, a card: the player coming in on his team's colour, night by night; under it, dimmer, the one who makes room;
// then who else, and what keeping the dropped player costs (`keep`: {line, run, load}).
export const Move = ({ m, points, stripDays, teamDays }) => {
  const [open, setOpen] = useState(false);
  const load = m.keep?.load;
  useEffect(() => { if (open && load) load(); });   // asked once per set of kept players (loadPlans)
  const { add, drop, days, next } = m;
  const wins = m.gain != null && Math.round(m.gain * 100) >= 1, tap = tapped(open, () => setOpen(!open));
  if (!open) {
    const title = points && titled(m.title) && <Title t={m.title} />;
    const out = drop && `drops ${drop.name}`, win = wins && <em style={aura(m.gain * 100 / 3)}>{signed(m.gain * 100)}%</em>;
    return (
      <div className="mx-move">
        {/* the same element as the open card's: the keyboard keeps its place */}
        <div className="mx-row1" style={teamStyle(add.team)} {...tap}>
          <Slip day={m.day} due={m.due ? m.due.replace('by ', '') : m.bid && <Bid bid={m.bid} />} name={add.name} sub={out} wide={tooWide(add.name, out)}
                days={<Days p={add} days={days} points={points} next={next} />} dropDays={drop && <Days p={drop} days={m.gone.days} points={points} next={m.gone.next} />}
                top={win || title} foot={(win && title) || total(add, days, points).join(' ')} />
          {m.backup && <span className="mx-backup">If he’s gone: {m.backup}</span>}
        </div>
      </div>
    );
  }
  return (
    <div className="mx-move">
      <div className="mx-plain" {...tap}>
        <div className="mx-add" style={teamStyle(add.team)}>
          <span className="mx-ends">
            <span className="mx-due">{m.day ? <><b>{m.day}</b> {m.due}</> : m.due}{m.bid && <Bid bid={m.bid} />}{m.waiver && <WaiverChip day={m.waiver} className="ml-1.5" />}</span>
            <span className="mx-gains">
              {wins && <span><em style={aura(m.gain * 100 / 3)}>{signed(m.gain * 100)}%</em> to win</span>}
              {points && <Title t={m.title} />}
            </span>
          </span>
          <span className="mx-ends"><span className="mx-big"><PlayerName name={add.name} /></span><Total p={add} days={days} points={points} /></span>
          <Tiles p={add} days={days} points={points} next={next} />
          <Key p={add} days={days} points={points} />
          {m.backup && <span className="mx-backup">If he’s gone: <PlayerName name={m.backup} /></span>}
        </div>
        {(drop || m.link) && (
          <div className="mx-drop" style={teamStyle(drop?.team)}>
            <span className="mx-dropline">
              <span className="mx-big">{drop && <><small>drops</small> <PlayerName name={drop.name} /></>}</span>
              {drop && <Total p={drop} days={m.gone.days} points={points} />}
              <Go link={m.link} name={add.name} />
            </span>
            {drop && <Tiles p={drop} days={m.gone.days} points={points} next={m.gone.next} />}
          </div>
        )}
      </div>
      <div className="mx-under">
        {m.others.length > 0 && <><small>Or add instead</small>{others(m.others, stripDays, teamDays)}</>}
        {drop && m.keep && (
          <button className="mx-keep" onClick={m.keep.run}><Lock /><span><b>Keep {drop.name}</b><small>{m.keep.line}</small></span></button>
        )}
      </div>
    </div>
  );
};

// A player who changes place without a pickup, a slip in his day. Back from injury: his chance to play that night, who makes room, and
// tapped, the chance each night. The points are those of the nights the plan counts.
const Line = ({ n, points }) => {
  const [open, setOpen] = useState(false);
  const { p, days, next } = n, nights = Object.entries(p?.nights || {}).filter(([, x]) => x.chance != null), first = nights.find(([d, x]) => d >= n.date && !x.out);
  const title = n.drop ? n.drop.title : n.text === 'drop' ? n.title : null, can = nights.length > 0;
  const Name = can && !open ? ({ name }) => name : PlayerName;   // closed, a tap on the name opens the line
  return (
    <div className="mx-move mx-row1 mx-side1" {...(can ? tapped(open, () => setOpen(!open)) : {})}>
      <Slip day={n.day} name={<Name name={n.name} />} sub={n.drop ? <>back, drops <Name name={n.drop.name} /></> : n.text} wide={tooWide(n.name, n.drop && `back, drops ${n.drop.name}`)}
            days={p && <Days p={p} days={days} points={points} next={next} />} dropDays={n.drop && <Days p={n.drop.p} days={days} points={points} next={next} />}
            top={first ? `${Math.round(first[1].chance * 100)}%` : null} foot={titled(title) ? <Title t={title} /> : p && points ? total(p, days, points).join(' ') : null} />
      {open && (
        <span className="mx-chances">
          {nights.map(([d, x]) => <span key={d} className={x.out ? '' : 'mx-strong'}>{dayShort(d)} {x.chance ? `${Math.round(x.chance * 100)}%` : 'out'}</span>)}
          {titled(title) && points && <span className="mx-end">{total(p, days, points).join(' ')}</span>}
        </span>
      )}
    </div>
  );
};

const Names = ({ list, sign, cls }) => list.map(p => (
  <span key={p.name}><span className={cls}>{sign} <PlayerName name={p.name} /></span> <Hurt rows={sign === '+' ? p.hurt : []} /></span>
));

// Next week's plan, a line a day.
export const PlanDays = ({ days }) => days.map(d => (
  <div key={d.date} className="mx-later">
    <b>{dayDate(d.date)}</b>
    <span>
      <Names list={d.adds} sign="+" cls="mx-in" />
      {d.back.map(n => <span key={n} className="mx-strong"><PlayerName name={n} /> back</span>)}
      {d.il.map(n => <span key={n}><PlayerName name={n} /> to IL</span>)}
      <Names list={d.drops} sign="−" />
    </span>
  </div>
));

const Loading = () => <div className="mx-wait" role="status" aria-label="Loading" />;

// A guillotine stage's first week: the wait, then who to bid on. `targets`: [{add, drop, gain}]; `price`: waiver_bids.prices. `tops`
// beats the smaller of each rival's balance and biggest bid (he can still go higher). Capped at my balance it is no price to quote.
export const Hold = ({ text, targets, price }) => (
  <div className="mx-idle">
    <p>{text}</p>
    {targets.map(t => (
      <div key={t.add} className="mx-target">
        <span><b><PlayerName name={t.add} /></b>{t.drop && <small> drops <PlayerName name={t.drop} /></small>}</span>
        {Math.round(t.gain * 100) >= 1 && <span><em>{signed(t.gain * 100)}%</em> to win</span>}
        <Go link={t.link} name={t.add} small />
      </div>
    ))}
    {targets.length > 0 && price?.left != null && (
      <p><small>{price.tops < price.left ? `$${price.tops} beats what rivals have paid and can still pay · you have $${price.left}` : `your $${price.left} may not beat ${price.by}`}</small></p>
    )}
  </div>
);

// This week's moves, soonest first, each with its own date: no day headers (owner, 2026-12-29). `items`: [{m} | {n}], a slip
// each. `hold`: the bid card. No move, no section: a warning alone never opens it (owner, 2026-12-27).
const Moves = ({ items, kept, onUndo, points, stripDays, teamDays, loading, error, warnings, hold }) => {
  if (!items.length && !kept.length && !loading && !error && !hold) return null;
  return (
    <section aria-label="Moves" className="mx-moves">
      <h3 className="mx-head"><b>Moves</b></h3>
      {kept.map(n => <button key={n} className="mx-kept" onClick={() => onUndo(n)}><Lock closed />{n} kept<span>undo</span></button>)}
      {error && <p className="mx-warn">{error}</p>}
      {loading && <Loading />}
      {items.map(x => (x.m ? <Move key={x.m.id} m={x.m} points={points} stripDays={stripDays} teamDays={teamDays} />
        : <Line key={x.n.name + x.n.text} n={x.n} points={points} />))}
      {!loading && hold}
      {warnings.map(w => <p key={w} className="mx-warn">{w}</p>)}
    </section>
  );
};

export const dueText = (timing) => (!timing ? '' : timing.early ? 'Now' : timing.by ? `by ${clockTime(timing.by).replace(':00', '')}` : '');
// The weekly claim reset in the viewer's time: midnight reads as the night before ("Sun midnight").
export const resetText = (iso) => {
  const at = new Date(iso), midnight = !at.getHours() && !at.getMinutes();
  if (midnight) at.setDate(at.getDate() - 1);
  return `${at.toLocaleDateString('en-US', { weekday: 'short' })} ${midnight ? 'midnight' : clockTime(iso)}`;
};
export default Moves;

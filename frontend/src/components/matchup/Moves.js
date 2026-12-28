import React, { useEffect, useState } from 'react';
import { PlayerName } from '../PlayerCard';
import WaiverChip from '../WaiverChip';
import { aura, Chevron, clockTime, Cup, dayDate, dayLong, dayShort, Dot, Hurt, Lock, signed, Strip, teamStyle, tone } from './parts';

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

// Out to Yahoo / Fantrax to make the move (platformLink.js). `small`: under an alternative, off its name's line.
const Go = ({ link, name, small }) => (!link ? null : (
  <a className={small ? 'mx-go-small' : 'mx-go'} href={link.url} target="_blank" rel="noreferrer" aria-label={`Add ${name} on ${link.site}`}>
    {small ? 'Add \u2197' : `Add on ${link.site} \u2197`}
  </a>
));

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

const Total = ({ p, days, points }) => {
  if (!Object.keys(p.nights).length) return null;
  const played = days.map(d => p.nights[d]).filter(n => n && !n.out);
  return <span className="mx-total"><b>{points ? Math.round(played.reduce((a, n) => a + n.pts, 0)) : played.length}</b> {points ? 'pts' : `game${played.length === 1 ? '' : 's'}`}</span>;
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

// One pickup: the player coming in on his team's colour, night by night; under it, dimmer, the one who makes room. Tapped: who else, and
// what keeping the dropped player costs (`keep`: {line, run, load}).
export const Move = ({ m, points, stripDays, teamDays }) => {
  const [open, setOpen] = useState(false);
  const load = m.keep?.load;
  useEffect(() => { if (open && load) load(); });   // asked once per set of kept players (loadPlans)
  const { add, drop, days, next } = m;
  return (
    <div className="mx-move">
      <div role="button" tabIndex={0} aria-expanded={open} className="mx-plain" onClick={() => setOpen(!open)}
           onKeyDown={(e) => { if ((e.key === 'Enter' || e.key === ' ') && e.target === e.currentTarget) { e.preventDefault(); setOpen(!open); } }}>
        <div className="mx-add" style={teamStyle(add.team)}>
          <span className="mx-ends">
            <span className="mx-due">{m.due}{m.bid && <Bid bid={m.bid} />}{m.waiver && <WaiverChip day={m.waiver} className="ml-1.5" />}</span>
            <span className="mx-gains">
              {m.gain != null && Math.round(m.gain * 100) >= 1 && <span><em style={aura(m.gain * 100 / 3)}>{signed(m.gain * 100)}%</em> to win</span>}
              {points && <Title t={m.title} />}
            </span>
          </span>
          <span className="mx-ends"><span className="mx-big"><PlayerName name={add.name} /></span><Total p={add} days={days} points={points} /></span>
          <Tiles p={add} days={days} points={points} next={next} />
          <Key p={add} days={days} points={points} />
          {m.backup && <span className="mx-backup">If he’s gone: <PlayerName name={m.backup} /></span>}
        </div>
        {drop && (
          <div className="mx-drop" style={teamStyle(drop.team)}>
            <span className="mx-ends"><span className="mx-big"><small>drops</small> <PlayerName name={drop.name} /></span><Total p={drop} days={days} points={points} /></span>
            <Tiles p={drop} days={days} points={points} next={next} />
          </div>
        )}
        <span className="mx-more"><Chevron open={open} /></span>
      </div>
      <Go link={m.link} name={add.name} />
      {open && (
        <div className="mx-under">
          {m.others.length > 0 && <><small>Or add instead</small>{others(m.others, stripDays, teamDays)}</>}
          {drop && m.keep && (
            <button className="mx-keep" onClick={m.keep.run}><Lock /><span><b>Keep {drop.name}</b><small>{m.keep.line}</small></span></button>
          )}
        </div>
      )}
    </div>
  );
};

// A player who changes place without a pickup, a line in his day. Back from injury: who makes room, and tapped, his chance to play each
// night and the points of those the plan counts.
const Line = ({ n }) => {
  const [open, setOpen] = useState(false);
  const nights = Object.entries(n.nights || {}).filter(([, x]) => x.chance != null);
  const pts = nights.reduce((a, [d, x]) => a + (x.out || d < n.date ? 0 : x.pts || 0), 0);
  const tap = nights.length ? { role: 'button', tabIndex: 0, 'aria-expanded': open, onClick: () => setOpen(!open),
    onKeyDown: (e) => { if ((e.key === 'Enter' || e.key === ' ') && e.target === e.currentTarget) { e.preventDefault(); setOpen(!open); } } } : {};
  return (
    <div className={`mx-il ${nights.length ? 'mx-tap' : ''}`} {...tap}>
      <span className="mx-ilrow">
        <span><b><PlayerName name={n.name} /></b> {n.text}{n.text === 'drop' && <> <Title t={n.title} /></>}</span>
        {n.drop && <span className="mx-end">drops <PlayerName name={n.drop.name} /> <Title t={n.drop.title} /></span>}
      </span>
      {open && (
        <span className="mx-ilrow mx-chances">
          {nights.map(([d, x]) => <span key={d} className={x.out ? '' : 'mx-strong'}>{dayShort(d)} {x.chance ? `${Math.round(x.chance * 100)}%` : 'out'}</span>)}
          {pts > 0 && <span className="mx-end">{Math.round(pts)} pts</span>}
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

// This week's moves by the day they are due. `groups`: [{date, moves, notes}]; `hold`: the bid card. No move, no section: a warning
// alone never opens it (owner, 2026-12-27).
const Moves = ({ groups, kept, onUndo, points, stripDays, teamDays, loading, error, warnings, hold }) => {
  if (!groups.length && !kept.length && !loading && !error && !hold) return null;
  return (
    <section aria-label="Moves" className="mx-moves">
      <h3 className="mx-head"><b>Moves</b></h3>
      {kept.map(n => <button key={n} className="mx-kept" onClick={() => onUndo(n)}><Lock closed />{n} kept<span>undo</span></button>)}
      {error && <p className="mx-warn">{error}</p>}
      {loading && <Loading />}
      {groups.map(g => (
        <div key={g.date} className="mx-day">
          <h4 className={g.moves.length || g.notes.length ? '' : 'mx-idle'}><b>{g.title || dayLong(g.date)}</b>{!g.moves.length && !g.notes.length && <span>nothing due</span>}</h4>
          {g.notes.map(n => <Line key={n.name + n.text} n={n} />)}
          {g.moves.map(m => <Move key={m.id} m={m} points={points} stripDays={stripDays} teamDays={teamDays} />)}
        </div>
      ))}
      {!loading && hold}
      {warnings.map(w => <p key={w} className="mx-warn">{w}</p>)}
    </section>
  );
};

export const dueText = (timing) => (!timing ? '' : timing.early ? 'now' : timing.by ? `by ${clockTime(timing.by)}` : '');
// The weekly claim reset in the viewer's time: midnight reads as the night before ("Sun midnight").
export const resetText = (iso) => {
  const at = new Date(iso), midnight = !at.getHours() && !at.getMinutes();
  if (midnight) at.setDate(at.getDate() - 1);
  return `${at.toLocaleDateString('en-US', { weekday: 'short' })} ${midnight ? 'midnight' : clockTime(iso)}`;
};
export default Moves;

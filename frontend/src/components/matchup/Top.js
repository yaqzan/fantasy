import React, { useState } from 'react';
import { dayTone, lamp, pctText, signed, tone, aura } from './parts';

const whole = (v) => Math.round(v).toLocaleString('en-US');

// One bar a team, one segment a day as wide as its points (category leagues: its games), but never narrower than its number (the stylesheet's
// min-width; a day of no points is just that number): toned by the day against its projection, plain where the games are still to come. Both
// bars end at the projected total, so the finish shows who is ahead.
const Race = ({ days, who, points }) => {
  const rows = ['mine', 'theirs'].filter(k => days.some(d => d[k])).map(k => {
    const parts = days.map(d => { const c = d[k]; return points ? { ...c, done: c.got, next: c.left } : { ...c, done: c.games, next: c.left_games }; });
    const sum = (f) => parts.reduce((a, p) => a + f(p), 0);
    return { k, parts, done: sum(p => p.done), total: sum(p => p.done + p.next), over: sum(p => (p.exp ? p.got - p.exp : 0)) };
  });
  const top = Math.max(1, ...rows.map(r => r.total));
  return rows.map(r => (
    <div key={r.k} className="mx-race">
      <div><span>{r.k === 'mine' ? 'You' : who}</span>
        <span>{!points ? `${r.done} of ${r.total} games` : r.done > 0 && <><em className={tone(Math.round(r.over))}>{signed(r.over)}</em> v projected so far</>}</span></div>
      <div className="mx-bar" style={{ width: `${Math.max(0, r.total) / top * 100}%` }}>
        {r.parts.map((p, i) => (p.done > 0 || (points && p.exp > 0)) && (
          <i key={`d${i}`} style={{ flexGrow: Math.max(0, p.done), background: dayTone(p.got, p.exp) }}>
            {points ? p.exp > 0 && signed(p.got - p.exp) : p.done}
          </i>
        ))}
        {r.parts.map((p, i) => p.next > 0 && <i key={`n${i}`} className="mx-next" style={{ flexGrow: p.next }} />)}
      </div>
    </div>
  ));
};

const Side = ({ name, value, other, sub, points }) => (
  <div className="mx-side">
    <span>{name}</span>
    <b className={`${other != null && value < other ? 'mx-lo' : ''} ${points && value >= 1000 ? 'mx-wide' : ''}`}>{points || Number.isInteger(value) ? whole(value) : value.toFixed(1)}</b>
    {sub && <small>{sub}</small>}
  </div>
);

// My side without the moves: the big numbers have them in. Nothing when they change neither number.
const Before = ({ m }) => {
  if (!m.before) return null;
  const proj = (v) => (m.points ? whole(v) : v.toFixed(1)), pct = (v) => (v == null ? '' : pctText(v));
  if (proj(m.before.projected) === proj(m.projected[0]) && pct(m.before.chance) === pct(m.chance)) return null;
  return <span className="mx-before">Before moves <b>{proj(m.before.projected)}</b> projected{m.before.chance != null && <>, <b>{pct(m.before.chance)}</b> to win</>}</span>;
};

// The categories as tiles, your chance in each; tapped, both sides' numbers.
const Categories = ({ cats, quiet, format }) => {
  const [numbers, setNumbers] = useState(false);
  const show = numbers && !quiet;
  const grid = (
    <span className={`mx-cats ${quiet ? 'mx-small' : ''}`} style={{ '--n': Math.ceil(cats.length / 2) }}>
      {cats.map(c => (
        <span key={c.key} className="mx-tile">
          <small>{c.label}</small>
          {show ? <><b>{format(c.key, c.mine)}</b><b className="mx-lo">{format(c.key, c.theirs)}</b></>
            : <b style={quiet ? undefined : aura((c.chance * 100 - 50) / 22)}>{Math.round(c.chance * 100)}<u>%</u></b>}
        </span>
      ))}
    </span>
  );
  return quiet ? grid : <button className="mx-plain" onClick={() => setNumbers(!numbers)} aria-expanded={numbers} aria-label={numbers ? 'Show chances' : 'Show numbers'}>{grid}</button>;
};

// This week: both scores, the chance between them in the light the odds throw, the week as a race.
export const ThisWeek = ({ m, format }) => {
  const light = m.chance == null ? { a: 0 } : lamp(m.chance);
  const { a, colour } = light;
  const text = m.chance == null ? '' : pctText(m.chance);
  const proj = (v) => (m.fresh ? 'projected' : `${m.points ? whole(v) : v.toFixed(1)} projected`);
  return (
    <section aria-label="This week" className="mx-top" style={a ? {
      backgroundImage: `radial-gradient(${55 + 45 * a}% ${70 + 50 * a}% at 50% 26%, rgb(${colour} / ${0.4 * a}), rgb(${colour} / ${0.1 * a}) 55%, transparent 82%)` } : undefined}>
      <div className="mx-v">
        <Side name="You" value={m.now[0]} other={m.now[1]} sub={proj(m.projected[0])} points={m.points} />
        {m.chance != null && (
          <div className="mx-odds">
            <b className={text.length > 3 ? 'mx-long' : ''} style={a ? {
              color: `color-mix(in srgb, rgb(${colour}) ${Math.round(78 * a)}%, rgb(var(--white)))`, textShadow: `0 0 ${Math.round(8 + 20 * a)}px rgb(${colour} / ${0.85 * a})` } : undefined}>{text}</b>
            <small>to win</small>
          </div>
        )}
        {m.now[1] != null ? <Side name={m.who} value={m.now[1]} other={m.now[0]} sub={proj(m.projected[1])} points={m.points} /> : <div className="mx-side"><span>{m.who}</span></div>}
      </div>
      <Before m={m} />
      {m.days && <div className="mx-week"><Race days={m.days} who={m.who} points={m.points} /></div>}
      {m.cats && <Categories cats={m.cats} format={format} />}
      {m.notes?.length > 0 && <p className="mx-note">{m.notes.join(' · ')}</p>}
    </section>
  );
};

// Next week, quieter: two rosters on paper. Category leagues open to the chance in each category.
export const NextWeek = ({ m, stage }) => {
  const [open, setOpen] = useState(false);
  const body = (
    <>
      <span className="mx-cap">Next week, projected</span>
      <span className="mx-v">
        <Side name="You" value={m.projected[0]} other={m.projected[1]} points={m.points} />
        {m.chance != null && <span className="mx-odds"><b>{pctText(m.chance)}</b></span>}
        {m.projected[1] != null ? <Side name={m.who} value={m.projected[1]} other={m.projected[0]} points={m.points} /> : <span className="mx-side"><span>{m.who}</span></span>}
      </span>
      <Before m={m} />
      {open && m.cats && <Categories cats={m.cats} quiet />}
    </>
  );
  return (
    <section aria-label="Next week" className="mx-top mx-quiet">
      {m.cats ? <button className="mx-plain" onClick={() => setOpen(!open)} aria-expanded={open}>{body}</button> : body}
      {stage && (
        <div className="mx-key">
          {stage.after && <span>Week {stage.after.week} v {stage.after.who} <b>{pctText(stage.after.chance)}</b></span>}
          {stage.cut != null && <span className="mx-end">cut after {stage.ends} <b className="mx-dn">{pctText(stage.cut)}</b></span>}
        </div>
      )}
    </section>
  );
};

// My chance of the title, this week's moves made (title_odds.py: the rest of the season). Priced behind the plan, ~40 s the first time: … till then.
export const TitleChance = ({ base, after }) => {
  const pct = (v) => `${(v * 100).toFixed(1)}%`;
  return (
    <section aria-label="Title" className="mx-top mx-quiet mx-ends">
      <span>To win the title</span>
      {base == null ? <b>…</b> : <span>{pct(base) !== pct(after) && <small>{pct(base)} before moves </small>}<b>{pct(after)}</b></span>}
    </section>
  );
};

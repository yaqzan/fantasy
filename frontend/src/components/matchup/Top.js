import React, { useState } from 'react';
import { dayTone, lamp, pctText, signed, tone, aura, Arrow, Chevron, TeamName } from './parts';

const whole = (v) => Math.round(v).toLocaleString('en-US');

// The week's race, a bar a team, under its name.
const sides = (days) => ['mine', 'theirs'].filter(k => days.some(d => d[k]));
const RaceName = ({ k, who, go }) => <TeamName open={go[k === 'mine' ? 0 : 1]}>{k === 'mine' ? 'You' : who}</TeamName>;

// Points leagues: one segment a day as wide as its points, but never narrower than its number (the stylesheet's min-width; a day of no
// points is just that number): toned by the day against its projection, plain where the games are still to come. Both bars end at the
// projected total, so the finish shows who is ahead.
const Race = ({ days, who, go }) => {
  const rows = sides(days).map(k => {
    const parts = days.map(d => d[k]), sum = (f) => parts.reduce((a, p) => a + f(p), 0);
    return { k, parts, done: sum(p => p.got), total: sum(p => p.got + p.left), over: sum(p => (p.exp ? p.got - p.exp : 0)) };
  });
  const top = Math.max(1, ...rows.map(r => r.total));
  return rows.map(r => (
    <div key={r.k} className="mx-race">
      <div><RaceName k={r.k} who={who} go={go} />
        <span>{r.done > 0 && <><em className={tone(Math.round(r.over))}>{signed(r.over)}</em> v projected so far</>}</span></div>
      <div className="mx-bar" style={{ width: `${Math.max(0, r.total) / top * 100}%` }}>
        {r.parts.map((p, i) => (p.got > 0 || p.exp > 0) && (
          <i key={`d${i}`} style={{ flexGrow: Math.max(0, p.got), background: dayTone(p.got, p.exp) }}>{p.exp > 0 && signed(p.got - p.exp)}</i>
        ))}
        {r.parts.map((p, i) => p.left > 0 && <i key={`n${i}`} className="mx-next" style={{ flexGrow: p.left }} />)}
      </div>
    </div>
  ));
};

// How strongly a category shows: faint once safe either way, full at a coin flip.
const contest = (p) => 0.16 + 0.84 * (1 - Math.abs(p - 0.5) * 2) ** 0.9;

// Category leagues (owner, 2026-12-31, "two bars"): each category is a piece as wide as that team's chance to take it, surest first, so
// a bar's length is the categories they should get. The mark is half of them. Named on the favoured side. Games played / left beside it.
const CategoryRace = ({ days, cats, who, go }) => sides(days).map(k => {
  const done = days.reduce((a, d) => a + d[k].games, 0), left = days.reduce((a, d) => a + d[k].left_games, 0);
  const pieces = (cats || []).map(c => ({ ...c, p: k === 'mine' ? c.chance : 1 - c.chance })).sort((a, b) => b.p - a.p);
  const expected = pieces.reduce((a, c) => a + c.p, 0);
  return (
    <div key={k} className="mx-race">
      <div><RaceName k={k} who={who} go={go} />
        <span>{`${done}/${done + left}${left > 0 ? ` (${left} game${left === 1 ? '' : 's'} left)` : ''}`}</span></div>
      {pieces.length > 0 && (
        <div className={`mx-catbar ${pieces.length > 9 ? 'mx-dense' : ''}`} role="img" aria-label={`${expected.toFixed(1)} of ${pieces.length} categories`}>
          {pieces.map(c => (
            <i key={c.key} style={{ width: `${c.p / pieces.length * 100}%`, background: `color-mix(in srgb, var(${k === 'mine' ? '--mx-over' : '--mx-under'}) ${Math.round(contest(c.p) * 100)}%, transparent)`,
              color: `rgb(var(--white) / ${Math.max(0.55, contest(c.p)).toFixed(2)})` }}>{c.p >= 0.5 && c.label}</i>
          ))}
          <span className="mx-finish" />
        </div>
      )}
    </div>
  );
});

// A side's name, its title chance in brackets once priced (title_odds.py, my moves of this week made; owner, 2026-12-29).
const Named = ({ name, title, open }) => (title == null ? <TeamName open={open}>{name}</TeamName>
  : <TeamName open={open}><span className="mx-named"><span>{name}</span><small title="To win the title">({(title * 100).toFixed(1)}%)</small></span></TeamName>);

// `picks`: the pickups the team has left (null = not known, or the week is over).
const Side = ({ name, title, value, other, sub, picks, left, points, open }) => (
  <div className="mx-side">
    <Named name={name} title={title} open={open} />
    <b className={`${other != null && value < other ? 'mx-lo' : ''} ${points && value >= 1000 ? 'mx-wide' : ''}`}>{points || Number.isInteger(value) ? whole(value) : value.toFixed(1)}</b>
    {sub && <small>{sub}</small>}
    {picks != null && <small className={`mx-picks ${picks ? '' : 'mx-none'}`}>{picks} pickup{picks === 1 ? '' : 's'}{left ? ' left' : ''}</small>}
  </div>
);

// What a chance was before the moves, under it: "↑ from 47%". Nothing when the moves don't change the number as printed.
const From = ({ was, now, text }) => (was == null || text(was) === text(now) ? null : <small className="mx-from"><Arrow up={now > was} />from {text(was)}</small>);

// The categories as tiles, your chance in each; tapped, both sides' numbers.
const Categories = ({ cats, quiet, format }) => {
  const [numbers, setNumbers] = useState(false);
  const show = numbers && !quiet;
  const dense = cats.length > 9;   // one row however many (owner, 2026-12-26); past nine, no % signs so the tiles keep their air
  const grid = (
    <span className={`mx-cats ${quiet ? 'mx-small' : ''} ${dense ? 'mx-dense' : ''} ${show ? 'mx-nums' : ''}`} style={{ '--n': cats.length }}>
      {cats.map(c => (
        <span key={c.key} className="mx-tile">
          <small>{c.label}</small>
          {show ? <><b>{format(c.key, c.mine)}</b><b className="mx-lo">{format(c.key, c.theirs)}</b></>
            : <b style={quiet ? undefined : aura((c.chance * 100 - 50) / 22)}>{Math.round(c.chance * 100)}{!dense && <u>%</u>}</b>}
        </span>
      ))}
    </span>
  );
  return quiet ? grid : <button className="mx-plain" onClick={() => setNumbers(!numbers)} aria-expanded={numbers} aria-label={numbers ? 'Show chances' : 'Show numbers'}>{grid}</button>;
};

// A guillotine stage's line, under its last matchup: my chance of being cut when it ends.
const Stage = ({ stage }) => (stage?.cut == null ? null : (
  <div className="mx-key"><span className="mx-end">cut after {stage.ends} <b className="mx-dn">{pctText(stage.cut)}</b></span></div>
));

// This week: both scores, the chance between them in the light the odds throw, the week as a race.
export const ThisWeek = ({ m, format, stage }) => {
  const light = m.chance == null ? { a: 0 } : lamp(m.chance);
  const { a, colour } = light;
  const text = m.chance == null ? '' : pctText(m.chance);
  const proj = (v) => (m.fresh ? 'projected' : `${m.points ? whole(v) : v.toFixed(1)} projected`);
  return (
    <section aria-label="This week" className="mx-top" style={a ? {
      backgroundImage: `radial-gradient(${55 + 45 * a}% ${70 + 50 * a}% at 50% 26%, rgb(${colour} / ${0.4 * a}), rgb(${colour} / ${0.1 * a}) 55%, transparent 82%)` } : undefined}>
      <div className="mx-v">
        <Side name="You" title={m.titles?.[0]} value={m.now[0]} other={m.now[1]} sub={proj(m.projected[0])} picks={m.picks[0]} left points={m.points} open={m.go[0]} />
        {m.chance != null && (
          <div className="mx-odds">
            <b className={text.length > 3 ? 'mx-long' : ''} style={a ? {
              color: `color-mix(in srgb, rgb(${colour}) ${Math.round(78 * a)}%, rgb(var(--white)))`, textShadow: `0 0 ${Math.round(8 + 20 * a)}px rgb(${colour} / ${0.85 * a})` } : undefined}>{text}</b>
            {m.before == null || pctText(m.before) === text ? <small>to win</small> : <From was={m.before} now={m.chance} text={pctText} />}
          </div>
        )}
        {m.now[1] != null ? <Side name={m.who} title={m.titles?.[1]} value={m.now[1]} other={m.now[0]} sub={proj(m.projected[1])} picks={m.picks[1]} left points={m.points} open={m.go[1]} /> : <div className="mx-side"><Named name={m.who} title={m.titles?.[1]} open={m.go[1]} /></div>}
      </div>
      {m.days && <div className="mx-week">{m.points ? <Race days={m.days} who={m.who} go={m.go} />
        : <CategoryRace days={m.days} cats={m.cats} who={m.who} go={m.go} />}</div>}
      {m.cats && <Categories cats={m.cats} format={format} />}
      {m.notes?.length > 0 && <p className="mx-note">{m.notes.join(' · ')}</p>}
      <Stage stage={stage} />
    </section>
  );
};

// A later week, quieter: two rosters on paper. Tapped: the chance in each category, and `children`, the moves it counts on.
export const NextWeek = ({ m, label = 'Next week', stage, children }) => {
  const [open, setOpen] = useState(false);
  const more = !!(m.cats || children);
  return (
    <>
      <section aria-label={label} className="mx-top mx-quiet">
        {/* a tap anywhere opens it; the team names are buttons of their own, so the card is not one */}
        <div className={more ? 'mx-plain' : undefined} onClick={more ? () => setOpen(!open) : undefined}>
          {more ? <button className="mx-cap" aria-expanded={open}>{label} <Chevron open={open} /></button> : <span className="mx-cap">{label}</span>}
          <span className="mx-v">
            <Side name="You" value={m.projected[0]} other={m.projected[1]} picks={m.picks[0]} points={m.points} open={m.go[0]} />
            {m.chance != null && <span className="mx-odds"><b>{pctText(m.chance)}</b><From was={m.before} now={m.chance} text={pctText} /></span>}
            {m.projected[1] != null ? <Side name={m.who} value={m.projected[1]} other={m.projected[0]} picks={m.picks[1]} points={m.points} open={m.go[1]} /> : <span className="mx-side"><TeamName open={m.go[1]}>{m.who}</TeamName></span>}
          </span>
        </div>
        <Stage stage={stage} />
      </section>
      {open && more && <div className="mx-top mx-quiet mx-plan">{m.cats && <Categories cats={m.cats} quiet />}{children}</div>}
    </>
  );
};

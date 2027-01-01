import React, { useState } from 'react';
import { PlayerName } from '../PlayerCard';
import { Go } from './Moves';
import { dayShort, Lock, plainName, Strip } from './parts';

// Everyone on the team at some point in these nights: what happens to him, his average, the nights he plays while he is mine.
const Roster = ({ rows, days, split, onLock }) => (
  <div className="mx-roster">
    <div className="mx-rosterhead" aria-hidden="true"><span className="mx-strip mx-vals">{days.map(d => <i key={d} className={d === split ? 'mx-split' : ''}>{dayShort(d)}</i>)}</span></div>
    {rows.map(r => (
      <div key={r.name} className={r.il ? 'mx-dim' : ''}>
        {r.add ? <span className="mx-lock mx-in">+</span>
          : onLock && !r.fixed ? <button className={`mx-lock ${r.locked ? 'mx-on' : ''}`} onClick={() => onLock(r.name)} aria-pressed={r.locked} aria-label={`Keep ${r.name}`}><Lock closed={r.locked} /></button>
            : <span className={`mx-lock ${r.locked ? 'mx-on' : ''}`}>{r.locked && <Lock closed />}</span>}
        <span className="mx-who"><span className={`mx-name ${r.add ? 'mx-in' : ''}`}><PlayerName name={r.name} /></span>{r.note && <small className={r.leaving ? 'mx-dn' : ''}>{r.note}</small>}</span>
        {r.avg != null && <span className="mx-num">{r.avg}</span>}
        <Strip days={days} plays={r.plays} split={split} blue={r.add} values={r.values} />
      </div>
    ))}
  </div>
);

export const FindFreeAgent = ({ names, people, days, split, plays, linkTo }) => {
  const [text, setText] = useState('');
  const q = plainName(text).trim();
  const hits = q.length < 2 ? [] : names.filter(n => { const w = plainName(n).split(/[\s-]+/); return w.some((_, i) => w.slice(i).join(' ').startsWith(q)); }).slice(0, 6);
  return (
    <div className="mx-find">
      <label>
        <svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><circle cx="11" cy="11" r="6.5" /><path d="M16 16l4.5 4.5" /></svg>
        <input type="search" value={text} onChange={(e) => setText(e.target.value)} placeholder="Find a free agent" aria-label="Find a free agent" autoComplete="off" spellCheck="false" />
      </label>
      {q.length >= 2 && !hits.length && <p>No free agent by that name</p>}
      {hits.map(n => {
        const [team, positions, avg] = people[n] || [];
        const link = linkTo(n);
        return <div key={n} className="mx-hit"><div className="mx-line"><span className="mx-name"><PlayerName name={n} /></span><small>{positions}</small><Strip days={days} plays={plays(team)} split={split} blue />{avg != null && <span className="mx-num">{avg}</span>}</div>{link && <div className="mx-hurts"><Go link={link} name={n} small /></div>}</div>;
      })}
    </div>
  );
};

export default Roster;

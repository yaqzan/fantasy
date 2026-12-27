import React from 'react';
import { zAura } from '../../dailyLeaders';
import { parseDay } from '../../weeks';

// Shared pieces of the Matchup page: number and day words, the odds light, team colours, night strips.

export const signed = (x) => { const v = Math.round(x) || 0; return v > 0 ? `+${v}` : v < 0 ? `−${-v}` : '0'; };
export const tone = (x, near = 0) => (x > near ? 'mx-up' : x < -near ? 'mx-dn' : '');
export const pctText = (p) => { const v = p * 100; return `${v < 1 ? '<1' : v > 99 ? '>99' : Math.round(v)}%`; };
export const dayShort = (iso) => parseDay(iso).toLocaleDateString('en-US', { weekday: 'short' });
export const dayLong = (iso) => `${parseDay(iso).toLocaleDateString('en-US', { weekday: 'long' })} ${parseDay(iso).getDate()}`;
export const dayDate = (iso) => `${dayShort(iso)} ${parseDay(iso).getDate()}`;
export const clockTime = (iso) => new Date(iso).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
export const aura = (z) => { const a = zAura(z); return a ? { color: a.color, textShadow: a.glow || undefined, fontWeight: a.weight } : undefined; };

// How much light the odds throw: none within 5 points of even, all of it near certain (owner, 2026-12-26).
export const lamp = (p) => {
  const d = Math.abs(p * 100 - 50);
  return d <= 5 ? { colour: null, a: 0 } : { colour: p > 0.5 ? 'var(--green-400)' : 'var(--red-400)', a: 0.3 + 0.7 * Math.min(1, (d / 42) ** 0.8) };
};

// A finished day against its projection: grey at projection, drifting to moss or clay; never full green or red.
export const dayTone = (got, exp) => {
  if (!exp) return 'var(--mx-par)';
  const v = got / exp - 1;
  return `color-mix(in srgb, var(${v > 0 ? '--mx-over' : '--mx-under'}) ${Math.round(Math.min(1, Math.abs(v) / 0.35) ** 0.75 * 88)}%, var(--mx-par))`;
};

// NBA team colours, darkened where white text would not read on them.
const TEAM = {
  ATL: '#B8152F', BOS: '#007A33', BKN: '#4A4A4F', CHA: '#00737F', CHI: '#B4082B', CLE: '#860038', DAL: '#0053BC', DEN: '#1B4F8F', DET: '#1D42BA', GSW: '#1D428A',
  HOU: '#BE1040', IND: '#0B3B7A', LAC: '#B8152F', LAL: '#552583', MEM: '#4A6591', MIA: '#98002E', MIL: '#0A5A2A', MIN: '#236192', NOP: '#7A6540', NYK: '#B4500C',
  OKC: '#0069A8', ORL: '#0066AD', PHI: '#0060A8', PHX: '#5A2D81', POR: '#A8262B', SAC: '#5A2D81', SAS: '#626A72', TOR: '#B4082B', UTA: '#4B3A8C', WAS: '#1F4E8C',
};
export const teamStyle = (abv) => ({ '--c': TEAM[abv] || 'rgb(var(--gray-500))' });

// A name as it is typed in a search: no accents, dots or apostrophes.
export const plainName = (s) => s.normalize('NFD').replace(/[\u0300-\u036f'’.]/g, '').toLowerCase();

export const Dot = ({ out }) => <i className={`mx-dot ${out ? 'mx-out' : 'mx-q'}`} role="img" aria-label={out ? 'Out' : 'Questionable'} />;

export const Hurt = ({ rows }) => (!rows?.length ? null : (
  <>
    {rows.slice(0, 2).map(r => <span key={r.name} className="mx-hurt"><Dot out={r.out} />{r.name}</span>)}
    {rows.length > 2 && <small>and {rows.length - 2} more</small>}
  </>
));

export const Lock = ({ closed }) => (
  <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
    <rect x="5" y="11" width="14" height="9.5" rx="1.5" fill={closed ? 'currentColor' : 'none'} />
    <path d={closed ? 'M8 11V7.5a4 4 0 0 1 8 0V11' : 'M8 11V7.5a4 4 0 0 1 7.6-1.7'} />
  </svg>
);

export const Chevron = ({ open }) => (
  <svg aria-hidden="true" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round">
    <path d={open ? 'M5 15l7-7 7 7' : 'M5 9l7 7 7-7'} />
  </svg>
);

// Which way a number went, green or red.
export const Arrow = ({ up }) => (
  <svg className={`mx-arrow ${up ? 'mx-up' : 'mx-dn'}`} role="img" aria-label={up ? 'up' : 'down'} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round">
    <path d={up ? 'M12 20V4M5 11l7-7 7 7' : 'M12 4v16M5 13l7 7 7-7'} />
  </svg>
);

export const Cup = () => (
  <svg className="mx-cup" role="img" aria-label="Title" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M7 4h10v6a5 5 0 0 1-10 0zM7 6H3.5c0 3 1.2 5 3.8 5.3M17 6h3.5c0 3-1.2 5-3.8 5.3M12 15v5M8 20h8" />
  </svg>
);

// A player's nights, one cell each: lit where he plays. `values` ({day: text}) prints on wide screens in place of the day's letter.
export const Strip = ({ days, plays, split, blue, values }) => (
  <span className={`mx-strip ${blue ? 'mx-blue' : ''} ${values ? 'mx-vals' : ''}`} role="img" aria-label={`Plays ${days.filter(d => plays.includes(d)).map(dayDate).join(', ') || 'no nights'}`}>
    {days.map(d => (
      <i key={d} className={`${plays.includes(d) ? 'mx-on' : ''} ${d === split ? 'mx-split' : ''}`}>
        <span>{dayShort(d)[0]}</span>{values && <b>{plays.includes(d) ? values[d] ?? '' : ''}</b>}
      </i>
    ))}
  </span>
);

// A team's name as the way to its roster on Standings (owner, 2026-12-26); plain words when no team is behind it (league average).
export const TeamName = ({ open, children }) => (open
  ? <button className="mx-team" onClick={(e) => { e.stopPropagation(); open(); }}>{children}</button>
  : <span>{children}</span>);

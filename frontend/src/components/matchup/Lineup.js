import React, { useEffect, useState } from 'react';
import { getDailyLeaders } from '../../services/api';
import { nbaAbbr } from '../DailyLeaders';
import { PlayerName } from '../PlayerCard';
import { aura, clockTime, dayLong, dayShort, plainName, signed, teamStyle, tone, TeamName } from './parts';

const NIGHT_SD = 13;   // FPTS one game lands from its projection: 12.9 over 4,319 games of 18+ FPTS players, 2026-27 to Dec 25

// Every night on a line: the margin it should bring. This week coloured, next week small and grey; a blue dot = a move is due.
export const Calendar = ({ nights, selected, onSelect, due }) => (
  <div className="mx-nights" role="group" aria-label="Nights">
    {nights.map((n, i) => (
      <button key={n.date} className={`${n.next ? 'mx-soft' : ''} ${n.next && !nights[i - 1]?.next ? 'mx-split' : ''}`} onClick={() => onSelect(n.date)} aria-pressed={n.date === selected}
              aria-label={`${dayLong(n.date)}, ${n.margin == null ? '' : signed(n.margin)}${due.includes(n.date) ? ', move due' : ''}`}>
        <span>{dayShort(n.date)}</span><b className={n.next || n.margin == null ? '' : tone(n.margin, n.near)}>{n.margin == null ? '·' : signed(n.margin)}</b><i className={due.includes(n.date) ? 'mx-on' : ''} />
      </button>
    ))}
  </div>
);

// The day's box scores, only for a night that has started or starts today; refetched when the server says new ones are due.
const useBoxScores = (date, on) => {
  const [board, setBoard] = useState(null);
  useEffect(() => {
    setBoard(null);
    if (!on) return undefined;
    let cancelled = false, timer = null;
    const load = () => getDailyLeaders(date).then(b => {
      if (cancelled) return;
      setBoard(b);
      if (b.next_refresh_at) timer = setTimeout(tick, Math.max(60_000, new Date(b.next_refresh_at) - Date.now() + 10_000));
    }).catch(() => { if (!cancelled) timer = setTimeout(tick, 120_000); });   // the projected night stands meanwhile
    const tick = () => { if (document.hidden) timer = setTimeout(tick, 60_000); else load(); };
    load();
    return () => { cancelled = true; clearTimeout(timer); };
  }, [date, on]);
  return board;
};

const shareLeft = (l) => {
  if (l.game_state !== 'in') return l.game_state === 'post' ? 0 : 1;
  const [m, s] = String(l.game_clock || '0:00').split(':').map(Number);
  return l.game_period > 4 ? 0 : Math.max(0, Math.min(1, ((4 - (l.game_period || 1)) * 12 + (m || 0) + (s || 0) / 60) / 48));
};

// The line under a finished player: points, rebounds, assists and, in a category league, the one other stat that stood out.
const Line = ({ l, points }) => {
  const z = l.z || {};
  const stat = (v, name, key) => <span key={name}><b style={points ? undefined : aura(z[key])}>{v}</b> {name}</span>;
  const extra = points ? [] : [['FG3M', 'threes'], ['STL', 'stl'], ['BLK', 'blk']].filter(([k]) => z[k] >= 1.2).sort((a, b) => z[b[0]] - z[a[0]]).slice(0, 1);
  return <small>{stat(l.PTS, 'pts', 'PTS')} {stat(l.REB, 'reb', 'REB')} {stat(l.AST, 'ast', z.AST != null ? 'AST' : 'AST-TOV')} {extra.map(([k, name]) => stat(l[k], name, k))}</small>;
};

const Player = ({ q, points, isNew }) => (
  <div className={`mx-player ${q.line ? '' : 'mx-ahead'}`}>
    <span className="mx-who"><span className={`mx-name ${isNew ? 'mx-in' : ''}`}><PlayerName id={q.id} name={q.name} /></span>{q.line && <Line l={q.line} points={points} />}</span>
    {points && (
      <span className="mx-pts">
        <b style={aura(q.over / NIGHT_SD)}>{q.line ? Math.round(q.line.value) : `~${Math.round(q.pts)}`}</b>
        {q.over != null && <small style={aura(q.over / NIGHT_SD)}>{signed(q.over)}</small>}
      </span>
    )}
  </div>
);

const Total = ({ who, open, list, projected, points, ahead }) => {
  const done = list.filter(q => q.line), over = done.reduce((a, q) => a + (q.over || 0), 0), final = done.some(q => q.over != null);
  const coming = list.reduce((a, q) => a + (points ? q.pts * q.left : q.left > 0 && !q.line ? 1 : 0), 0);
  if (ahead) return <div><TeamName open={open}>{who}</TeamName><b>{points ? Math.round(projected) : list.length}</b><small>{points ? 'projected' : 'playing'}</small></div>;
  return (
    <div>
      <TeamName open={open}>{who}</TeamName>
      <b>{points ? Math.round(done.reduce((a, q) => a + q.line.value, 0)) : done.length}</b>
      <small style={points && final ? aura(over / NIGHT_SD / Math.sqrt(done.length)) : undefined}>{!points ? 'played' : final ? `${signed(over)} v projected` : 'scored'}</small>
      <small>{coming > 0 ? `${points ? '~' : ''}${Math.round(coming)} to come` : 'all done'}</small>
    </div>
  );
};

// A night by NBA game: what is on, what is next, what is over, each side's players under their game.
export const Night = ({ night, who, go = [], points, today, slots, isNew }) => {
  const live = night.date <= today;
  const board = useBoxScores(night.date, live);
  const lines = new Map((board?.players || []).filter(l => !l.dnp).map(l => [l.player_id ?? plainName(l.name), l]));
  const sat = new Set((board?.players || []).filter(l => l.dnp).map(l => l.player_id));
  const games = {};
  (board?.games || []).forEach(g => {
    const [away, home] = [g.teams.find(t => !t.home), g.teams.find(t => t.home)].map(t => ({ ...t, abbr: nbaAbbr(t.abbr) }));
    games[`${away.abbr}@${home.abbr}`] = { ...g, away, home };
  });
  const read = (side) => (side?.players || []).filter(p => !sat.has(p.id)).map(p => {
    const line = lines.get(p.id) || lines.get(plainName(p.name));
    const id = p.opp?.startsWith('@') ? `${p.team}@${p.opp.slice(1)}` : `${p.opp}@${p.team}`;
    const state = games[id]?.state || 'pre';
    return { ...p, line, game: id, left: line ? shareLeft(line) : state === 'post' ? 0 : 1, over: points && line && state === 'post' ? line.value - p.pts : null };
  });
  const mine = read(night.mine), theirs = read(night.theirs);
  const order = { in: 0, pre: 1, post: 2 };
  const ids = [...new Set([...mine, ...theirs].map(q => q.game))].map(id => ({ id, g: games[id] }))
    .sort((a, b) => order[a.g?.state || 'pre'] - order[b.g?.state || 'pre'] || String(a.g?.start || '').localeCompare(String(b.g?.start || '')));
  const none = night.mine.open > 0 && night.date >= today ? night.mine.open : 0;
  const free = [...slots];
  night.mine.players.forEach(p => { const i = free.indexOf(p.slot); if (i >= 0) free.splice(i, 1); });
  const gone = (list) => list.concat((night.mine.players || []).filter(p => sat.has(p.id)).map(p => p.name));
  const idle = (side, extra = (x) => x) => [side?.sit?.length && `${side.sit.join(', ')} sit${side.sit.length > 1 ? '' : 's'}`, extra(side?.out || []).length && `${extra(side?.out || []).join(', ')} out`].filter(Boolean).join(', ');
  return (
    <>
      <div className="mx-totals">
        <Total who="You" open={go[0]} list={mine} projected={night.points?.[0]} points={points} ahead={!live} />
        {night.theirs && <Total who={who} open={go[1]} list={theirs} projected={night.points?.[1]} points={points} ahead={!live} />}
      </div>
      <div className="mx-games">
        {ids.map(({ id, g }) => {
          const [away, home] = id.split('@');
          const score = g && g.state !== 'pre' ? [g.away.score, g.home.score] : null;
          return (
            <div key={id} className="mx-game">
              <div className="mx-gamehead">
                <span style={teamStyle(away)}>{away}{score && <b className={score[0] < score[1] ? 'mx-lo' : ''}>{score[0]}</b>}</span>
                <em className={g?.state === 'in' ? 'mx-up' : ''}>{!g ? 'at' : g.state === 'pre' ? clockTime(g.start) : g.state === 'in' ? g.detail : 'final'}</em>
                <span style={teamStyle(home)}>{score && <b className={score[1] < score[0] ? 'mx-lo' : ''}>{score[1]}</b>}{home}</span>
              </div>
              <div className="mx-pair">
                <div>{mine.filter(q => q.game === id).map(q => <Player key={q.name} q={q} points={points} isNew={isNew(q.name, night.date)} />)}</div>
                <div>{theirs.filter(q => q.game === id).map(q => <Player key={q.name} q={q} points={points} />)}</div>
              </div>
            </div>
          );
        })}
      </div>
      {none > 0 && <p className="mx-open">{none} open{points && free.length === none ? `: ${free.join(', ')}` : ''}</p>}
      {night.frozen && <p className="mx-open">lineup frozen: a healthy player is in IL</p>}
      {(idle(night.mine, gone) || idle(night.theirs)) && <p className="mx-sit"><span>{idle(night.mine, gone)}</span><span>{idle(night.theirs)}</span></p>}
    </>
  );
};

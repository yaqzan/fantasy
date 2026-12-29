import React, { useCallback, useEffect, useRef, useState } from 'react';
import DailyLeaders, { GameModal, Scoreboard, INLINE_GAMES } from './DailyLeaders';
import StartDay from './StartDay';
import TonightPickups from './TonightPickups';
import { boardLeads } from '../dailyLeaders';

const IDLE_MS = 60_000;

// Tonight (owner, 2026-12-08: the old Start and Tonight tabs as one page; 2026-12-09: the Live tab too): the box scores
// (DailyLeaders, cut to the standouts) and the decisions. The box scores lead from the first tip-off to 8 am Eastern
// (boardLeads), whatever date they show; the decisions lead the rest of the time. On a day with more healthy players than
// active slots (startStatus set), "who to start" sits right of the pickups on wide screens, above them on phones.
// While the decisions lead, tonight's scoreboard tiles sit on top as they do on the live board (owner, 2026-12-29); a
// tapped game narrows the pickups to its two teams.
// A window that has run out (a tab left open overnight) makes the board load again; until it answers neither block shows.
// Never a flash or a swap under the finger (owner, 2026-12-24): under a leading board the decisions stay hidden until it has
// loaded, and the order changes only on opening or coming back to the page, or after IDLE_MS without a touch.
// The blocks swap with CSS `order`, never a remount, so the board keeps its fetch and timer.
const Tonight = ({ players, config, startStatus }) => {
  const board = useRef(config.board_window);
  const touched = useRef(0);
  const [lead, setLead] = useState(() => boardLeads(config.board_window));   // null = not known yet
  const [loaded, setLoaded] = useState(false);
  const [wake, setWake] = useState(0);
  const [tonight, setTonight] = useState(config.tonight || null);   // {date, games}; every board load brings a newer one
  const [gameId, setGameId] = useState(null);     // a tapped tile
  const [infoId, setInfoId] = useState(null);     // its TV channels are open
  const onBoard = useCallback((w, games) => {   // w undefined: the load failed
    if (games !== undefined) setTonight(games);
    if (w) board.current = w;
    const next = w ? boardLeads(w) : null;
    setLoaded(true);
    setLead(prev => (prev === null || (next !== null && Date.now() - touched.current > IDLE_MS) ? next ?? false : prev));
  }, []);
  useEffect(() => {
    const touch = () => { touched.current = Date.now(); };
    const events = ['pointerdown', 'pointermove', 'touchmove', 'wheel', 'keydown'];
    const tick = setInterval(() => {
      if (document.hidden || !board.current || Date.now() - touched.current <= IDLE_MS) return;
      const now = boardLeads(board.current);
      if (now === null) setWake(n => n + 1); else setLead(now);
    }, 30_000);
    const onShow = () => {
      if (document.hidden) return;
      touched.current = 0;
      if (!board.current) return;
      const now = boardLeads(board.current);
      setLead(now);
      if (now === null) setWake(n => n + 1);
    };
    events.forEach(e => window.addEventListener(e, touch, { passive: true }));
    document.addEventListener('visibilitychange', onShow);
    return () => {
      clearInterval(tick);
      events.forEach(e => window.removeEventListener(e, touch));
      document.removeEventListener('visibilitychange', onShow);
    };
  }, []);
  const tiles = lead === false && tonight?.games.length ? tonight.games : null;
  const game = tiles?.find(g => g.id === gameId) || null;
  const infoGame = tiles?.find(g => g.id === infoId) || null;
  const scoreboard = tiles && <Scoreboard games={tiles} gameId={game?.id ?? null} onPick={setGameId} onInfo={setInfoId} />;
  const pickups = (
    <section className="min-w-0">
      <h3 className="sm:hidden text-xs uppercase tracking-wide text-gray-400 mb-2">Pickups tonight</h3>
      <TonightPickups players={players} config={config} scoreboard={scoreboard} inline={tiles?.length <= INLINE_GAMES}
                      game={game} onClear={() => setGameId(null)} />
    </section>
  );
  // Wide screens: the pickups keep the left edge, so their toolbar lines up with the other tabs'.
  const decisions = !startStatus ? pickups : (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,49rem)_minmax(0,18rem)] min-[1800px]:grid-cols-[minmax(0,49rem)_minmax(0,26rem)] items-start">
      <section className="min-w-0 lg:order-2 lg:sticky lg:top-2">
        <h3 className="flex items-center gap-1.5 text-xs uppercase tracking-wide text-nba-orange mb-2">
          <span className="w-2 h-2 rounded-full bg-nba-orange animate-pulse" aria-hidden="true" />
          Your lineup: more players than {startStatus.slots} spots
        </h3>
        <StartDay config={config} status={startStatus} />
      </section>
      {pickups}
    </div>
  );
  return (
    <div className="py-2 sm:py-0 flex flex-col gap-4">
      {infoGame && <GameModal game={infoGame} onClose={() => setInfoId(null)} />}
      {lead === null && <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-nba-orange mx-auto my-8" />}
      <div className={`min-w-0 ${lead === null ? 'hidden' : lead ? 'order-1' : 'order-2'}`}>
        <DailyLeaders players={players} config={config} onBoard={onBoard} wake={wake} tilesAbove={tiles ? tonight.date : null} />
      </div>
      <div className={`min-w-0 sm:px-2 sm:py-1 ${lead === null || (lead && !loaded) ? 'hidden' : lead ? 'order-2' : 'order-1'}`}>
        {scoreboard && <div className="sm:hidden mb-2">{scoreboard}</div>}{/* phones: over everything; wider: the pickups' toolbar */}
        {decisions}
      </div>
    </div>
  );
};

export default Tonight;

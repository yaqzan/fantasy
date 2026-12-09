import React, { useState } from 'react';
import DailyLeaders from './DailyLeaders';
import StartDay from './StartDay';
import TonightPickups from './TonightPickups';

// Tonight (owner, 2026-12-08: the old Start and Tonight tabs as one page; 2026-12-09: the Live tab too): the games
// tonight and everything decided tonight. Once today's games have stat lines the live board (DailyLeaders, cut to the
// standouts) leads; before tip-off the decisions lead and the board (date stepper + scoreboard) follows. On a day with
// more healthy players than active slots (startStatus set), "who to start" sits beside the pickups on wide screens,
// above them on phones. The two blocks swap with CSS `order`, never a remount, so the board keeps its fetch and timer.
// The first order comes from the server (`config.lines_today`, the poller's cache) so the page doesn't jump on load.
const Tonight = ({ players, config, startStatus }) => {
  const [lines, setLines] = useState(config.lines_today ? 1 : 0);
  const live = lines > 0;
  const pickups = (
    <section className="min-w-0 max-w-3xl">
      <h3 className="text-xs uppercase tracking-wide text-gray-400 mb-2">Pickups tonight</h3>
      <TonightPickups players={players} config={config} />
    </section>
  );
  const decisions = !startStatus ? pickups : (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,26rem)_minmax(0,1fr)] items-start">
      <section className="min-w-0 lg:sticky lg:top-2">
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
    <div className="py-2 flex flex-col gap-4">
      <div className={`min-w-0 ${live ? 'order-1' : 'order-2'}`}>
        <DailyLeaders config={config} onLines={setLines} />
      </div>
      <div className={`min-w-0 ${live ? 'order-2' : 'order-1'}`}>{decisions}</div>
    </div>
  );
};

export default Tonight;

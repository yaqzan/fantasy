import React from 'react';
import StartDay from './StartDay';
import TonightPickups from './TonightPickups';

// Tonight (owner, 2026-12-08: the old Start and Tonight tabs as one page): everything that is decided tonight.
// On a day with more healthy players than active slots (startStatus set), "who to start" comes first: beside the
// pickups on wide screens, above them on phones. Other days it is just the pickups.
const Tonight = ({ players, config, startStatus }) => {
  const pickups = (
    <section className="min-w-0 max-w-3xl">
      {startStatus && <h3 className="text-xs uppercase tracking-wide text-gray-400 mb-2">Pickups tonight</h3>}
      <TonightPickups players={players} config={config} />
    </section>
  );
  if (!startStatus) return <div className="py-2">{pickups}</div>;
  return (
    <div className="py-2 grid gap-4 lg:grid-cols-[minmax(0,26rem)_minmax(0,1fr)] items-start">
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
};

export default Tonight;

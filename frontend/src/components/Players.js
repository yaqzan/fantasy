import React from 'react';
import PlayerRankings from './PlayerRankings';
import Projections from './Projections';
import Segmented from './Segmented';
import useLeagueViewState from '../useLeagueViewState';

// Players (owner, 2026-12-08: Player Rankings and Projections as one tab). Rankings is the everyday view; Projections
// (sources, the owner's adjustments, team wins) is the preseason tool behind the switch. The switch sits in the
// Rankings toolbar, so the search box keeps Daily Leaders' slot.
const Players = (props) => {
  const { config } = props;
  const [{ section }, setView] = useLeagueViewState(config.league?.id, 'players-section', { section: 'rankings' });
  const toggle = (
    <Segmented options={[['rankings', <>Rank<span className="hidden sm:inline">ings</span></>],
                         ['projections', <>Proj<span className="hidden sm:inline">ections</span></>]]} value={section}
               onChange={(s) => setView({ section: s })} />
  );
  if (section === 'projections') {
    return (
      <div className="py-2 sm:px-2 sm:py-1">
        <div className="mb-3 sm:min-h-[60px] flex items-center">{toggle}</div>
        <Projections config={config} embedded />
      </div>
    );
  }
  return <PlayerRankings {...props} modeSwitch={toggle} />;
};

export default Players;

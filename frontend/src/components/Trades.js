import React from 'react';
import TradeBoard from './TradeBoard';

// Trades (owner, 2026-12-09: its own tab in every league). Trade Finder exists only where the league has the
// `trade_finder` capability (a points league, or a category league with trades open all season); the others show the tab with a note until it is built for them.
const Trades = ({ config }) => (
  <div className="py-2">
    {config?.capabilities?.trade_finder
      ? <TradeBoard />
      : <div className="py-8 text-center text-gray-400">Trade Finder isn't built for this league yet.</div>}
  </div>
);

export default Trades;

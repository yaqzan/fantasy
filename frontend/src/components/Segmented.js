import React from 'react';

// A segmented switch for a page's sections (Players: Rankings | Projections, League: Standings | Trades...).
// options: [[key, label], ...]. Same height as the toolbar inputs beside it.
const Segmented = ({ options, value, onChange, className = '' }) => (
  <div role="tablist" className={`inline-flex items-stretch rounded-md bg-gray-700 border border-gray-600 p-0.5 shrink-0 ${className}`}>
    {options.map(([key, label]) => (
      <button key={key} role="tab" aria-selected={value === key} onClick={() => onChange(key)}
              className={`px-2.5 sm:px-3 rounded text-xs sm:text-sm font-medium whitespace-nowrap touch-manipulation transition-colors ${
                value === key ? 'bg-gray-500 text-white shadow' : 'text-gray-400 hover:text-gray-200'}`}>
        {label}
      </button>
    ))}
  </div>
);

export default Segmented;

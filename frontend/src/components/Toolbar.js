import React from 'react';

// The desktop toolbar row shared by Tonight (box scores and pickups) and Players, so a control is at the same x on all
// of them (owner, 2026-12-26). Slots, in order: lead (date / search / title, 14rem) | Available | My team | switch |
// Likely to play or the page's own controls. A page without a slot leaves its gap. Phones keep their own rows.
export const TOOLBAR = 'sm:flex sm:flex-row sm:flex-wrap sm:items-center sm:justify-start sm:gap-x-3 sm:gap-y-1';
export const SWITCH = 'sm:w-48 sm:h-[30px] sm:[&>button]:flex-1';
const CHIP_W = 'sm:w-[6.5rem]';

export const FilterChip = ({ on, onClick, title, className = '', children }) => (
  <button onClick={onClick} aria-pressed={on} title={title}
          className={`shrink-0 px-1.5 sm:px-1 py-1 sm:h-[30px] ${CHIP_W} rounded-full border text-xs font-medium whitespace-nowrap ${on
            ? 'bg-nba-orange text-onaccent border-nba-orange' : 'border-gray-600 text-gray-300 hover:text-white'} ${className}`}>
    {children}
  </button>
);

export const ChipGap = () => <span className={`hidden sm:block shrink-0 ${CHIP_W}`} aria-hidden="true" />;
export const LeadGap = () => <span className="hidden sm:block shrink-0 w-56" aria-hidden="true" />;

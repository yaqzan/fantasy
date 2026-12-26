import React from 'react';

// The five tabs (owner, 2026-12-08; Tonight + Live merged and Standings / Trades split 2026-12-09): the same set on every screen, ordered differently on phones. Desktop: a row under the header. Phones: a bottom
// bar (thumb reach, always visible), so the old sideways-scrolling tab row is gone. `dot` lights a tab that needs a
// look (Tonight on a day with a lineup decision).

// Heroicons v2 outline paths (MIT), 24px.
const ICONS = {
  tonight: 'M21.752 15.002A9.72 9.72 0 0 1 18 15.75c-5.385 0-9.75-4.365-9.75-9.75 0-1.33.266-2.597.748-3.752A9.753 9.753 0 0 0 3 11.25C3 16.635 7.365 21 12.75 21a9.753 9.753 0 0 0 9.002-5.998Z',
  lineup: 'M7.5 21 3 16.5m0 0L7.5 12M3 16.5h13.5m0-13.5L21 7.5m0 0L16.5 12M21 7.5H7.5',
  players: 'M15 19.128a9.38 9.38 0 0 0 2.625.372 9.337 9.337 0 0 0 4.121-.952 4.125 4.125 0 0 0-7.533-2.493M15 19.128v-.003c0-1.113-.285-2.16-.786-3.07M15 19.128v.106A12.318 12.318 0 0 1 8.624 21c-2.331 0-4.512-.645-6.374-1.766l-.001-.109a6.375 6.375 0 0 1 11.964-3.07M12 6.375a3.375 3.375 0 1 1-6.75 0 3.375 3.375 0 0 1 6.75 0Zm8.25 2.25a2.625 2.625 0 1 1-5.25 0 2.625 2.625 0 0 1 5.25 0Z',
  standings: 'M16.5 18.75h-9m9 0a3 3 0 0 1 3 3h-15a3 3 0 0 1 3-3m9 0v-3.375c0-.621-.503-1.125-1.125-1.125h-.871M7.5 18.75v-3.375c0-.621.504-1.125 1.125-1.125h.872m5.007 0H9.497m5.007 0a7.454 7.454 0 0 1-.982-3.172M9.497 14.25a7.454 7.454 0 0 0 .981-3.172M5.25 4.236c-.982.143-1.954.317-2.916.52A6.003 6.003 0 0 0 7.73 9.728M5.25 4.236V4.5c0 2.108.966 3.99 2.48 5.228M5.25 4.236V2.721C7.456 2.41 9.71 2.25 12 2.25c2.291 0 4.545.16 6.75.47v1.516M7.73 9.728a6.726 6.726 0 0 0 2.748 1.35m8.272-6.842V4.5c0 2.108-.966 3.99-2.48 5.228m2.48-5.492a46.32 46.32 0 0 1 2.916.52 6.003 6.003 0 0 1-5.395 4.972m0 0a6.726 6.726 0 0 1-2.749 1.35m0 0a6.772 6.772 0 0 1-3.044 0',
  trades: 'M12 3v17.25m0 0c-1.472 0-2.882.265-4.185.75M12 20.25c1.472 0 2.882.265 4.185.75M18.75 4.97A48.416 48.416 0 0 0 12 4.5c-2.291 0-4.545.16-6.75.47m13.5 0c1.01.143 2.01.317 3 .52m-3-.52 2.62 10.726c.122.499-.106 1.028-.589 1.202a5.988 5.988 0 0 1-2.031.352 5.988 5.988 0 0 1-2.031-.352c-.483-.174-.711-.703-.59-1.202L18.75 4.971Zm-16.5.52c.99-.203 1.99-.377 3-.52m0 0 2.62 10.726c.122.499-.106 1.028-.589 1.202a5.989 5.989 0 0 1-2.031.352 5.989 5.989 0 0 1-2.031-.352c-.483-.174-.711-.703-.59-1.202L5.25 4.971Z',
  draft: 'M9 12h3.75M9 15h3.75M9 18h3.75m3 .75H18a2.25 2.25 0 0 0 2.25-2.25V6.108c0-1.135-.845-2.098-1.976-2.192a48.424 48.424 0 0 0-1.123-.08m-5.801 0c-.065.21-.1.433-.1.664 0 .414.336.75.75.75h4.5a.75.75 0 0 0 .75-.75 2.25 2.25 0 0 0-.1-.664m-5.8 0A2.251 2.251 0 0 1 13.5 2.25H15c1.012 0 1.867.668 2.15 1.586m-5.8 0c-.376.023-.75.05-1.124.08C9.095 4.01 8.25 4.973 8.25 6.108V8.25m0 0H4.875c-.621 0-1.125.504-1.125 1.125v11.25c0 .621.504 1.125 1.125 1.125h9.75c.621 0 1.125-.504 1.125-1.125V9.375c0-.621-.504-1.125-1.125-1.125H8.25Z',
};

const Icon = ({ name }) => (
  <svg className="w-6 h-6" fill="none" stroke="currentColor" strokeWidth={1.6} viewBox="0 0 24 24" aria-hidden="true">
    <path strokeLinecap="round" strokeLinejoin="round" d={ICONS[name]} />
  </svg>
);

const Dot = ({ className = '' }) => (
  <span className={`w-2 h-2 rounded-full bg-nba-orange animate-pulse ${className}`} aria-hidden="true" />
);

// Phone bar height without the home-indicator inset: App pads the page by this much (and DraftBoard's fit reads it).
export const BOTTOM_NAV_HEIGHT = '3.75rem';

// Phone bar order (owner, 2026-12-25): Tonight, the tab the app opens on, in the middle. Draft mode's tab stays first.
const PHONE_ORDER = ['draft', 'standings', 'players', 'tonight', 'lineup', 'trades'];

export const BottomNav = ({ tabs, active, onSelect, dot = {} }) => (
  <nav className="sm:hidden fixed bottom-0 inset-x-0 z-40 bg-gray-800/95 backdrop-blur border-t border-gray-700"
       style={{ paddingBottom: 'env(safe-area-inset-bottom)' }}>
    <div className="flex" style={{ height: BOTTOM_NAV_HEIGHT }}>
      {[...tabs].sort(([a], [b]) => PHONE_ORDER.indexOf(a) - PHONE_ORDER.indexOf(b)).map(([key, label]) => (
        <button key={key} onClick={() => onSelect(key)} aria-current={active === key ? 'page' : undefined}
                className={`flex-1 min-w-0 flex flex-col items-center justify-center gap-0.5 text-[10.5px] font-medium touch-manipulation ${
                  active === key ? 'text-nba-orange' : 'text-gray-400'}`}>
          <span className="relative">
            <Icon name={key} />
            {dot[key] && <Dot className="absolute -top-0.5 -right-1 ring-2 ring-gray-800" />}
          </span>
          <span className="truncate max-w-full px-0.5">{label}</span>
        </button>
      ))}
    </div>
  </nav>
);

export const TopNav = ({ tabs, active, onSelect, dot = {}, right }) => (
  <div className="hidden sm:flex items-center gap-3 border-b border-gray-700 mb-2">
    <nav className="-mb-px flex items-center gap-1 flex-1 min-w-0">
      {tabs.map(([key, label]) => (
        <button key={key} onClick={() => onSelect(key)} aria-current={active === key ? 'page' : undefined}
                className={`flex items-center gap-1.5 py-2 px-3 border-b-2 font-medium text-sm whitespace-nowrap ${
                  active === key ? 'border-nba-orange text-nba-orange' : 'border-transparent text-gray-500 hover:text-gray-300 hover:border-gray-500'}`}>
          <span className="[&>svg]:w-4 [&>svg]:h-4"><Icon name={key} /></span>
          {label}
          {dot[key] && <Dot />}
        </button>
      ))}
    </nav>
    {right}
  </div>
);

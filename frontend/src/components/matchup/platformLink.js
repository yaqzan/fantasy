// Where a pickup is made: the platform's own page, as far along as a plain link gets. Yahoo: its confirm screen with the add
// and the drop filled in. Fantrax has no add link: its player list searched to him. On a phone with the app installed, both
// domains are claimed by it (apple-app-site-association: Yahoo /nba/*/*, Fantrax *). No id = no link.
// Ours -> Fantrax's, where its search would not find ours (every free agent checked, 2026-12-28)
const FANTRAX_NAMES = { 'Cam Thomas': 'Cameron Thomas', 'LJ Cryer': 'L.J. Cryer', 'Nic Claxton': 'Nicolas Claxton', 'Ronald Holland II': 'Ron Holland' };

export const platformLink = (settings, yahooIds, add, drop) => {
  const { platform, platform_league_id: league } = settings || {};
  if (!league) return null;
  if (platform === 'fantrax') {
    const search = FANTRAX_NAMES[add] || add.replace(/ (Jr\.?|Sr\.?|II|III|IV)$/, '');   // Fantrax's names carry no suffix: with one the list is empty
    return { site: 'Fantrax', url: `https://www.fantrax.com/fantasy/league/${league}/players;searchName=${encodeURIComponent(search)};statusOrTeamFilter=ALL;miscDisplayType=1` };
  }
  const id = platform === 'yahoo' && yahooIds?.[add];
  if (!id) return null;
  const out = drop && yahooIds[drop];
  return { site: 'Yahoo', url: `https://basketball.fantasysports.yahoo.com/nba/${league}/addplayer?apid=${id}${out ? `&dpid=${out}` : ''}` };
};

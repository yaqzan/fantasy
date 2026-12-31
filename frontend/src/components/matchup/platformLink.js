import { submitPickup, errorMessage } from '../../services/api';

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

// On the owner's tailnet the button makes the move itself (backend/app.py refuses every other door).
export const canSubmit = (host = window.location.hostname) => host.endsWith('.ts.net');

// Ask, then send. Returns the button's next word: 'Add' = not sent, 'site' = back to the link.
export const submitMove = async ({ add, drop }, site) => {
  let sending = false;
  try {
    const p = await submitPickup({ add, drop });
    const what = p.bid != null ? `Bid $${p.bid} on ${p.add}` : p.claim ? `Claim ${p.add}` : `Add ${p.add} now`;
    if (!window.confirm(`${what}\n${p.drop ? `Drop ${p.drop}` : 'No drop'}\n${p.league}, ${p.site}`)) return 'Add';
    sending = true;
    const r = await submitPickup({ token: p.token, add: p.add, drop: p.drop, bid: p.bid });
    if (r.status === 'done') return 'Added';
    if (r.status === 'claimed') return 'Claimed';
    window.alert(r.detail);
  } catch (e) {
    const refused = !sending || [403, 409].includes(e?.response?.status);   // else it may have gone through
    window.alert(refused ? errorMessage(e) : `Unknown, check ${site}.`);
  }
  return 'site';
};

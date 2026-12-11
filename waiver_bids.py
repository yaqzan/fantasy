"""FAAB: the platforms' waiver rules and winning bids (synced by pull_yahoo.py sync / pull_fantrax.py rosters), and the
price of a waiver bid. leagues.md "Waivers and FAAB".

A rival's ceiling = min(what he has left, the most he has paid this season): nobody has bid past his own top yet, and
the platforms show no losing bids. Beating a ceiling takes $1 more, or the same amount when the tiebreak goes to us
(Yahoo: the better waiver priority).
- tops: beats every rival's ceiling: his top so far, not a guarantee (a rival with money can always go past it).
- bid:  beats every rival's ceiling counting only what he paid for players no better than this one (points leagues:
        last-10 FP/g at the claim <= his now + 1, 5+ games). Rivals pay more for better players (Courtside 2026-27:
        33-37 FP/g went for $26-55, 22-30 mostly $2-12), so this is what the room has shown it pays for his level.
        None in category leagues (no FP/g to compare) and for a target with under MIN_GAMES games: only `tops` then.
"""
from collections import defaultdict
from datetime import date, timedelta

from fantasy_database import FantasyTeam, GameLine, Player, WaiverBid
from game_log import season_label

SIMILAR_FPG = 1.0   # a comparable player: FP/g at his claim no more than this above the target's now
MIN_GAMES = 5       # games before a claim for its FP/g to count


def sync_rules(league, rules, apply):
    """Write the platform's waiver rules into the league's `waivers` settings. `uses_faab` only reports (Yahoo doesn't
    show the budget); a platform that shows the budget passes `faab_budget`."""
    from leagues import update_league
    have = league.settings['waivers']
    uses = rules.pop('uses_faab', None)
    if uses is not None and uses != bool(have['faab_budget']):
        print(f"  FAAB: the platform says {'on' if uses else 'off'}, here the budget is ${have['faab_budget']} "
              '(set it in League settings)')
    diff = {k: v for k, v in rules.items() if have.get(k) != v}
    if diff:
        print('  waiver rules: ' + ', '.join(f'{k} {have.get(k)} -> {v}' for k, v in diff.items()))
        if apply:
            update_league(league.id, settings=dict(league.settings, waivers=dict(have, **diff)))


def store(league, bids, match, apply):
    """Add winning bids [{player, team (FantasyTeam or None), team_name?, bid, day}] not stored yet. match(name) -> Player."""
    have = {(b.player_name, b.day): b for b in WaiverBid.select().where(WaiverBid.league == league.id)}
    new = [b for b in bids if (b['player'], b['day']) not in have]
    linked = [(have[(b['player'], b['day'])], b['team']) for b in bids
              if b['team'] and (b['player'], b['day']) in have and have[(b['player'], b['day'])].team_id is None]
    print(f'  winning bids: {len(bids)}, {len(new)} new' + (f', {len(linked)} linked to their team' if linked else ''))
    if apply:
        for row, team in linked:
            row.team = team
            row.save()
        for b in new:
            player = match(b['player'])
            WaiverBid.create(league=league.id, team=b['team'],
                             team_name=b['team'].name if b['team'] else b.get('team_name', ''),
                             player=player.id if player else None, player_name=b['player'], bid=b['bid'], day=b['day'])


def _fpg_at(lines, weights, day):
    """Last-10 FP/g from game lines (newest first) played before `day`; None under MIN_GAMES games."""
    played = [g for g in lines if g.game_date < day and (g.min or 0) > 0][:10]
    if len(played) < MIN_GAMES:
        return None
    return sum(w * (getattr(g, k.lower()) or 0) for g in played for k, w in weights.items()) / len(played)


def prices(lg, names):
    """{name: {'bid', 'tops', 'by', 'left'}} for waiver targets (player names) in a FAAB league, else {} (also when
    nothing is synced yet). bid None = nothing comparable to price him from.
    by / left: the rival whose ceiling sets `tops`, and my balance (None = not synced)."""
    w = lg.waivers
    if not w['faab_budget'] or not names:
        return {}
    targets = {p.name: p.id for p in Player.select(Player.id, Player.name).where(Player.name.in_(list(names)))}
    teams = list(FantasyTeam.select().where(FantasyTeam.league == lg.id))
    me = next((t for t in teams if t.abv == lg.my_team), None)
    rivals = [t for t in teams if t is not me and not t.eliminated_stage]
    start = date.fromisoformat(lg.schedule[0][0]) - timedelta(days=60) if lg.schedule else date.min   # this season: post-draft waivers on
    bids = [b for b in WaiverBid.select().where((WaiverBid.league == lg.id) & (WaiverBid.day >= start))
            if b.team_id and (me is None or b.team_id != me.id)]
    if not bids and all(t.faab_balance is None for t in rivals):
        return {}   # nothing synced to price from: the plan's chip says just "bid"
    left = lambda t: t.faab_balance if t.faab_balance is not None else w['faab_budget']   # noqa: E731

    def beat(x, t):
        ours = (w['tiebreak'] == 'priority' and me is not None and me.waiver_priority and t.waiver_priority
                and me.waiver_priority < t.waiver_priority)
        return max(x + (0 if ours else 1), w['min_bid'])

    def ceiling(paid):   # (price that beats every rival, the rival setting it)
        best = max(((beat(min(left(t), paid.get(t.id, 0)), t), t.name) for t in rivals), default=(w['min_bid'], None))
        return min(best[0], left(me)) if me is not None else best[0], best[1]

    top = defaultdict(int)
    for b in bids:
        top[b.team_id] = max(top[b.team_id], b.bid)
    tops, by = ceiling(top)
    fpg = {}
    if lg.is_points:
        ids = {b.player_id for b in bids if b.player_id} | set(targets.values())
        lines = defaultdict(list)
        for g in GameLine.select().where(GameLine.player_id.in_(list(ids) or [0]), GameLine.season == season_label()) \
                              .order_by(GameLine.game_date.desc()):
            lines[g.player_id].append(g)
        then = {b.id: _fpg_at(lines[b.player_id], lg.point_weights, b.day) for b in bids if b.player_id}
        today = date.today()
        for name, pid in targets.items():
            now = _fpg_at(lines[pid], lg.point_weights, today)
            if now is None:
                continue
            paid = defaultdict(int)
            for b in bids:
                if then.get(b.id) is not None and then[b.id] <= now + SIMILAR_FPG:
                    paid[b.team_id] = max(paid[b.team_id], b.bid)
            fpg[name] = ceiling(paid)[0]
    mine = left(me) if me is not None and me.faab_balance is not None else None
    return {name: {'bid': fpg.get(name), 'tops': tops, 'by': by, 'left': mine} for name in names}

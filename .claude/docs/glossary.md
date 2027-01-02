# Glossary

One line per term this app uses its own way. Rename a concept, edit its line.

## League and roster
- **Claim**: any pickup, free agent or waiver; both use `claims_per_week`, no carry-over (`league_rules.py`)
- **Free agent**: on no team. Pickup lists: not Out, waivers included (`get_available_players`); player card: Out yes, waivers no
- **Waiver day**: first day a claim on him can land; blank once he is a free agent (`league_player_flags.waiver_until`, both platforms' hourly sync)
- **Pinned rule**: set by hand; a sync reports the difference, never overwrites (`sync_rules`)
- **Stage**: guillotine block of weeks; after each but the last the worst records are cut (`elimination.stage_weeks`, `league_rules.py`)
- **OVR**: 0-100 on unpunted categories, 50 = average drafted player (`_overall_display`)
- **TB, TF, W**: times blocked and technicals (fewer is better), team wins in his games; keys `BLKA`, `TECH`, `WIN%` (`leagues.py`)

## Fantrax vs Yahoo
- **Week**: one matchup, a few run 14 days; Fantrax "period" (`leagues.py`)
- **Claims used**: Yahoo `roster_adds`; Fantrax gives claims left (`claims_left`)
- **FAAB**: Fantrax "claim budget" (`fantasy_teams.faab_balance`)
- **IL**: Yahoo IL and IL+, Fantrax "Injury Reserve"; not in `roster.size` (`league_rules.py`)
- **Canon**: lineups and stats the platform itself counted for played days, not our guess (`canon.py`)

## Week plan
- **Keep value**: two things. what holding a player past this week is worth: in this week's plan his share of my title chance (`title_odds.values`, 100 FPTS a point), in next week's plan the same over the weeks after it at that week's own price (`next_values`), and as the fallback and further out the FPTS he adds over the four weeks after, above a replacement (`keep_values`); FPTS/g deciding who is too good to drop (`keepers.py`)
- **Stakes**: 0.25-4x on a later week's keep value: how much a point matters there vs this week (`week_stakes`)
- **Continued plan**: next week's plan, from the roster this week's plan ends with (`end_state`)
- **Frozen day**: untagged player left in IL: Yahoo's stored lineup plays, adds blocked (`score_judge`)
- **Market**: best free agent not on waivers, FPTS/g (`build_instance`); in trades, value as other managers see it (`market_values`)
- **Contested**: waiver player well above the market; adding him takes a bid (`build_instance`)
- **Doubtful**: any day-to-day tag, not just D; his next game only (`get_day_to_day_players`)
- **Returning**: Out player likely back this week, chance per day (`returning_players`)
- **Play rate**: share of his team's games a healthy player plays; week view cuts finished long absences, season view counts them (`availability.rates`)
- **Scrub**: my player the keep rule doesn't protect; never offered in a trade (`trade_board.py`)

## Projection and minutes
- **`_proj` / `_projected`**: projection before any game / THE projection, moved by preseason and real games (`player_stats.py`)
- **Spec U**: the real-games half of that (`inseason.py`)
- **Week clock**: faster minutes average for his next few games, `MIN_week` (`week_minutes`)
- **Role delta**: minutes gained or lost to who is out, beyond what his average already holds (`role_minutes.py`)
- **Opp column**: opportunity, not opponent: tonight's minutes minus projected (`_rotation_json`)
- **SLIP**: measured odds he is back x days after his stated return date; long dates only (`role_minutes.py`)

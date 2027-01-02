# Frontend

## Colour schemes

Four schemes, picked with the dots in the header: Podium (default), Hardwood, Banner, Press Box
(light). The pick is per browser (`localStorage` `fantasy.theme`) and sets `data-theme` on `<html>`.

- **Colours are CSS variables, defined once in `frontend/tailwind.config.js` (`THEMES`).** Tailwind's
  `gray-*`, `white`, the status families (`red`, `green`, `amber`...) and the tokens below all read
  them, so components keep ordinary classes (`bg-gray-800`, `text-white`, `text-green-400`).
- **`gray` is a role, not a colour:** 900 page, 800 panel, 700 rule, down to 100 text. `white` is the
  strongest text. Press Box runs the scale the other way and mirrors every status shade
  (300 <-> 700), which is why pale-on-dark classes still read on paper.
- Tokens: `nba-orange` = the scheme's accent, `onaccent` = text on it, `head` = header bar,
  `th` / `onth` = table header and its text (`nba-blue` is an alias of `th`), `row-mine` /
  `row-hover` = the draft board's opaque row colours.
- **Never write a hex or `rgb()` literal for a neutral, accent or status colour in a component.**
  In inline styles use `rgb(var(--gray-400))`, `rgb(var(--white))`, `rgb(var(--green-400))`. Text on
  the accent is `text-onaccent`, never `text-white` (Banner's accent is gold).
- Adding a scheme: one entry in `THEMES` plus its id and label in `src/theme.js`.
- Not themed: `bidColor.js` (unused by the UI), the Draft Day chart colours, `fantasy-gold/silver/bronze`.

## Logo

`components/Logo.js` and `public/favicon.svg` are the same drawing with fixed colours (it does not
follow the scheme). Change both together, then run `python frontend/scripts/make_icons.py`.

**Home-screen icons are PNGs** (`apple-touch-icon.png`, `icon-192.png`, `icon-512.png`), rendered
from `favicon.svg` on an opaque tile by that script (Edge/Chrome headless + Pillow). iOS ignores SVG
touch icons and shows a letter instead. `public/manifest.json` must exist: a missing file gets
`index.html` from `serve_frontend`. Tile colour is `TILE` in the script.

## Pull down to sync

`PullToSync.js` (touch, every tab; owner 2026-12-26: "drag down to refresh but not super easily accessible"): one finger starting with the page
at its very top, 220 px down, held there 0.3 s (owner 2026-12-26: 0.7 s was too long), then let go. Nothing shows before 90 px; a sheet, menu or scrolled list keeps its own drag. Runs
`POST /api/roster-sync/league` (ops.md): my roster (~2 s), then the whole league behind it. The page updates after each: Matchup and Standings in
place, Tonight and Trades start over after the first only. "Only your roster synced" = the league part failed or took over 3 minutes.

**Coming back to the app** (`onReturn.js`: phone app or tab shown again, window focused; owner 2026-12-26) checks my roster on every tab (`App.js`,
`POST /api/roster-sync`, 3 tries while a waking phone reconnects) and updates the page the same way as the pull's first step, only when the roster
version differs from the one on screen. Other teams, waivers and scores are not part of it. Off while a draft board is up (it would remove hand-entered players). Opening the app checks on Matchup only.

## Live draft refresh

Draft mode (and, in draft season, a league with a draft plan) reloads players and teams every 60s (App.js; skipped while the tab is hidden), because
`pull_fantrax.py draft --watch` writes picks behind the page's back. Values recompute in the browser
from those rosters. Typed bids are DraftBoard state and survive the reload.

## Player card

Tap a player's name on Daily Leaders or Player Rankings (`PlayerName`) -> `components/PlayerCard.js`
(design A of the 2026-10-17 mockups: centred card from `sm`, bottom sheet on phones, drag the header
down 80px to close; Esc, the scrim or x also close). `GET /api/player-card?id=` (or `?name=`), `player_card.py`.

- **Phones fit 9 stats** (8.15rem label + 1.85rem stat columns, `--pc-*` in index.css; sm+ keeps 11rem/2.75rem).
- **Averages** (games, mpg and age (`72 games · 32mpg · 24 yo`) sit in the label's sub-line, no Min column; the game log tacks minutes on after the date) in the league's categories, Daily Leaders' column order (points leagues: FPTS first):
  "<season> Season", then "<season> Running Projection" (the `'_projected'` timeframe: projection moved by his
  preseason and then his games, projections.md "In-season update"; the plain projection until either exists).
  Behind "N other seasons": "<season> Preseason" (at his projected minutes: preseason minutes are rotations)
  and the older seasons (the latest past one stays visible). Delta under each vs the season from 10 games,
  else vs the running projection; percentages in points; grey under 6% / 1 point. Values are tinted with
  Daily Leaders' `zAura` (z of the average game; none on the Running Projection row). The same name labels
  that choice in every tab's stats dropdown (`statOptions`).
- **Game log**: regular season then preseason (`preseason_lines`, never in season totals), scored by
  `daily_leaders.score_line`, so tints and Z equal the board's. Stats the source lacks per game (NBA
  rows: BLKA; preseason: TECH) show '–' and leave the game's Z; season BLKA comes from the player's totals.
- **Performance**: `PlayerCardProvider` wraps `<App>` in `index.js`, so opening a card re-renders no
  board. The request starts on tap and is cached 2 min per league + player. Only opacity/transform
  animate (`.pc-card` / `.pc-scrim` in `index.css`: ~160-190ms in, ~110-140ms out, none under
  reduced motion); the card unmounts after the close animation.

## Tabs (owner, 2026-12-08; reshaped 2026-12-09)

Five tabs, the same on every screen (`App.js` `ALL_TABS`, `components/AppNav.js`). The app opens on **Tonight**
(owner, 2026-12-25; `/draft` opens Draft in draft mode, else Players), except **on a phone outside game hours with no
lineup conflict today: Matchup** (owner, 2026-12-26: who to start only matters with a conflict). `landingTab` decides once
per page load, under the loading screen: never a tab drawn and then swapped (owner). Game hours = `boardLeads`, conflict =
`/api/start-day/status`; either one unreadable (or no answer in 5 s) = Tonight. Returning to an open page keeps its tab.
Desktop: a row under the header (draft-mode pill at its right), **Tonight, Matchup,
Players, Standings, Trades**. Phones: a fixed bottom bar (icons + labels, `BOTTOM_NAV_HEIGHT`) ordered **Standings, Players,
Tonight, Matchup, Trades** (`PHONE_ORDER`, owner 2026-12-25: Tonight in the middle); the page pads its bottom by it and
exposes `--nav-h` so full-height boxes (DraftBoard) stop above it.
Draft mode shows **Draft** (with a draft plan), Players, Standings, Trades. **Draft mode exists only in draft season** (owner,
2026-12-08; `player_stats.draft_window`, in the `/api/fantasy` config): 30 days before the stored opening day to the day
before it. Outside it the switches (desktop pill, phone menu), the Draft tab and the live draft reload are gone, whatever
was stored. Next season's window opens once its schedule is pulled (`python pull_api_data.py --season 2027-28`). Merged pages and where they went: Start and Live (Daily Leaders) -> Tonight (below); Projections ->
Players (`Players.js`, a Rankings | Projections `Segmented` switch in the toolbar slot where Tonight has Best | Pace, kept
there in Projections); Team Standings + the Fantasy Teams panel / phone Teams tab (`league`, `teams`) -> Standings; Weekly Pickups -> Matchup.

**Tonight** (`Tonight.js`, owner 2026-12-09: "Tonight best describes the live tab, the games tonight"): the live board
(`DailyLeaders.js`) plus the decisions (who to start on a conflict day, right of the pickups from `lg` so their toolbar keeps the left edge, above them on phones;
the tab gets a pulsing dot then; pickups `TonightPickups.js`). The board leads from the first scheduled tip-off until 8 am Eastern,
whatever date it shows; the decisions lead otherwise. One rule, `daily_leaders.board_window` ({from, until}, poller's cache
only), sent in the `/api/fantasy` config and with every board load; the page compares it with its own clock (`boardLeads`), so a
page left open is not stuck on an old answer; one that has run out reloads the board, neither block showing meanwhile. **Tiles over the pickups** (owner, 2026-12-29): while the decisions
lead, tonight's scoreboard sits on top. **The scoreboard is the first row on both views at every width**, the controls (sort included) under it
(owner, 2026-12-29: "scoreboard first before the other stuff"; never back inside the toolbar row). **No explaining text** on Tonight (same day):
no "Pickups tonight" title, lineup count, season-averages note or "no game has tipped" line. A board with no stat lines hides its chips and sort.
A board day with no tiles of its own keeps the row's height (invisible), so the date buttons don't move under the finger. A tap narrows the pickups to that game, a second tap opens TV channels. They are `tonight`, not the board's
games (before noon Eastern the board shows last night): in the `/api/fantasy` config until the first tip (painted with the pickups; live
scores would churn its ETag) and in every `/api/daily-leaders` answer, whose `tonight.next_refresh_at` also times the board's refetch. The
board leaves its own tiles out while it shows that same date. **No flash, no swap in use** (owner, 2026-12-24): under a leading board the
decisions stay hidden until it has loaded, and the order changes only on opening or returning to the page or after a minute
without a touch. The order used to hang on "today's stat lines", which put the pickups on top after midnight Eastern and on
stepping to another date. The blocks swap by CSS `order` so the board never remounts (keeps its fetch and refresh
timer). **The board shows the whole box score on every width** (owner, 2026-12-25 on phones: "I always have to expand it";
2026-12-30 on desktop too): no standouts cut, no "Show all". Don't bring one back. The number beside a line is the player's rank in the league (Player Rankings' #, `playerRanks`), never his place in
tonight's list, in either sort (owner, 2026-12-25: "4th best fantasy player" matters, "4th best performer today" doesn't);
'–' = outside the 400 the players list carries.

**Trades** (`Trades.js`, owner 2026-12-09): a tab in every league; the offer board (`TradeBoard.js`) where the league
has `trade_finder` (Courtside, points), a "not built for this league yet" note elsewhere until it is built out.

**Standings** (`Standings.js`): one ranked table: pinned
team cell (rank chip, name, owner, starters' OVR in category leagues), each category a filled chip (value over rank; green near the top,
red near the bottom, grey mid-pack, the Matchup chip family). Points leagues show real results only (owner, 2026-12-26: no projected FPTS column): a **Per game / This week / Totals**
toggle drives **Scored** and **Allowed**. Totals: the season's FPTS summed from `matchup_results` (finished weeks; equal
to Yahoo's points for / against for all 14 Courtside teams on 2026-12-26). Per game: that over the weeks played (a
"game" is a matchup). This week: the platform's scoreboard so far (`canon.scores`, 90 s cache; `-` when it can't be
read). **Title** (owner, 2026-12-29), first of the three: every team's title chance (`/api/plan-odds` `teams`, Matchup's numbers when it stands on its default week and stats, "…" while
they are priced), under mine the ticker, "▼1.7": its change in points since last week ended (`title_odds.last_week`; owner, 2026-12-27; none
when nothing was priced last week). Ranked by Scored in the view picked (tap Title or Allowed to rank by it). Rank 1 and green = the most in every column
(owner, 2026-12-27: more Allowed is better); no number yet: `-` chips, ordered by season points scored; no playoff line (that order is not the
standings) and no Healthy box (it only moves projections). Tap a row: that team's roster opens under it (slot,
OVR; points leagues FPTS a game and the Players tab's # instead, both in the stats picked above, owner 2026-12-26; injury pill, x = take him off, confirmed; Edit team). My roster starts open. Tap a category header to rank by
it, or **W-L** to rank by the real record (`standing` from the API); points leagues show no tie column (owner, 2026-12-28).
The playoff line shows by record (owner, 2026-12-28) and in a category league's overall order; guillotine cut rows only in the overall order. Teams the ranking leaves out (eliminated) list last,
dimmed. Add/edit/delete/eliminate: `TeamEditModal.js`; "+ Add team" sits under the table (syncs normally make teams).

## Matchup page

Owner's design, settled over 16 mockup rounds (2026-12-25/26; `.horizon/matchup-mockups-2026-12-25/README.md` has every ruling, `r16/page.html` the
model). `components/LineupOptimizer.js` loads and assembles, `components/matchup/` draws (`Top`, `Moves`, `Lineup`, `Roster`, `parts`), `src/matchup.css`
styles (every colour a scheme variable; the page's own `--mx-*` ones are at its top, Press Box included). It replaced the pickup desk (category
grid, candidate list, two plan cards): the plan solves for that list. Data: lineup-optimizer.md "Matchup page payload".

- **One scroll, no tabs, phone first.** Under 1000px one column (max 560px); laptop: scores + moves beside lineup + roster; from 2000px roster
  beside lineup, games two across. Week, stats and Refresh sit at the very end.
- **This week leads, next week is quiet** (smaller, grey, the chance with no word under it: owner 2026-12-26): more unknowns, so never the same weight.
- **This week:** both scores, the win chance (with the moves made) between them. The light follows the odds (`lamp`): none at 45-55%, red under, green over,
  stronger toward certainty; no bar, no hard edge. Before the first game the big numbers are the projections.
- **The week = two bars** (points leagues, `Race`): a segment a day, as wide as its points, softly toned against projection (`dayTone`: grey, moss, clay), the over / under
  printed in each: a tile is never narrower than its number, out of proportion if need be, a day of no points included (owner, 2026-12-26); days to come plain and dim. Both end at the projected totals. **No colour key, no stripes.**
  Beside the name the games count (`gamesText`, as in category leagues), not the week's total against projection (owner, 2027-01-02).
- **Category leagues: the two bars are categories** (`CategoryRace`; owner, 2026-12-31, "two bars"). Each category is a piece as wide as that team's chance to take it,
  surest first, so length = expected categories and tracks the win chance closely; the white mark is half of them. Safe ones faded, close ones bright (`contest`), named on
  the favoured side. Beside the name "9/29 (20 games left)", just "31/31" with none left. Rejected: a segment a day of games ("looks like I'm losing": length was games),
  one shared line or wider close ones (both count favourites: 5-4 while the odds read 46%). Mockups `.horizon/race-mockups-2026-12-31/finish.html`.
  Checking these bars in jest: jsdom drops `color-mix()`, so a `render()` shows them colourless; use `renderToStaticMarkup`.
- **Next week has no day tiles** (owner, 2026-12-26). In a category league a tap opens the chance per category.
- **One win chance per week, with the moves made; "↑ from 47%" under it** (`From`, both weeks; owner 2026-12-26, picked from mockups: no
  sentence, no second projection). This week says "to win" there when the moves change nothing.
- **Pickups left under each side's projection** (`mx-picks`; owner 2026-12-26), mine and the opponent's, both weeks; not on a finished week.
- **Title chance in brackets after each name** at the top, "You (16.4%)", "Opponent (0.0%)" (`Named`; owner, 2026-12-29: moved out of its own card
  beside next week). This week's matchup only, with my moves of this week made; not in a `keep` what-if. Points leagues only (`usePlanOdds.js`,
  shared with Standings, which also has the weekly ticker).
- **Next week's moves open under its card on a tap** (chevron): the plan's days, or a category league's next claim once this week's is used.
- **Moves** (this week's only), soonest first, each **a slip of two short rows** (`Slip`; owner, 2026-12-29, "Rows" from mockups in
  `.horizon/pickup-cards-2026-12-28/`: less scrolling, about 430 px against 2,000). No day headers, no "nothing due" days, no big card for the
  next one: date over deadline ("Today" / "9 PM"; "Now" alone), the pickup over "drops X", each with his next four games (`Days`: this week's
  lit, then next week's faint; a corner dot = a hurt teammate swings that night), right +% to win over his points this week. The title
  chance shows only when not 0.0: in place of the points, or on top when the week gains under 1%. Under 380 px a faint fourth day goes. In a race for the reset the backup ("If he's gone: X") is a third row. No move
  to make (no add, IL move, kept player, bid card or error), or a finished week = no section at all: no "no move helps" line, and a warning
  alone never opens it (owner 2026-12-26/27).
  Tap a slip: the card. Add on his NBA team's fading colour, the drop under him, dimmer: a tile per game left with projected points (minutes
  in a category league), the hurt teammate's dot (red out, amber questionable) and the swing if he sits / plays, next week's strip, the
  Add button, the bid and backup, who else, and "Keep X" with its price (a what-if, both weeks).
  A player back from IL is a slip in this timeline, never a section of his own (owner, 2026-12-28): "Jalen Johnson" / "back, drops AJ Green",
  right his chance to play the first night the plan counts; a tap shows the chance each night. The plan names no pairs: he takes that day's drops no pickup used, in order.
- **Lineup:** a margin per night (this week coloured, next week small and grey, blue dot = move due), then the night by NBA game. A finished player's points
  glow with Tonight's `zAura` on (points - projection) / `NIGHT_SD` 13 (the measured spread of one game); a category league glows each stat by its z.
  Unplayed = "~27", grey. My pickups are blue. Box scores: `/api/daily-leaders`, refetched when due. A category league shows only tonight under
  "Tonight": the games and each side's players, no "Lineup" heading, night strip or played / to come counts (owner, 2026-12-30). The games stay.
- **Roster:** a row a player, lock = never drop (stored on this machine; on the public site, which can't write, a what-if for the visit), what happens to him,
  ten nights ahead (wide screens print each night's points). Free-agent search at the end.
- **A team's name (You / the opponent) opens Standings** with that roster alone open, scrolled to (`TeamName`, `App.openTeam`; owner 2026-12-26); plain text
  against the league average. The next-week card is a `div` so the names inside it can be buttons.
- Full names everywhere; opponents by the manager's name when the platform gives one. Roboto on this page (owner, 2026-12-25), Inter elsewhere.
- **Week shown:** the current week until 11 pm on its last day, then the next (`defaultWeekStart`), whatever claims are left; a picked week lasts for the
  visit, never stored.

## Opening the app

Measured 2026-12-14 (public URL, desktop, warm): data in at 1.66 s before, 0.19 s after. What keeps it there: `/api/fantasy` from
the server's cache (lineup-optimizer.md "Page cache"), gzipped, a 304 when unchanged; the stored league's data asked for beside
`/api/leagues`, not after it (`loadLeagues`); `/static/*` cached for good (hashed names); the Inter stylesheet loads without
blocking the first paint (`media="print"` swap in `index.html`). An open in the seconds right after an input changed still
waits 1-3 s for the rebuild: the old list is not served meanwhile, so a write always shows in the next response.

## Deploying a change

`npm --prefix frontend run build` empties `frontend/build` first, so the live site 404s for the whole
build (3+ minutes when the box is busy). Deploy with `ops\windows\build-frontend.ps1` instead: it builds into
`build-next` and renames it in only on success; a failed run leaves the live build as it was. A build killed by a
timeout leaves node children running on Windows; kill the tree (`taskkill /T`) before starting another.

## Phones

Target a 390px-wide phone; nothing may scroll the page sideways (wide tables scroll inside their own
box). Phone styles are the unprefixed classes, `sm:` restores the desktop look, so a desktop change
must keep its `sm:` twin.

- **Phones keep only what drafting needs on screen; levers are one tap away.**
- Header: one row, logo + league picker + a menu button (colours, Draft mode switch in draft season, Settings, guillotine stage). No New league button anywhere (owner,
  2026-12-08: a Claude session sets leagues up); only the no-league empty state offers to create one.
- Tabs are the bottom bar (see Tabs); the draft-mode pill is desktop-only (phones: the menu switch).
- Rosters live in Standings (tap a team); there is no Fantasy Teams panel above the tabs any more.
- **One desktop toolbar row** (`Toolbar.js`; owner 2026-12-26: never look for the same toggle on one side of a tab and
  then the other). Box scores, pickups and Players share the slots at the same x (Tonight's row sits under its scoreboard,
  so not the same y as Players'): lead 14rem (date stepper | search | empty on the pickups), Available, My team, a 12rem switch (Best|Pace | Rankings|Projections |
  pickups sort), then Likely to play or the page's own controls. A page without a slot leaves its gap; never let an
  optional control push a shared one (Today and Clear sit at the right end). Shared label = shared word: "Available",
  not "Free agents". Saved filter state stays per tab.
- Under 1800px Players' stats, positions and checkboxes fold into a Filters button (they wrapped into a column on the
  laptop); not in draft mode. Tonight's scoreboard is its own row above the toolbar.
- Player Rankings table (in-season) copies Daily Leaders' geometry so tab switches don't jump (owner, 2026-10-20): bare toolbar row
  (60px min, same on both tabs), pinned 15rem Player column (rank + the owner's two-letter chip under it (`OwnerChip`: first and last word's initials, else the first two letters; a muted tint hashed from the name) (other teams only; `fantasy_teams.owner_name`, the manager's platform name from the hourly roster syncs, else the team name), name, `SG/SF · BOS · 2+4 GP`; no status text: dimming
  and the chip say it), 4rem OVR column (5rem in points leagues), stat cards (value + percentile, tinted), stats in `orderColumns` order. Header
  cells never wrap (a taller header row shifts the table). The GP warning (`small_sample`) scales with days since the first game
  (`player_stats.small_sample_floor`, shared by rankings and the Lineup Optimizer): week one flags nobody.
- Player Rankings on phones (owner, 2026-10-22): OVR column hidden; exactly five stat columns (`orderColumns`: PTS, REB, A-TO/AST, STL, BLK) show: each is a fifth of `100vw - 11.375rem` (`STAT_W` in PlayerTable; 11.375 = 1rem page padding + the 10.375rem pinned column). Shrinking cells by feel overshot to 7 columns; keep the explicit width. The cell stacks value over percentile and the punt checkbox sits under the label. `sm:` restores the side-by-side card and OVR. Sort arrows are desktop-only (they cost the fifth column).
- Player Rankings name cell (owner, 2027-01-01: names cut to `B..`, games cut mid-letter): tags never shorten the name, they wrap to their own line when they don't fit;
  Yahoo's G / F are dropped beside exact positions (`shownPositions`: every SG fills G); phones drop the word GP.
  Row lines sit on the cells (`border-separate`): collapsed borders get half covered by the pinned cell. So dim a cell's contents, never the `td` (`fadeCell`). Row hover only where a pointer hovers (a tap left it stuck).
- Player Rankings stat cells use Daily Leaders' colouring (owner, 2026-10-22): no card, the value tinted by `zAura`, fed `percentileZ(score)` (percentile -> z: 50 = 0, 84 = 1 SD, 98 = 2 SD); the percentile is muted beside (desktop) / under (phone).
- Tonight tab visual language (owner 2026-11-09): rows dim like taken players in Rankings (opacity-50 taken, opacity-70 lineup unconfirmed) and carry pills instead of text: green Starter, amber Yahoo status, gray "% to play", dashed "Unconfirmed" stamp, yellow waiver day, owner chip. No `*` markers, no footnotes.
- Tonight tab (`TonightPickups.js`): a free agent still on waivers (`/api/fantasy` `waiver_until`, same source as `WaiverChip`) is listed, not hidden, because a bid placed before he clears is how he is won. His row is dimmed (opacity-40, as in Rankings) with a yellow pill for the day he clears; waivers clearing today or tomorrow (bid tonight) also get the yellow left trim. No tint, no explanatory text (owner: too verbose).
- Player Rankings filters **Tonight (Thu Oct 22)** / **Tomorrow (...)**: `plays_today` / `plays_tomorrow` from `/api/fantasy` (NBA Eastern date, `week_schedule`); the labels carry the Eastern date. Per league, in the Filters fold on phones and under 1800px.
- Player Rankings toolbar: search + a Filters button (badge = levers changed from default); stats,
  positions, star premium, available/healthy fold into it.
- Daily Leaders toolbar: one row on phones: `‹ Wed 14 ›` (orange on today; hold it to jump back; tap it for a month calendar that picks on tap, no OK button (`DatePopover`), limited to `season_range`: regular season widened 30 days before, 70 after, `player_stats.season_window`), Avail / Mine chips (no All, no counts; tap the lit chip to return to everything), Best|Pace. Status text, the Today link and the season-averages note (short, under the clock) are desktop-only there; phones keep the note on its own line.
- Daily Leaders: one pinned column (10.375rem, sized so the sixth stat column starts off-screen on a 400px phone: rank, name, team, minutes, game progress; an owner-initial chip under the rank on other teams' players (owner, 2026-10-20: the manager's name, `owner_person`; none on mine, the highlight says it); mine are the highlighted rows (theme colour `mine`: gold on Podium; the same tint colours Draft Board rows); this week's
  opponent's players differ only by name colour `opp` (copper, still inside the 40% dim; `vs_me`, from the league schedule, the first week before the season); a rostered player who sat a finished game
  is listed last with a dashed `DNP` tag (reason in the tooltip); the sub-line ends with `GameProgress` (quarter pips + clock while live, red pulse only on the floor, muted result when final; minutes read `27m` on phones); a red `-TF`-style tag names a category at z <= -2.5, `worstDrag`), Best (FPTS in points leagues) pinned next to
  it (2.375rem: the number only, the pace arrow sits absolute in its top-right corner on phones; on the Pace sort it shows the pace number), then stat columns at 2.25rem. Columns run PTS, REB, A-TO (AST where a league has
  none), STL, BLK, then the league's other categories (`orderColumns`): those five fit at 390px in
  every league, the rest scroll under the pinned pair. Scoreboard chips run ongoing, upcoming, completed (earliest start first within each; `orderGames`), each with a status dot beside the clock (hollow / red / grey, no pulse); an ongoing chip's border is one grey step lighter, a final one is faded. Tapping a chip filters the list to that game (orange
  ring, other chips fade; tap again to clear, another to move; owner chips count within it). Taken rows fade their cell
  contents, not the row: an opacity on the row lets scrolled cells show through the pinned ones. Their category
  tints stay (only the text fades), so a taken player's bad night shows why it ranked low. My rows lay the
  tint as a translucent overlay on the yellow `bg-row-mine` (two bg classes on one cell: yellow won).
  Stat cells (owner, 2026-10-20; filled tiles and inset cards both read as jarring): tiny label over the value, no fill; the value is tinted on a smooth
  gradient of category z (`zAura` in `dailyLeaders.js`: barely from 0.4 SD, full green/red at 2 SD on an ease-out curve: 0.8 SD ~43%, 1 SD ~56%, 1.5 SD ~80%; no cutoff), the glow fades in
  over the upper half (from ~1.2 SD), weight firms up near the top.
  Points leagues tint their box columns too: `daily_leaders._tint_box_columns` fills `z[column]` = fantasy
  points that column paid (FG/FT: made + attempted weights) vs the day's 10+ minute lines, mean/SD, same
  `zTint` steps; columns the league doesn't score stay plain; needs 8+ such lines.
  Desktop is dense (owner, 2026-10-20): tabs and Fantasy Teams (collapsed by default, a muted one-liner) hug the top;
  title, date, owner chips, Best|Pace and status share one wrapping row, under the scoreboard's own row; the "All" chip is gone everywhere (tap the lit owner chip to clear it); "next HH:MM" shows from 2xl up.
- Draft board: the key/legend is off on phones; the room strip is one line (top bid, spot bar, aim %,
  room factor once picks have prices, pace only when it warns) with team chips behind "Teams".
- The board's scroll box fills the rest of the screen on phones (measured in `DraftBoard`), so the
  page never scrolls before the table does.
- Hover-only buttons also show under `[@media(hover:none)]` (touch has no hover).
- Draft board: name column 8rem and bid rail 13.5rem on phones so name and aim/max/value fit the
  first screen; categories and the Draft button scroll sideways.
- **Draft sheet** (`DraftSheet.js`, touch screens only, `(hover: none)`): tapping a name opens a
  bottom sheet: a price dial (`PriceDial.js`, $1 a tick, starts at the room's likely price, drag or
  fling, aim/max/room marked on it), aim/max/room/value chips, +/- $1, then one tap on the buying
  team (mine first). The big price is green to the aim, amber to the max, red past it. Haptics: a
  light tick per $1 while dragging -- `navigator.vibrate` on Android; iOS Safari has none, so the dial
  clicks a hidden `<input type="checkbox" switch>` (Safari 18+ ticks on a switch toggle). Swipe down or tap outside to close. Each pick from it shows an Undo toast for 8s. A drafted
  player's name opens the usual DraftModal. Row swipes are deliberately not used: they would fight
  the board's sideways scroll. Desktop never sees any of it.
- `maximum-scale=1` in the viewport stops iOS zooming on every focused small input. `viewport-fit=cover` makes iOS report
  the home-indicator inset (`env(safe-area-inset-bottom)`, 0 without it), which the bottom bar pads by; the status bar
  style is `black` (opaque), so nothing slides under it at the top.

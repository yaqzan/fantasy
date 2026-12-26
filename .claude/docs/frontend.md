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

Five tabs, the same on every screen (`App.js` `ALL_TABS`, `components/AppNav.js`). The app always opens on **Tonight**
(owner, 2026-12-25; `/draft` opens Draft in draft mode, else Players). Desktop: a row under the header (draft-mode pill at its right), **Tonight, Matchup,
Players, Standings, Trades**. Phones: a fixed bottom bar (icons + labels, `BOTTOM_NAV_HEIGHT`) ordered **Standings, Players,
Tonight, Matchup, Trades** (`PHONE_ORDER`, owner 2026-12-25: the default in the middle); the page pads its bottom by it and
exposes `--nav-h` so full-height boxes (DraftBoard) stop above it.
Draft mode shows **Draft** (with a draft plan), Players, Standings, Trades. **Draft mode exists only in draft season** (owner,
2026-12-08; `player_stats.draft_window`, in the `/api/fantasy` config): 30 days before the stored opening day to the day
before it. Outside it the switches (desktop pill, phone menu), the Draft tab and the live draft reload are gone, whatever
was stored. Next season's window opens once its schedule is pulled (`python pull_api_data.py --season 2027-28`). Merged pages and where they went: Start and Live (Daily Leaders) -> Tonight (below); Projections ->
Players (`Players.js`, a Rankings | Projections `Segmented` switch inside the Rankings toolbar so the search box keeps its
slot); Team Standings + the Fantasy Teams panel / phone Teams tab (`league`, `teams`) -> Standings; Weekly Pickups -> Matchup.

**Tonight** (`Tonight.js`, owner 2026-12-09: "Tonight best describes the live tab, the games tonight"): the live board
(`DailyLeaders.js`) plus the decisions (who to start on a conflict day, beside the pickups from `lg`, above them on phones;
the tab gets a pulsing dot then; pickups `TonightPickups.js`). The board leads from the first scheduled tip-off until 8 am Eastern,
whatever date it shows; the decisions lead otherwise. One rule, `daily_leaders.board_window` ({from, until}, poller's cache
only), sent in the `/api/fantasy` config and with every board load; the page compares it with its own clock (`boardLeads`), so a
page left open is not stuck on an old answer; one that has run out reloads the board, neither block showing meanwhile. **No flash, no swap in use** (owner, 2026-12-24): under a leading board the
decisions stay hidden until it has loaded, and the order changes only on opening or returning to the page or after a minute
without a touch. The order used to hang on "today's stat lines", which put the pickups on top after midnight Eastern and on
stepping to another date. The blocks swap by CSS `order` so the board never remounts (keeps its fetch and refresh
timer). **Phones show the whole box score** (owner, 2026-12-25: "I always have to expand it"); wider screens show only the standouts (`standsOut` in `dailyLeaders.js`; owner: "the players at the top are most
important and only if they hit a certain threshold"): my players (`isMine`, any league: the gold rows), free agents with a pickup signal (`isPickup`), and
nights of summed category z +1 or more (`LIVE_MIN_Z`), or the top 10 by FPTS in points leagues (`LIVE_TOP_FPTS`). A
"Show all N" button under it lifts the cut for the visit (no way back but leaving the tab); an Avail/Mine chip or a tapped game shows everything it
matches. The number beside a line is the player's rank in the league (Player Rankings' #, `playerRanks`), never his place in
tonight's list, in either sort (owner, 2026-12-25: "4th best fantasy player" matters, "4th best performer today" doesn't);
'–' = outside the 400 the players list carries. Measured 2026-12-06 (155 lines): +1 z keeps 34-47 in the category leagues.

**Trades** (`Trades.js`, owner 2026-12-09): a tab in every league; the offer board (`TradeBoard.js`) where the league
has `trade_finder` (Courtside, points), a "not built for this league yet" note elsewhere until it is built out.

**Standings** (`Standings.js`): one ranked table: pinned
team cell (rank chip, name, owner, starters' OVR), each category a filled chip (value over rank; green near the top,
red near the bottom, grey mid-pack, the Matchup chip family). Tap a row: that team's roster opens under it (slot,
OVR, injury pill, x = take him off, confirmed; Edit team). My roster starts open. Tap a category header to rank by
it (playoff / guillotine lines only show in the overall order). Teams the ranking leaves out (eliminated) list last,
dimmed. Add/edit/delete/eliminate: `TeamEditModal.js`; "+ Add team" sits under the table (syncs normally make teams).

## Lineup Optimizer = the Pickup Desk (the Matchup tab)

Owner picked design C of the 2026-10-18 mockups; the category view and comparison were merged 2026-10-26. `components/LineupOptimizer.js`:
scoreboard header (You / week-win chip / opponent, one facts line: dates, live and final games, claims left, games left), then
ONE category grid sorted by your chance as it stands (green on top, red at the bottom): a **Now** column of green/red/grey
chips (green = 55%+ to win the category, red = 45% or less, grey between) and a column per pick (the best, and the selected
one; the runner-up while the best is selected) with his chance and its change from Now (faded when little moves), same row
order, no captions or Helps/Costs headings (owner, 2026-10-26). Owner loves the filled chips (2026-10-27): never replace them with
bare tinted numbers or bars; a restyle is mocked up first, then built. Pick headers print the FULL name (no last names: "Jr", "Smith")
and a claim line: "before 7pm (Oct 27)" for today (7pm hardcoded, no deadline in the data), "Wed Oct 28" for a later day. A Week row on top. Once games are played the header shows
categories ahead now (points so far in a points league) and each category label shows both sides' totals so far
(`progress`, `now_mine`/`now_theirs` from `/api/analyze`, see leagues.md "A week under way"). Click a column header to select that pick. A pick has a **claim day** (the ranking's best; "from Tue" on candidates and column headers; a "Claim on" select moves it, previews are keyed add|drop|day). **Week shown:** the current week until 11 pm on its last day, then the next (`defaultWeekStart`), whatever claims are left; a picked week lasts for the visit, never stored (lineup-optimizer.md). Below: candidates (`/api/pickups`, filters 4+ games / position / helps a category; a search box
tries any free agent with a drop picker) beside the selected pick's header, a days table (his days against my open slots,
daily-lineup leagues only) and a fold with both rosters. Previews are real `/api/analyze?add=&drop=` what-ifs, once per
add+drop, never client maths (only the week-win chance is derived: Poisson-binomial over the category chances). Category
order is `orderColumns`. `/api/analyze` returns `opponent_players` and per-player `days`. Points leagues have one row
(Win the week) and no Helps filter.
Candidate cards (owner, 2026-10-28): the second line is a fixed-column grid (team/pos, games, notes, day dots) so the day dots sit right-aligned in the same place on every card; notes ("from Wed", GP) sit between games and the dots.
Scoreboard (owner, 2026-10-27): no date/claims/games footer line (the week dropdown has the dates). Under each side's score: `n/N claims` (`claims_left`, `opponent_claims_left`) and `left/total games` (expected games still to play over played + left; played = `games_played` from week_actuals `carried['GP']`). A footer only shows live games, league-average / no-opponent notes, partial box scores.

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
- Desktop toolbars (owner, 2026-10-20): no "Daily Leaders" title; the date stepper (Daily Leaders) and the search box (Player Rankings) are the same
  14rem x 42px slot at the left of the row, same look, so the first control never moves between tabs; the rest of the row follows at the same x.
- Player Rankings table (in-season) copies Daily Leaders' geometry so tab switches don't jump (owner, 2026-10-20): bare toolbar row
  (60px min, same on both tabs), pinned 15rem Player column (rank + the owner's two-letter chip under it (`OwnerChip`: first and last word's initials, else the first two letters; a muted tint hashed from the name) (other teams only; `fantasy_teams.owner_name`, the Yahoo manager nickname filled by `pull_yahoo sync`, else the team name), name, `F · BOS · 2 + 4 GP`; no status text: dimming
  and the chip say it), 4rem OVR column (5rem in points leagues), stat cards (value + percentile, tinted), stats in `orderColumns` order. Header
  cells never wrap (a taller header row shifts the table). The GP warning (`small_sample`) scales with days since the first game
  (`player_stats.small_sample_floor`, shared by rankings and the Lineup Optimizer): week one flags nobody.
- Player Rankings on phones (owner, 2026-10-22): OVR column hidden; exactly five stat columns (`orderColumns`: PTS, REB, A-TO/AST, STL, BLK) show: each is a fifth of `100vw - 11.375rem` (`STAT_W` in PlayerTable; 11.375 = 1rem page padding + the 10.375rem pinned column). Shrinking cells by feel overshot to 7 columns; keep the explicit width. The cell stacks value over percentile and the punt checkbox sits under the label. `sm:` restores the side-by-side card and OVR. Sort arrows are desktop-only (they cost the fifth column).
- Player Rankings stat cells use Daily Leaders' colouring (owner, 2026-10-22): no card, the value tinted by `zAura`, fed `percentileZ(score)` (percentile -> z: 50 = 0, 84 = 1 SD, 98 = 2 SD); the percentile is muted beside (desktop) / under (phone).
- Lineup Optimizer (owner 2026-11-09): points leagues hide the category/win-chance comparison grid (only week plans show); leagues with `claims_per_week` of 1 hide both week plans (the category grid covers one pick).
- Tonight tab visual language (owner 2026-11-09): rows dim like taken players in Rankings (opacity-50 taken, opacity-70 lineup unconfirmed) and carry pills instead of text: green Starter, amber Yahoo status, gray "% to play", dashed "Unconfirmed" stamp, yellow waiver day, owner chip. No `*` markers, no footnotes.
- Tonight tab (`TonightPickups.js`): a free agent still on waivers (`/api/fantasy` `waiver_until`, same source as `WaiverChip`) is listed, not hidden, because a bid placed before he clears is how he is won. His row is dimmed (opacity-40, as in Rankings) with a yellow pill for the day he clears; waivers clearing today or tomorrow (bid tonight) also get the yellow left trim. No tint, no explanatory text (owner: too verbose).
- Player Rankings filters **Tonight (Thu Oct 22)** / **Tomorrow (...)**: `plays_today` / `plays_tomorrow` from `/api/fantasy` (NBA Eastern date, `week_schedule`); the labels carry the Eastern date. Per league, in the Filters fold on phones.
- Player Rankings toolbar: search + a Filters button (badge = levers changed from default); stats,
  positions, star premium, available/healthy fold into it.
- Daily Leaders toolbar: one row on phones: `‹ Wed 14 ›` (orange on today; hold it to jump back; tap it for a month calendar that picks on tap, no OK button (`DatePopover`), limited to `season_range`: regular season widened 30 days before, 70 after, `player_stats.season_window`), Avail / Mine chips (no All, no counts; tap the lit chip to return to everything), Best|Pace. Status text and the Today link are desktop-only.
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
  title, date, owner chips, Best|Pace, scoreboard and status share one wrapping row; the scoreboard drops to
  its own scrolling row only past `INLINE_GAMES` (8) games; the "All" chip is gone everywhere (tap the lit owner chip to clear it); "next HH:MM" shows from 2xl up.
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

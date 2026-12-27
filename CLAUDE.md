# PoE Stash Sorter — project brief

A Windows app for **Dan's Workshop** that auto-sorts a Path of Exile stash tab **by item type, in place**.
This file records every decision made with the user while designing it. Follow it; ask the user before changing any decision.

## Status (v0.5.0, 2026-12-28)
- **Tab sets (v0.5.0)**: sort several tabs as one. NOT yet run on the real game - only on a pretend game made from
  Dan's screenshot. First real run: Scan on Spare1 + Spare2, Dan checks the plan, then Start with him watching.
- Built: Calibrate, Scan (search-based), the planned-layout preview, Settings (Sort/Kill hotkeys, editable term
  list, wait per search, pause between clicks), D1 icon. Hub tile since hub 1.7.0.
- Validated on Dan's PoE2 D1 tab (quad, 220 items): every footprint exact, every item typed, all fit.
- Sort (real moves) worked on Dan's first D1 run (v0.2.0). His feedback → v0.3.0: a ring had filled a gap in
  the one-hand weapon band (fixed: "intruder" repair pass), sort each type by item level high to low, go faster.
- **Item level**: 8 extra searches per scan (`ILVL_TERMS`, bit patterns of the tens and units digits, e.g.
  '"item level: [2367][0-9]"'), combined by `apply_levels`. NOT yet confirmed on the real game that the
  "Item Level:" line is searchable - check the scan status ("item levels read for N") and `last_scan/L*.png`.
  Ordering is level high→low among items of the same type AND size (mixed sizes stay biggest-first, otherwise
  the band packs badly - tried, it scattered items). Setting `levels` (on by default).
- Speed: shorter click sleeps, reuses the last check's picture, polls every 25 ms, and the plan's time
  estimate uses the measured seconds per move from the last sort (`sec_per_move`). `move_ms` (Settings →
  Pause between clicks) is the main knob; Dan's first run was at 130 ms.
- Sort UI (Dan picked "D then C" from the mockups): Sort → scan if older than 10 min → **plan screen** (items to
  move / already in place / inventory trips / estimate, Now + After grids, Columns/Rows toggle, pre-flight
  checks: stash open, planner found room, kill key set, cursor check calibrated) → Start (or Sort hotkey again)
  → window shrinks to a **slim bar** in the gap between stash and inventory (count, item type, "about 0:38 left",
  kill key) → finish screen with "Show before / after" (same two grids) - or on a stop the bar turns red with the
  reason and the full window returns with a red card: reason + "Now: Helmet → column 9, row 4".
- **Fill direction** (Dan: "sort horizontally or vertically depending on how I feel"): `settings["fill"]` =
  "columns" (types form vertical bands, top-to-bottom then left-to-right) or "rows" (horizontal bands).
  Toggle on the main preview and on the plan screen; saved.
- You (Claude Code on the user's PC) build, test and tune it here.

## Tab sets (Dan, 2026-12-28)
- Dan: sort "Spare1" and "Spare2" "as one tab", all body armours in one tab, same rules as the normal sort, a separate
  setting next to it, switching tabs by clicking the list to the right of the stash. "Whatever seems natural" for
  which type goes where. Must work for any tabs he picks, so another league or stash just needs the tabs picked again.
- Main screen: "Sort: Open tab | <set> | + Tabs". Scan/Sort and the Sort hotkey act on whatever is selected.
- Picker: photographs the tab list, Dan clicks rows. A tab is remembered by a picture of its row (icon, name, colour)
  plus pictures of its look-alikes (`not`), never by position; `find_tab` scrolls the list if it isn't on show.
  The open tab's row is drawn lighter, so the picker opens its neighbour for a moment to see it normally.
- Tab list at 2560x1440: rows 31.44 px apart from y=123.3, x 917..1061; the open tab has a reddish arrow at x 891..915.
- `plan_tabs`: every type whole in one tab, fewest items changing tab; splits a type only if nothing else fits (the plan
  screen says which). Items without a seen outline stay in their tab.
- `TabPlanner`: items change tabs through the inventory in batches; on arrival they go to their spot or any free space
  (tidied later). A tab is only clicked with an empty cursor, and before any drop the arrow must be at the right row
  and the tab must look exactly as expected.

## Files
- `stashtabs.py` - tab sets: the tab list on screen, which type goes in which tab, moves across tabs. Pure Python.
- `stashcore.py` - everything testable without Windows: `Shot` (raw BGRA screenshots), `Grid`, frame finding,
  quad/normal detection, cell reading, search-outline parsing, item assembly, packing planner, settings, hotkeys.
  Pure Python (no numpy/OpenCV) to keep the exe ~14 MB.
- `sorter.py` - window, Win32 capture (BitBlt) and input (SendInput, tagged "POES"), hooks, Calibrate, Scan.
  Data next to the exe in `poe_stash_sorter_data\` (settings.json, errors.txt, last_scan\ = PNG of every
  search + scan.json - look there first when tuning).
- `tests/test_sorter.py` (`python tests/test_sorter.py`, needs Pillow) - fixtures are crops of Dan's real D1 tab.
- `make_icon.py` - renders `assets/icon_draft_D1.svg` with headless Chrome + Cinzel (assets/fonts, OFL) into
  `sorter.ico` (words dropped at 16-32 px) and the tile picture `assets/app_poe-stash-sorter.png`.

## What we measured on Dan's client (PoE2, 2560x1440 Windowed Fullscreen)
- Stash grid frame lines at x=20/866, y=166/1012; cells start 3 px in: 840 px = 24 x 35 (quad) or 12 x 70.
  Inventory 12 x 5 at (1696, 788), 70 px. UI scales with window height (h/1440), inventory anchored right.
- Cell backgrounds: empty ~black, item navy (~3,3,30), unusable item dark red (~44,2,2). Grid lines run
  through items, so the background alone can't split neighbouring items.
- Stash search ("Highlight Items" box, bottom left; Ctrl+F focuses it, Ctrl+V pastes): non-matches turn grey,
  every match gets a 1-px outline (235,184,121) exactly inside its footprint -> type AND exact footprint.
- Search syntax: quoted regex works (`|`, `?`, `"."` = everything) but `^`/`$` anchors match NOTHING.
  The hidden item class is searchable: `"item class: helmets"` is exact. Crest Shields carry their own class
  ("Crest Shield"). Classes seen on D1: body armours, helmets, gloves, boots, shields, crest shields, quivers,
  talismans, traps, one/two-hand weapons, belts, rings, amulets, jewels (Ruby/Emerald/Sapphire), currency.
- Hovering an item shows the class line under its name - handy to identify anything a term misses.

## Where things live
- Workshop root: `C:\Users\Dan\Dan's Workshop` (portable — never hard-code AppData paths).
- Install the built app at `apps\PoE Stash Sorter\PoEStashSorter.exe` with its settings in `apps\PoE Stash Sorter\poe_stash_sorter_data\`, matching the other apps (e.g. `apps\PoE Logout\PoELogout.exe` + `poe_logout_data\settings.json`).
- Look at how **PoE Logout** and **PoE Flip** are built and registered in the hub (repo `Danielb1606/DansWorkshop`, `workshop_data\`) and copy that pattern for: the hub tile, card art (screenshot of the app's main window), update checks, and running as administrator without a UAC prompt.
- Workshop rule: the app's taskbar icon must match its tile picture.

## Game order
- **PoE2 first.** PoE1 support much later, behind a PoE1/PoE2 toggle in the app (PoE Logout has the same kind of toggle).
- The user plays at **2560×1440**. Use Windowed Fullscreen.

## What "sort" means
- **Tidy one tab in place, grouped by item type**, or a chosen set of tabs as if they were one (v0.5.0).
- Packing order: biggest footprints first (body armour, shields, two-handers), then 2×2 (helmets, gloves, boots), then the rest (belts, flasks, rings, amulets, jewels, currency, etc.), so the result packs tight with no stranded large items.
- Normal (12×12) and quad (24×24) tabs.

## How it identifies items
1. One screenshot of the empty-search stash → find occupied cells and each item's footprint (flood-fill connected occupied cells; empty-cell background comparison).
2. **Use the in-game stash search box** (the user's idea): type a type term, wait for the highlight, screenshot; highlighted (non-dimmed) cells = that type. Repeat per type (~15 searches), then clear the search. Brightness compare vs the unfiltered shot.
3. Search terms live in an editable list in settings, per game. Use anchored regex where possible to avoid over-matching (e.g. "ring" matching "Searing"). First match wins in a fixed order; flag items matched twice. Validate the starter list on the user's real tab.
4. Icon template matching only as a fallback for anything no term catches.

## How it moves items
- **Inventory used as holding space** (chosen because the user's main tab is full of multi-cell gear; swap chains rejected). Batch items into the inventory, place back in planned order, repeat.
- 1×1 swap optimisation is a possible later speed-up only; not v1.
- **Plan everything first, then execute**: compute the whole layout and move list up front (ordered to minimise clicks, mouse travel and inventory trips; skip items already in place). Then run moves back-to-back, **verifying each move with a tiny screenshot of just the affected cells**. On mismatch: pause, rescan, re-plan from the real state, continue. Stop fully if re-planning fails twice.
- Wait for the game to confirm each move; tune timings on the real client.
- Refuse to start unless the inventory has room for at least one of the largest items.

As built (v0.2.0, `stashcore.Planner` + `sorter._sort`):
- Layout (v0.4.0): `lane_layout` (columns: 2-wide lanes, one solid block per type, only continues in the lane next door)
  or `shelf_layout` (rows: one shelf per item height). Types never fill each other's gaps. Only if the tab is too full for
  that, `_gap_layout` (the old way): first fit in pack order; on a nearly full tab, falls back to looser orders (size before type inside a
  group, then biggest first) so nothing is left over. Identical items (same type and size) already on a slot of
  their kind keep it.
- Moves are always **pick (click) + drop (click) into cells checked empty right before** - never a swap. Order:
  parked items go home first; then any item whose spot is free; else move what blocks the earliest slot - into
  stash cells no waiting item needs, else the free stash spot needed latest, else the inventory.
  D1 simulation: ~273-298 moves, 8-16 inventory trips, ~3.5 min estimated.
- Drop point = target footprint centre, +0.25 cell on even sides (same cell under round- or floor-snapping).
- Every click point is checked to be inside the stash or inventory grid rectangle, else it stops.
- After each drop the mouse parks on the "Stash" title; it polls the cells until the item shows at the target
  and the old cells are empty (0.9 s). If not: compares the park spot with the calibration picture
  (`park_ref`) - something on the cursor → stop with "An item may still be on your cursor"; else looks again
  (1.2 s) and gives up after 2 such misses.
- A picture is only reused for the next move if the WHOLE grid reads as expected (`watch_landed`, `reads_like`): an
  item's info popup lingers after a drop and makes cells look full (or empty). If the next spot looks taken, it looks
  again for 1.5 s (nothing is held then) and only then stops, saving `last_scan\stopped.png`.
- A stop also says how many stash items are still parked in the inventory (a rescan only sees the stash).
- Before starting: the live stash must match the scan cell for cell, else "the tab changed - press Rescan".
- Simplification vs the brief: a mismatch does not run a full rescan + re-plan mid-sort; it stops and Sort
  (which rescans) carries on from the real state.

## Safety (non-negotiable)
- Kill key stops instantly. Also stop if the PoE window loses focus or any verification fails.
- **Never release an item outside the stash or inventory grid** (no dropping items on the floor — Hardcore account).
- Preview mode (Scan) never moves anything.
- The user understands GGG's one-action-per-keypress rule and has chosen to proceed; do not add anything that hides or disguises automation.

## Controls
- **Hotkeys ship unbound**; user binds Sort and Kill in Settings. Allow multiple keys per action like PoE Logout does.
- Sort button in the app does the same as the Sort hotkey; Sort runs a scan first if needed.

## Window layout (user picked "B + C" combined)
Graphite-and-gold style matching the Workshop.
- Top: title, PoE1/PoE2 toggle, settings button.
- Readiness checklist (from C): PoE window found → stash open & grid locked → inventory has room. Start stays locked until all ticked, and says which failed.
- Planned layout (from B): after a scan, a mini grid colour-coded by type, with a count per type.
- Buttons: **Scan** (preview only) and **Sort**.
- During a sort: checklist ticks Scan → Sort with a live "12 / 47 moved" count; the kill key is always shown.
- One-time **Calibrate**: user opens the stash, presses Calibrate, app locks onto the grid and saves cell size.

## Icon
- Chosen design: **D1** — `assets/icon_draft_D1.svg`. Dark bronze frame; gold "Stash" plaque on top styled like the in-game stash header; PoE-style stash grid with real item footprints (sword, body armour on a red unusable cell, helmet, rings, amulet, flask, belt, jewel, currency); gold "Sort" plate at the bottom. Small-caps serif font (Cinzel 700 / Fontin look).
- Redraw it at full resolution (256px+, plus .ico sizes) keeping that layout.

## Testing
- Real-move tests are approved on the user's **PoE2 D1 tab** (their main dump tab, mostly multi-cell gear).
- Spare1 + Spare2 (the tab-set sort Dan asked for): Dan starts it himself from the plan screen.
- Start with Calibrate → Scan/preview and show the user the result before the first real sort. Tune move timing with the user watching the first real runs.

## Releasing
Bump `__version__` in `sorter.py`, push to main. `.github/workflows/build.yml` runs the checks, builds,
runs `--selftest`, and publishes `PoEStashSorter.exe` as release `v<version>` (commit message = release notes,
written for Dan in plain English).

## User preferences
- Show the user 2–4 options (mockups) before each new feature or step; they like distinct, personal-looking styles.
- Keep the app lightweight.

## History
- 0.5.0 - Tab sets: sort several tabs as one big tab. Fix: the picture kept after a stop was never saved.
- 0.4.1 - Fix: stopped with "the spot it was going to isn't empty" although it was (popup in a reused picture).
- 0.4.0 - Straight lanes: every type is one solid block, no rings or belts filling gaps between other types.
- 0.3.1 - Fix: Rescan on the plan screen froze the app (everything greyed out). The UI message loop now survives any error, and a busy state with no worker clears itself.
- 0.3.0 - No more stray items inside another type's band; item level order; faster moves.
- 0.2.0 - Sort: plan screen, slim bar, verified moves, Columns/Rows fill.
- 0.1.0 - Calibrate, search-based Scan and the planned-layout preview (no moves yet).

# PoE Stash Sorter — project brief

A Windows app for **Dan's Workshop** that auto-sorts a Path of Exile stash tab **by item type, in place**.
This file records every decision made with the user while designing it. Follow it; ask the user before changing any decision.

## Status
- Repo created and empty apart from this file and `assets/icon_draft_D1.svg`. Nothing is built yet.
- You (Claude Code on the user's PC) build, test and tune it here.

## Where things live
- Workshop root: `C:\Users\Dan\Dan's Workshop` (portable — never hard-code AppData paths).
- Install the built app at `apps\PoE Stash Sorter\PoEStashSorter.exe` with its settings in `apps\PoE Stash Sorter\poe_stash_sorter_data\`, matching the other apps (e.g. `apps\PoE Logout\PoELogout.exe` + `poe_logout_data\settings.json`).
- Look at how **PoE Logout** and **PoE Flip** are built and registered in the hub (repo `Danielb1606/DansWorkshop`, `workshop_data\`) and copy that pattern for: the hub tile, card art (screenshot of the app's main window), update checks, and running as administrator without a UAC prompt.
- Workshop rule: the app's taskbar icon must match its tile picture.

## Game order
- **PoE2 first.** PoE1 support much later, behind a PoE1/PoE2 toggle in the app (PoE Logout has the same kind of toggle).
- The user plays at **2560×1440**. Use Windowed Fullscreen.

## What "sort" means
- **Tidy one tab in place, grouped by item type.** Not routing to other tabs.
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
- Start with Calibrate → Scan/preview and show the user the result before the first real sort. Tune move timing with the user watching the first real runs.

## User preferences
- Show the user 2–4 options (mockups) before each new feature or step; they like distinct, personal-looking styles.
- Keep the app lightweight.

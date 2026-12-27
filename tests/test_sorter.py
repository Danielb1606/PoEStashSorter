"""Checks for PoE Stash Sorter's logic. Run from the repo root: python tests/test_sorter.py
The fixtures are crops of Dan's real PoE2 client (2560x1440) on his D1 quad tab:
d1_empty_search (no search), d1_ring (searched "ring"), d1_a (searched "a"), inventory."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import stashcore as sc  # noqa: E402
import stashtabs as st  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
passed = 0


def check(cond, what):
    global passed
    if not cond:
        raise AssertionError(what)
    passed += 1


def shot(name, ox, oy):
    from PIL import Image
    im = Image.open(FIX / f"{name}.png").convert("RGB")
    return sc.Shot.from_rgb(im.width, im.height, im.tobytes(), ox, oy)


def test_shot_basics():
    s = sc.Shot.from_rgb(2, 1, bytes([10, 20, 30, 40, 50, 60]), 100, 200)
    check(s.px(100, 200) == (10, 20, 30) and s.px(101, 200) == (40, 50, 60), "px reads RGB at screen coords")
    check(s.px(0, 0) == (0, 0, 0), "outside is black")
    c = s.crop(101, 200, 5, 5)
    check((c.w, c.h, c.ox) == (1, 1, 101) and c.px(101, 200) == (40, 50, 60), "crop")


def test_grid_maths():
    g = sc.Grid(23, 169, 35, 24, 24)
    check(g.span_x(0) == (23, 57) and g.span_x(1) == (58, 92) and g.span_x(23) == (828, 862), "quad columns")
    check(g.span_y(0) == (169, 203) and g.span_y(23) == (974, 1008), "quad rows")
    check(g.centre(0, 0) == (40, 186), "cell centre")
    check(g.rect_centre(0, 0, 2, 3) == (58, 222), "footprint centre")
    lay = sc.default_layout(2560, 1440)
    check(lay["inv"] == {"x0": 1696.0, "y0": 788.0, "cell": 70.0, "cols": 12, "rows": 5}, "inventory at 1440p")
    lay2 = sc.default_layout(1920, 1080)
    check(abs(lay2["inv"]["cell"] - 52.5) < 1e-9 and abs(lay2["inv"]["x0"] - (1920 - 864 * 0.75)) < 1e-9,
          "1080p scales from the right edge")


def test_frame_and_quad():
    base = shot("d1_empty_search", 0, 150)
    fr = sc.find_stash_frame(base, 1.0)
    check(fr == (20.0, 166.0, 866.0, 1012.0), f"stash frame found: {fr}")
    check(sc.looks_quad(base, fr), "D1 is a quad tab")
    g = sc.stash_grid(fr, True)
    check((g.x0, g.y0, g.cell, g.cols) == (23.0, 169.0, 35.0, 24), f"quad grid: {g}")
    g12 = sc.stash_grid(fr, False)
    check(g12.cell == 70.0 and g12.cols == 12, "normal grid")


def test_occupancy():
    base = shot("d1_empty_search", 0, 150)
    g = sc.Grid(23, 169, 35, 24, 24)
    occ = sc.occupancy(base, g)
    full = sum(1 for row in occ for v in row if v != "empty")
    check(530 <= full <= 545, f"D1 has ~538 occupied cells: {full}")
    check(occ[0][0] == "navy" and occ[1][0] == "red", "ring cell is navy, unusable helmet is red")
    check(occ[2][21] == "empty" and occ[7][22] == "empty" and full == 538, "known empty cells")
    inv = sc.Grid.from_dict(sc.default_layout(2560, 1440)["inv"])
    io = sc.occupancy(shot("inventory", 1680, 770), inv)
    rows = ["".join({"empty": ".", "navy": "#", "red": "R", "other": "?"}[v] for v in r) for r in io]
    check(rows == ["#........RR#", "#........RR#", "#.....#..###", "#........###", "#........###"],
          f"inventory read: {rows}")
    check(sc.cell_state(base, g, 0, 0) == "navy", "cell_state")


def test_outlines():
    g = sc.Grid(23, 169, 35, 24, 24)
    check(sc.outlined_rects(shot("d1_empty_search", 0, 150), g) == [], "no outlines without a search")
    ring = sc.outlined_rects(shot("d1_ring", 0, 150), g)
    check(len(ring) == 39, f"39 items match 'ring': {len(ring)}")
    for r in [(0, 0, 1, 1), (1, 0, 1, 1), (4, 0, 2, 2), (22, 11, 2, 3)]:
        check(r in ring, f"ring match {r}")
    a = sc.outlined_rects(shot("d1_a", 0, 150), g)
    check(len(a) == 220, f"220 items match 'a': {len(a)}")
    check((2, 0, 2, 4) in a and (13, 0, 2, 3) in a, "big items keep their exact footprint")
    cells = [(cc, rr) for (c, r, w, h) in a for rr in range(r, r + h) for cc in range(c, c + w)]
    check(len(cells) == len(set(cells)), "outlined items never overlap")


def test_assemble_and_plan():
    g = sc.Grid(23, 169, 35, 24, 24)
    occ = sc.occupancy(shot("d1_empty_search", 0, 150), g)
    ring = sc.outlined_rects(shot("d1_ring", 0, 150), g)
    a = sc.outlined_rects(shot("d1_a", 0, 150), g)
    items = sc.assemble(occ, [("ring", ring), ("", a)])
    check(sum(1 for i in items if i.type == "ring") == 39, "39 rings")
    check(all(not i.also for i in items if i.type == "ring"), "catch-all doesn't flag")
    occupied = {(c, r) for r in range(24) for c in range(24) if occ[r][c] != "empty"}
    covered = {x for i in items for x in i.cells}
    check(occupied <= covered, "every occupied cell belongs to an item")
    types = sc.types_from(sc.default_types())
    plan, left = sc.plan_layout(items, types, 24, 24)
    check(not left and len(plan) == len(items), "everything fits after sorting")
    grid = {}
    for it in items:
        c, r = plan[id(it)]
        for rr in range(r, r + it.h):
            for cc in range(c, c + it.w):
                check((cc, rr) not in grid, "no overlaps in the plan")
                grid[(cc, rr)] = it
    # big gear first: body armour placed before rings in column-major order
    body = sc.Item(0, 0, 2, 3, "body")
    ringi = sc.Item(5, 5, 1, 1, "ring")
    p, _ = sc.plan_layout([ringi, body], types, 12, 12)
    check(p[id(body)] == (0, 0) and p[id(ringi)] == (0, 3), "biggest first, column by column")


def test_assemble_flags_and_leftovers():
    occ = [["navy", "navy", "empty"], ["navy", "navy", "navy"], ["empty", "empty", "navy"]]
    items = sc.assemble(occ, [("helmet", [(0, 0, 2, 2)]), ("ring", [(0, 0, 2, 2)])])
    h = [i for i in items if i.type == "helmet"][0]
    check(h.also == ["ring"], "second match is flagged, first wins")
    left = [i for i in items if not i.type]
    check(len(left) == 1 and (left[0].c, left[0].r, left[0].w, left[0].h) == (2, 1, 1, 2) and not left[0].exact,
          "un-outlined blob becomes a guessed item")


def replay(items, targets, inv_busy, moves, cols=24, rows=24):
    """Play the moves on a fresh board with the game's rules; returns the final positions."""
    stash = sc.Board(cols, rows)
    inv = sc.Board(12, 5)
    for r in range(5):
        for c in range(12):
            if inv_busy[r][c]:
                inv.g[r][c] = -1
    where = {}
    for i, it in enumerate(items):
        stash.put(i, it.c, it.r, it.w, it.h)
        where[i] = ("stash", (it.c, it.r))
    for m in moves:
        it = items[m.iid]
        check(where[m.iid] == ("stash" if m.kind != "from_inv" else "inv", m.src), "move starts where the item is")
        (stash if where[m.iid][0] == "stash" else inv).take(m.iid, *m.src, it.w, it.h)
        board = inv if m.kind == "to_inv" else stash
        check(board.free(*m.dst, it.w, it.h), f"drop only into empty cells: {m}")
        board.put(m.iid, *m.dst, it.w, it.h)
        where[m.iid] = ("inv" if m.kind == "to_inv" else "stash", m.dst)
    return where


def test_move_planner_on_d1():
    g = sc.Grid(23, 169, 35, 24, 24)
    occ = sc.occupancy(shot("d1_empty_search", 0, 150), g)
    a = sc.outlined_rects(shot("d1_a", 0, 150), g)
    ring = sc.outlined_rects(shot("d1_ring", 0, 150), g)
    items = sc.assemble(occ, [("ring", ring), ("helmet", [x for x in a if x[2:] == (2, 2)][:20]), ("", a)])
    types = sc.types_from(sc.default_types())
    busy = [[ch != "." for ch in row] for row in ["#........RR#", "#........RR#", "#.....#..###", "#........###",
                                                   "#........###"]]
    for fill in sc.FILLS:
        place, left = sc.plan_layout(items, types, 24, 24, fill)
        check(not left, f"{fill}: all fit")
        targets = {i: place[id(it)] for i, it in enumerate(items)}
        moves = sc.Planner(items, targets, 24, 24, busy).simulate()
        end = replay(items, targets, busy, moves)
        check(all(end[i] == ("stash", targets[i]) for i in targets), f"{fill}: ends exactly at the plan")
        st = sc.plan_stats(moves, len(items))
        check(st["moves"] >= 100 and st["trips"] >= 1, f"{fill}: stats {st}")
        # sorting the sorted tab again: nothing to do
        after = [sc.Item(*targets[i], it.w, it.h, it.type) for i, it in enumerate(items)]
        p2, _ = sc.plan_layout(after, types, 24, 24, fill)
        t2 = {i: p2[id(x)] for i, x in enumerate(after)}
        check(sc.Planner(after, t2, 24, 24, busy).simulate() == [], f"{fill}: a sorted tab needs no moves")
    full = [[True] * 12 for _ in range(5)]
    place, _ = sc.plan_layout(items, types, 24, 24, "columns")
    try:
        sc.Planner(items, {i: place[id(it)] for i, it in enumerate(items)}, 24, 24, full).simulate()
        check(False, "a full inventory must be refused")
    except sc.Stuck:
        check(True, "full inventory refused")


def test_fill_directions():
    types = sc.types_from(sc.default_types())
    a, b = sc.Item(5, 5, 1, 1, "ring"), sc.Item(6, 6, 1, 1, "ring")
    p, _ = sc.plan_layout([a, b], types, 4, 4, "columns")
    check(sorted(p.values()) == [(0, 0), (1, 0)], "a lane holds 1-wide items two across")
    p, _ = sc.plan_layout([a, b], types, 4, 4, "rows")
    check(sorted(p.values()) == [(0, 0), (1, 0)], "rows fill across")
    x = sc.Item(1, 0, 1, 1, "ring")
    y = sc.Item(3, 3, 1, 1, "ring")
    p, _ = sc.plan_layout([y, x], types, 4, 4, "columns")
    check(p[id(x)] == (1, 0), "an identical item already on a slot keeps it")
    mv = sc.Move("stash", 0, 2, 2, (5, 5), (8, 3))
    check(sc.describe_move(mv, "Helmet") == "Helmet \u2192 column 9, row 4", "move text is 1-based")


def test_levels_and_bands():
    a, b, c = sc.Item(0, 0, 1, 1, "ring"), sc.Item(1, 0, 1, 1, "ring"), sc.Item(2, 0, 1, 1, "ring")
    res = [("tens", v, [(x.c, x.r, 1, 1) for x, lv in ((a, 82), (b, 7), (c, 45)) if (lv // 10) & v])
           for v in (1, 2, 4, 8)]
    res += [("units", v, [(x.c, x.r, 1, 1) for x, lv in ((a, 82), (b, 7), (c, 45)) if (lv % 10) & v])
            for v in (1, 2, 4, 8)]
    check(sc.apply_levels([a, b, c], res) == 3, "levels read for all three")
    check((a.ilvl, b.ilvl, c.ilvl) == (82, 7, 45), f"exact levels {a.ilvl, b.ilvl, c.ilvl}")
    check(len(sc.ILVL_TERMS) == 8 and all(t.startswith('"item level: ') for _, _, t in sc.ILVL_TERMS), "8 level terms")
    types = sc.types_from(sc.default_types())
    for fill in sc.FILLS:
        p, _ = sc.plan_layout([b, a, c], types, 4, 4, fill)
        idx = (lambda q: q[1] * 4 + q[0]) if fill == "rows" else (lambda q: q[0] * 4 + q[1])
        got = [x.ilvl for x in sorted((a, b, c), key=lambda x: idx(p[id(x)]))]
        check(got == [82, 45, 7], f"{fill}: highest level first {got}")
    # a lone ring in the one-hand band is an intruder; a band wrapping to the next column is not
    slots = [(sc.Item(0, 0, 1, 3, "onehand"), (0, 0)), (sc.Item(0, 0, 1, 1, "ring"), (0, 3)),
             (sc.Item(0, 0, 1, 4, "onehand"), (1, 0)), (sc.Item(0, 0, 1, 1, "ring"), (2, 0)),
             (sc.Item(0, 0, 1, 1, "ring"), (2, 1))]
    bad = sc.intruders(slots, 4, 4, "columns")
    check([sp for _, sp in bad] == [(0, 3)], f"ring in the weapon band found {bad}")
    wrap = [(sc.Item(0, 0, 1, 1, "ring"), (0, 3)), (sc.Item(0, 0, 1, 1, "ring"), (1, 0))]
    check(sc.intruders(wrap, 4, 4, "columns") == [], "a band wrapping to the next column is one band")


def test_straight_lanes():
    """Dan's D1 on 2026-12-23: rings and belts were filling gaps in other types' columns (v0.3.1)."""
    d1 = [("amulet", 1, 1, 32), ("ring", 1, 1, 26), ("helmet", 2, 2, 16), ("gloves", 2, 2, 12), ("boots", 2, 2, 12),
          ("currency", 1, 1, 9), ("twohand", 2, 4, 8), ("shield", 2, 3, 7), ("trap", 2, 2, 7), ("belt", 2, 1, 7),
          ("talisman", 2, 2, 7), ("body", 2, 3, 6), ("onehand", 1, 3, 5), ("onehand", 2, 3, 4), ("twohand", 1, 4, 3),
          ("jewel", 1, 1, 3), ("quiver", 2, 3, 3), ("onehand", 1, 4, 1), ("shield", 2, 2, 1)]
    types = sc.types_from(sc.default_types())
    items = [sc.Item(0, 0, w, h, t, ilvl=60 + k % 20) for t, w, h, n in d1 for k in range(n)]
    for fill in sc.FILLS:
        place, left = sc.plan_layout(items, types, 24, 24, fill)
        check(not left and len(place) == len(items), f"{fill}: all of D1 fits")
        cells = {}
        for it in items:
            c, r = place[id(it)]
            for x in sc.Item(c, r, it.w, it.h).cells:
                check(x not in cells and max(x) < 24, "no overlaps, inside the tab")
                cells[x] = it.type
        slots = [(it, place[id(it)]) for it in items]
        if fill == "columns":
            check(sc.intruders(slots, 24, 24, fill) == [], "no item cut off from its type")
        else:       # a shelf holds one item height, and each type is one unbroken run along it
            run = [(it.h, it.type) for it, _ in sorted(slots, key=lambda s: (s[1][1], s[1][0]))]
            check(sum(x != y for x, y in zip(run, run[1:])) + 1 == len(set(run)), "one run per type and height")
        after = [sc.Item(*place[id(it)], it.w, it.h, it.type, ilvl=it.ilvl) for it in items]
        again, _ = sc.plan_layout(after, types, 24, 24, fill)
        check(all(again[id(x)] == (x.c, x.r) for x in after), f"{fill}: a sorted tab stays put")
    place, _ = sc.plan_layout(items, types, 24, 24, "columns")
    for t in ("helmet", "gloves", "boots", "belt", "trap", "talisman", "body"):
        got = [place[id(it)] for it in items if it.type == t]
        check(all(c % 2 == 0 for c, _ in got), f"{t}: whole lanes only")
    check(len({place[id(it)][0] for it in items if it.type == "belt"}) == 1, "belts in one straight column")


def test_popup_after_a_drop():
    """Dan's stop on 2026-12-23: the picture taken as an item landed was reused for the next move, while the
    item's info popup still covered the next spot, so an empty spot looked full (v0.4.0)."""
    board = sc.Board(4, 4)
    board.put(0, 0, 2, 2, 2)                             # expected after the move (0,0) -> (0,2)
    good = [["navy" if board.g[r][c] is not None else "empty" for c in range(4)] for r in range(4)]
    popup = [row[:] for row in good]
    popup[1][2] = popup[1][3] = "other"                  # the popup over two empty cells
    early = [["navy" if r < 2 and c < 2 else "empty" for c in range(4)] for r in range(4)]
    check(sc.reads_like(good, board) and not sc.reads_like(popup, board), "a covered cell is noticed")
    src, dst = {(0, 0), (1, 0), (0, 1), (1, 1)}, {(0, 2), (1, 2), (0, 3), (1, 3)}

    def play(frames, timeout=0.9):
        clock = [0.0]

        def read():
            f = next(fr for until, fr in frames if clock[0] < until)
            return f, f, sc.reads_like(f, board)

        def sleep(s):
            clock[0] += s
        return sc.watch_landed(read, src, dst, timeout, lambda: clock[0], sleep) + (clock[0],)
    ok, _, seen, t = play([(0.1, popup), (99, good)])
    check(ok and seen == good and t >= 0.1, "waits for the popup to go before keeping the picture")
    ok, _, seen, t = play([(99, popup)])
    check(ok and seen is None and 0.3 < t < 0.5, "a cell that never reads right: move accepted, picture not kept")
    ok, _, seen, t = play([(99, early)])
    check(not ok and seen is None and t >= 0.9, "an item that never lands is a failed move")
    ok, _, seen, t = play([(0.5, early), (99, good)])
    check(ok and seen == good, "a slow game is waited for")


def test_tab_list():
    """Dan's tab list on 2026-12-28, D1 open: rows, arrow, and telling Spare1 (row 12) from Spare2 (row 13)."""
    p = shot("tab_list", 888, 119)
    tops = st.row_tops(p, 1.0)
    check(len(tops) == 30 and abs(tops[0] - 123.3) < 1, f"30 rows {len(tops), tops[0]}")
    check(abs(st.arrow_y(p, 1.0) - (tops[0] + 15.7)) < 6, "the arrow is at D1")
    tabs = [st.remember_tab(p, tops, k, 1.0) for k in range(30)]
    check(len(tabs[12]["not"]) == 1 and len(tabs[13]["not"]) == 1, "Spare1 and Spare2 remember each other")
    for k in range(30):
        check(abs(st.find_tab(p, tabs[k], 1.0) - tops[k]) < 2, f"row {k} found where it is")
    # the list scrolled so far that Spare1 is gone: Spare2 must not pass for it
    row = int(round(tops[13])) - p.oy
    up = sc.Shot(p.w, p.h, p.buf[row * p.w * 4:] + bytes(row * p.w * 4), p.ox, p.oy)
    check(st.find_tab(up, tabs[12], 1.0) is None, "Spare2 never passes for Spare1")
    check(abs(st.find_tab(up, tabs[13], 1.0) - p.oy) < 3, "Spare2 is found where it moved to")
    x, y = st.row_centre(tops[12], 1.0)
    check(st.in_rows(x, y, 1.0) and not st.in_rows(1080, y, 1.0) and not st.in_rows(x, 1100, 1.0), "clicks stay on the rows")
    sets = st.clean_sets([{"id": 1, "name": "Spares", "game": "poe2", "tabs": tabs[12:14]}, {"id": 2}, "junk"])
    check(len(sets) == 1 and sets[0]["tabs"] == tabs[12:14], "sets are saved whole, junk is dropped")


def test_tabs_as_one():
    """Several tabs sorted as one: every type whole in one tab, only drops into empty cells, sorted stays sorted."""
    import random
    types = sc.types_from(sc.default_types())
    shapes = [("body", 2, 3), ("shield", 2, 4), ("twohand", 2, 4), ("onehand", 1, 3), ("helmet", 2, 2), ("gloves", 2, 2),
              ("boots", 2, 2), ("belt", 2, 1), ("flask", 1, 2), ("ring", 1, 1), ("amulet", 1, 1), ("jewel", 1, 1), ("", 1, 1)]
    busy = [[c < 2 for c in range(12)] for _ in range(5)]
    for seed in range(24):
        rnd = random.Random(seed)
        sizes = ([24, 24], [12, 12], [24, 12], [12, 12, 12])[seed % 4]
        fill = sc.FILLS[seed // 4 % 2]
        items = []
        for t, n in enumerate(sizes):
            b = sc.Board(n, n)
            for _ in range(n * n // 3):
                ty, w, h = rnd.choice(shapes)
                c, r = rnd.randrange(n), rnd.randrange(n)
                if b.free(c, r, w, h):
                    b.put(1, c, r, w, h)
                    items.append(sc.Item(c, r, w, h, ty, ilvl=rnd.randint(1, 86), tab=t))
        place, split = st.plan_tabs(items, types, sizes, fill)
        for ty in {i.type for i in items} - set(split):
            check(len({place[id(i)][0] for i in items if i.type == ty}) == 1, f"{ty} whole in one tab")
        moves = st.TabPlanner(items, {i: place[id(x)] for i, x in enumerate(items)}, sizes, busy).simulate()
        boards, inv, cur, at = [sc.Board(n, n) for n in sizes], sc.Board(12, 5), 0, {}
        for r in range(5):
            inv.g[r][0] = inv.g[r][1] = -1
        for i, it in enumerate(items):
            boards[it.tab].put(i, it.c, it.r, it.w, it.h)
            at[i] = (it.tab, (it.c, it.r))
        for m in moves:
            if m.kind == "tab":
                cur = m.dst[0]
                continue
            it, a, b = items[m.iid], inv if m.kind == "from_inv" else boards[cur], inv if m.kind == "to_inv" else boards[cur]
            check(at[m.iid] == (None if a is inv else cur, m.src), "picked up from the open tab or the inventory")
            a.take(m.iid, *m.src, it.w, it.h)
            check(b.free(*m.dst, it.w, it.h), "only into empty cells")
            b.put(m.iid, *m.dst, it.w, it.h)
            at[m.iid] = (None if b is inv else cur, m.dst)
        check(all(at[i] == place[id(x)] for i, x in enumerate(items)), "ends exactly at the plan")
        check(sum(m.kind == "tab" for m in moves) < 60, "doesn't keep flipping between tabs")
        for x in items:
            x.tab, (x.c, x.r) = place[id(x)]
        again, _ = st.plan_tabs(items, types, sizes, fill)
        check(all(again[id(x)] == (x.tab, (x.c, x.r)) for x in items), "sorted tabs stay put")


def test_terms_and_settings():
    s = sc.merge_settings({"game": "poe9", "sort_keys": [{"dev": "key", "vk": 0x75, "mods": []}, "junk"],
                           "settle_ms": 5})
    check(s["game"] == "poe2" and len(s["sort_keys"]) == 1 and s["settle_ms"] == 80, "settings cleaned")
    check(sc.merge_settings({})["kill_keys"] == [] and sc.merge_settings({})["sort_keys"] == [], "hotkeys ship unbound")
    t = sc.term_list(s)
    check(t[0].key == "body" and all(x.term.startswith('"item class: ') for x in t)
          and not any("^" in x.term or "$" in x.term for x in t), "item-class starter terms, no anchors")
    s["types"]["poe2"] = [dict(t[0].__dict__, term='"^x$"')]
    check([x.term for x in sc.term_list(s)] == ['"^x$"'], "custom list wins")
    b = sc.make_binding("key", 0x75, ["ctrl"])
    check(sc.binding_label(b) == "Ctrl+F6", "label")
    lst, why = sc.add_binding([], b, [b], "kill")
    check(why and not lst, "same key can't be on both actions")
    lst, why = sc.add_binding([], sc.make_binding("mouse", "left", []), [], "kill")
    check(why, "left click refused")
    check(sc.matches(sc.make_binding("key", 0x75, []), "key", 0x75, {"shift"}), "bare key fires with Shift held")
    check(sc.game_of(r"C:\Steam\steamapps\common\Path of Exile 2\PathOfExileSteam.exe") == "poe2", "PoE 2 path")
    check(sc.is_poe_process("PathOfExileSteam.exe") and not sc.is_poe_process("notepad.exe"), "process names")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok ", name)
    print(f"all {passed} checks passed")

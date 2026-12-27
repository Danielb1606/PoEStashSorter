"""PoE Stash Sorter - sorting several stash tabs as if they were one (no Windows needed, fully tested).

A "tab set" is a few tabs the user picked from the tab list to the right of the stash. Each tab is remembered
by a small picture of its row (icon + name + colour), never by position, so tabs can be moved around, and a new
league only needs the tabs picked again.

Measured on Dan's PoE2 client (2560x1440): rows are 31.44 px apart from y=123.3; the coloured row spans
x 917..1061; the open tab has a small reddish arrow left of its row (x 890..915) and a lighter row colour.
"""
from __future__ import annotations

import base64
import heapq
from typing import Dict, List, Optional, Sequence, Tuple

import stashcore as sc

ROW_H = 31.44
ROW_TOP = 123.3
PANEL = (888, 119, 174, 949)                # x, y, w, h: arrow margin + rows (without the scroll bar)
ROW_X = (917, 1062)                         # the coloured part of a row
PIC_X = (921, 1057)                         # what we remember of a row
PIC_DY = 3                                  # row top -> picture top
PIC_H = 25
ARROW_X = (891, 916)
MATCH_MIN, MATCH_GAP = 0.80, 0.04        # the right row scores 0.82-1.0 even with a busy scene behind the list
ALIKE, MAX_RIVALS = 0.75, 3                  # rows this similar are remembered as "not this one"
MAX_TABS, MAX_SETS = 6, 4


class TabError(Exception):
    pass


# ----------------------------------------------------------------------------- the tab list on screen

def panel_box(s: float) -> Tuple[int, int, int, int]:
    return tuple(int(round(v * s)) for v in PANEL)


def row_tops(shot: sc.Shot, s: float) -> List[float]:
    """Top y of every row in the list. The list can be scrolled, so the offset comes from where colours change."""
    xs = [int(x * s) for x in (1046, 1050, 1054, 1058)]
    y0, y1 = int((PANEL[1] + 6) * s), int((PANEL[1] + PANEL[3] - 6) * s)
    jump = {}
    for y in range(y0 + 1, y1):
        d = 0
        for x in xs:
            a, b = shot.px(x, y - 1), shot.px(x, y)
            d += abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])
        jump[y] = min(d / len(xs), 90)
    pitch = ROW_H * s
    best, off = -1.0, ROW_TOP * s % pitch
    for k in range(int(pitch * 2)):
        p, tot, y = k / 2, 0.0, k / 2
        while y < y1:
            if y > y0:
                tot += max(jump.get(int(round(y)), 0), jump.get(int(round(y)) + 1, 0))
            y += pitch
        if tot > best:
            best, off = tot, p
    out, y = [], off
    while y < (PANEL[1] + PANEL[3]) * s:
        if y >= (PANEL[1] - 2) * s and y + pitch <= (PANEL[1] + PANEL[3] + 2) * s:
            out.append(y)
        y += pitch
    return out


def arrow_y(shot: sc.Shot, s: float) -> Optional[float]:
    """Middle y of the little arrow that marks the open tab, or None."""
    x0, x1 = int(ARROW_X[0] * s), int(ARROW_X[1] * s)
    y0, y1 = int(PANEL[1] * s), int((PANEL[1] + PANEL[3]) * s)
    n = []
    for y in range(y0, y1):
        c = 0
        for x in range(x0, x1):
            r, g, b = shot.px(x, y)
            if r >= 75 and r - b >= 25 and r - g >= 20:
                c += 1
        n.append(c)
    win = max(4, int(18 * s))
    sums = [sum(n[i:i + win]) for i in range(len(n) - win)]
    if not sums:
        return None
    top = max(sums)
    i = sums.index(top)
    if top < 45 * s * s:
        return None
    if any(v > top * 0.5 for j, v in enumerate(sums) if abs(j - i) > ROW_H * s):
        return None                                      # two arrows? don't guess
    return y0 + sum((i + k) * n[i + k] for k in range(win)) / top


def _block(shot, x, y, w, h):
    c = shot.crop(x, y, w, h)
    return c if (c.w, c.h) == (w, h) else None


def tab_pic(shot: sc.Shot, top: float, s: float) -> dict:
    """What we remember of the row starting at `top`: {"w", "h", "rgb" (base64)}."""
    x, w = int(PIC_X[0] * s), int((PIC_X[1] - PIC_X[0]) * s)
    y, h = int(round(top + PIC_DY * s)), int(PIC_H * s)
    c = _block(shot, x, y, w, h)
    if c is None:
        raise TabError("that row is only partly visible")
    rgb = bytearray(w * h * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = c.buf[2::4], c.buf[1::4], c.buf[0::4]
    return {"w": w, "h": h, "rgb": base64.b64encode(bytes(rgb)).decode()}


def pic_shot(pic: dict) -> sc.Shot:
    return sc.Shot.from_rgb(pic["w"], pic["h"], base64.b64decode(pic["rgb"]))


def with_rows_from(shot: sc.Shot, other: sc.Shot, top: float, s: float) -> sc.Shot:
    """`shot` with the row at `top` taken from `other` (same box on screen)."""
    a, b = (int(round(v)) - shot.oy for v in (top, top + ROW_H * s))
    a, b, w = max(a, 0), min(b, shot.h), shot.w * 4
    return sc.Shot(shot.w, shot.h, shot.buf[:a * w] + other.buf[a * w:b * w] + shot.buf[b * w:], shot.ox, shot.oy)


def _norm(vals):
    m = sum(vals) / len(vals)
    v = [a - m for a in vals]
    return v, sum(a * a for a in v), m


def _ncc(a, sa, b, sb):
    d = (sa * sb) ** 0.5
    return sum(map(lambda p, q: p * q, a, b)) / d if d > 0 else 0.0


def match_scores(shot: sc.Shot, pic: dict, s: float) -> List[Tuple[float, float]]:
    """[(score, row top y)] of the places in the tab list that look most like `pic`, best first (one per row)."""
    w, h, x = pic["w"], pic["h"], int(PIC_X[0] * s)
    if w != int((PIC_X[1] - PIC_X[0]) * s) or h != int(PIC_H * s):
        raise TabError("these tabs were picked at another game resolution - pick them again")
    ref = pic_shot(pic)
    y0 = max(int(PANEL[1] * s), shot.oy)
    y1 = min(int((PANEL[1] + PANEL[3]) * s), shot.oy + shot.h) - h
    strip = _block(shot, x, y0, w, y1 - y0 + h)
    if strip is None:
        return []

    def rows_of(im):                                     # quick look: green channel, every 3rd pixel
        return [list(im.buf[r * w * 4 + 1:(r + 1) * w * 4:12]) for r in range(im.h)]
    a_rows, b_rows = rows_of(ref), rows_of(strip)
    a, sa, _ = _norm([v for r in range(0, h, 2) for v in a_rows[r]])
    quick = []
    for y in range(len(b_rows) - h + 1):
        b, sb, _ = _norm([v for r in range(y, y + h, 2) for v in b_rows[r]])
        quick.append((_ncc(a, sa, b, sb), y))
    picked: List[int] = []
    for _, y in sorted(quick, reverse=True):
        if all(abs(y - p) > ROW_H * s * 0.5 for p in picked):
            picked.append(y)
            if len(picked) == 6:
                break
    full = []
    for ch in (0, 1, 2):
        full.append(_norm(ref.buf[ch::4]))

    def exact(y):
        num = da = db = off = 0.0
        for ch in (0, 1, 2):
            b, sb, mb = _norm(strip.buf[y * w * 4 + ch:(y + h) * w * 4:4])
            va, sva, ma = full[ch]
            num += sum(map(lambda p, q: p * q, va, b))
            da, db = da + sva, db + sb
            off = max(off, abs(ma - mb))
        sc_ = num / (da * db) ** 0.5 if da * db > 0 else 0.0
        return sc_ if off <= 45 else min(sc_, 0.5)       # same name on another colour isn't it
    out = []
    for p in picked:
        v, y = max((exact(y), y) for y in range(max(p - 1, 0), min(p + 2, strip.h - h + 1)))
        out.append((v, y0 + y - PIC_DY * s))
    return sorted(out, reverse=True)


def remember_tab(shot: sc.Shot, tops: Sequence[float], k: int, s: float) -> dict:
    """Picture of row k, plus the rows that look a lot like it (Spare1 / Spare2), so those never pass for it."""
    pic = tab_pic(shot, tops[k], s)
    rivals = [y for v, y in match_scores(shot, pic, s) if v >= ALIKE and abs(y - tops[k]) > ROW_H * s / 2]
    pic["not"] = []
    for y in rivals[:MAX_RIVALS]:
        try:
            pic["not"].append(tab_pic(shot, y, s))
        except TabError:
            continue
    return pic


def find_tab(shot: sc.Shot, pic: dict, s: float) -> Optional[float]:
    """Row top y of the tab, None if it isn't on show. Two look-alikes: TabError."""
    m = match_scores(shot, pic, s)
    if not m or m[0][0] < MATCH_MIN:
        return None
    for other in pic.get("not", []):
        o = [v for v, y in match_scores(shot, other, s) if abs(y - m[0][1]) < 4 * s]
        if o and o[0] > m[0][0] - MATCH_GAP / 2:
            return None                                  # that row is its look-alike
    if len(m) > 1 and m[1][0] > m[0][0] - MATCH_GAP:
        raise TabError("two tabs in the list look the same - rename or recolour one, then pick the tabs again")
    return m[0][1]


def row_centre(top: float, s: float) -> Tuple[int, int]:
    return int(round((ROW_X[0] + ROW_X[1]) / 2 * s)), int(round(top + ROW_H * s / 2))


def in_rows(x: float, y: float, s: float) -> bool:
    """Is this point on the tab list's rows? (the only place a tab click may go)"""
    return (ROW_X[0] + 4) * s <= x <= (ROW_X[1] - 4) * s and (PANEL[1] + 6) * s <= y <= (PANEL[1] + PANEL[3] - 6) * s


# ----------------------------------------------------------------------------- which type goes in which tab

def plan_tabs(items: Sequence[sc.Item], types, sizes: Sequence[int], fill: str = "columns"):
    """Lay out several tabs as one space. Every type stays whole in one tab; among the ways that fit, the one
    that carries the fewest items to another tab. Items whose outline was never seen stay in their own tab.
    Only if no way fits are types split (as few as possible).
    Returns ({id(item): (tab, (c, r))}, [keys of split types]). Raises sc.Stuck if it can't be packed at all."""
    n = len(sizes)
    by: Dict[object, list] = {}
    pinned: List[list] = [[] for _ in sizes]
    for it in items:
        if it.exact:
            by.setdefault(it.type, []).append(it)
        else:
            pinned[it.tab].append(it)
    keys = sorted(by, key=lambda k: (-sum(i.area for i in by[k]), k))
    area = {k: sum(i.area for i in by[k]) for k in keys}
    away = {k: [sum(i.tab != t for i in by[k]) for t in range(n)] for k in keys}
    room = [sizes[t] ** 2 - sum(i.area for i in pinned[t]) for t in range(n)]
    layout = sc.shelf_layout if fill == "rows" else sc.lane_layout
    memo: Dict[tuple, bool] = {}

    def fits(t, its, sig, strict):
        if sum(i.area for i in its) > sizes[t] ** 2:
            return False
        m = (sizes[t], tuple(sorted(sig)), strict, t if pinned[t] else -1)
        if m not in memo:
            if strict:
                memo[m] = layout(its, types, sizes[t], sizes[t]) is not None
            else:
                memo[m] = not sc.plan_layout(its, types, sizes[t], sizes[t], fill)[1]
        return memo[m]

    def whole(assign, strict):
        for t in range(n):
            mine = [k for k, a in zip(keys, assign) if a == t]
            if not fits(t, pinned[t] + [i for k in mine for i in by[k]], mine, strict):
                return False
        return True

    # cheapest first: states ordered by how many items change tab
    low = [min(away[k]) for k in keys]
    tried: List[tuple] = []
    found = None
    now = tuple(min(range(n), key=lambda t: away[k][t]) for k in keys)
    if not any(low) and whole(now, False):
        found = now                                      # every type is already whole: leave them where they are
    heap = [(0, 0, 0, (), tuple(room))] if found is None else []
    count = pops = 0
    while heap and pops < 60000 and len(tried) < 400:
        cost, depth, _, assign, left = heapq.heappop(heap)
        pops += 1
        if -depth == len(keys):
            if whole(assign, True):
                found = assign
                break
            tried.append(assign)
            continue
        k = keys[-depth]
        for t in range(n):
            if left[t] >= area[k]:
                count += 1
                nl = left[:t] + (left[t] - area[k],) + left[t + 1:]
                heapq.heappush(heap, (cost + away[k][t] - low[-depth], depth - 1, count, assign + (t,), nl))
    if found is None:                                    # whole types, but not in straight blocks
        found = next((a for a in tried[:60] if whole(a, False)), None)
    split: List[str] = []
    if found is not None:
        groups = [pinned[t] + [i for k, a in zip(keys, found) if a == t for i in by[k]] for t in range(n)]
    else:
        groups, split = _split(keys, by, pinned, away, types, sizes, fill)
    place = {}
    for t, its in enumerate(groups):
        # an item from another tab must not count as "already on that spot"
        cp = [i if i.tab == t else sc.Item(-9, -9, i.w, i.h, i.type, i.also, i.exact, i.ilvl) for i in its]
        spots, left = sc.plan_layout(cp, types, sizes[t], sizes[t], fill)
        if left:
            raise sc.Stuck("the tabs are too full to lay out - add another tab to the set or clear some space")
        for i, c in zip(its, cp):
            place[id(i)] = (t, spots[id(c)])
    return place, split


def _split(keys, by, pinned, away, types, sizes, fill):
    n = len(sizes)
    groups = [list(p) for p in pinned]
    split = []

    def ok(t, extra):
        its = groups[t] + extra
        return sum(i.area for i in its) <= sizes[t] ** 2 and not sc.plan_layout(its, types, sizes[t], sizes[t], fill)[1]
    for k in keys:
        its = by[k]
        t = next((t for t in sorted(range(n), key=lambda t: away[k][t]) if ok(t, its)), None)
        if t is not None:
            groups[t] += its
            continue
        split.append(k)
        rest = sorted(its, key=lambda i: (-i.h, -i.area, -i.ilvl))
        for t in sorted(range(n), key=lambda t: sum(i.area for i in groups[t]) - sizes[t] ** 2):
            lo, hi = 0, len(rest)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if ok(t, rest[:mid]):
                    lo = mid
                else:
                    hi = mid - 1
            groups[t] += rest[:lo]
            rest = rest[lo:]
        if rest:
            raise sc.Stuck("the tabs are too full to lay out - add another tab to the set or clear some space")
    return groups, split


# ----------------------------------------------------------------------------- the moves

class TabPlanner(sc.Planner):
    """Planner for several tabs. Only one is open at a time (`cur`); items change tabs through the inventory, in
    batches, and a Move of kind "tab" opens another one. Same rules: only ever drop into empty cells.
    where[i] is ("stash", spot) or ("inv", spot); at[i] = which tab it's in (None = inventory)."""

    def __init__(self, items, targets: Dict[int, tuple], sizes: Sequence[int], inv_busy, cur: int = 0):
        super().__init__([], {}, 1, 1, inv_busy)
        self.items = list(items)
        self.home = {i: t for i, (t, _) in targets.items()}
        self.target = {i: sp for i, (_, sp) in targets.items()}
        self.boards = [sc.Board(n, n) for n in sizes]
        self.at, self.where = {}, {}
        for i, it in enumerate(self.items):
            self.at[i] = it.tab
            self.where[i] = ("stash", (it.c, it.r))
            self.boards[it.tab].put(i, it.c, it.r, it.w, it.h)
        self.order = sorted(self.target, key=lambda i: (self.home[i], self.target[i]))
        self.cur, self.stash, self.idle = cur, self.boards[cur], 0

    def copy(self) -> "TabPlanner":
        p = TabPlanner.__new__(TabPlanner)
        p.items, p.target, p.order, p.home = self.items, self.target, self.order, self.home
        p.boards = [b.copy() for b in self.boards]
        p.inv, p.where, p.at = self.inv.copy(), dict(self.where), dict(self.at)
        p.cur, p.idle = self.cur, self.idle
        p.stash = p.boards[p.cur]
        return p

    def pending(self) -> List[int]:
        return [i for i in self.order if self.at[i] != self.home[i] or self.where[i][1] != self.target[i]]

    def _to_inv(self, i, reserve=None) -> Optional[sc.Move]:
        it = self.items[i]
        spot = self.inv.fit(it.w, it.h)
        if not spot:
            return None
        if reserve:                                      # keep room to move the biggest thing aside
            b = self.inv.copy()
            b.put(i, *spot, it.w, it.h)
            if not b.fit(*reserve):
                return None
        return sc.Move("to_inv", i, it.w, it.h, self.where[i][1], spot)

    def _from_inv(self, i, spot) -> sc.Move:
        it = self.items[i]
        return sc.Move("from_inv", i, it.w, it.h, self.where[i][1], spot)

    def next_move(self) -> Optional[sc.Move]:
        pend, it, k = self.pending(), self.items, self.cur
        if not pend:
            return None
        here = [i for i in pend if self.home[i] == k]
        for i in here:                                   # carried items whose spot is free
            if self.at[i] is None and self.stash.free(*self.target[i], it[i].w, it[i].h):
                return self._from_inv(i, self.target[i])
        for i in here:                                   # items of this tab whose spot is free
            if self.at[i] == k and self.stash.free(*self.target[i], it[i].w, it[i].h, ignore=i):
                return sc.Move("stash", i, it[i].w, it[i].h, self.where[i][1], self.target[i])
        # carried items whose spot is still taken: put them down in any free space here, so the inventory is
        # empty for the next batch (tidied into place later) - far fewer tab changes than carrying them around
        carried = [i for i in here if self.at[i] is None]
        if carried and len(self.boards) > 1 and any(self.at[i] is not None and self.at[i] != self.home[i] for i in pend):
            need = self._needed(here)
            for i in sorted(carried, key=lambda i: -it[i].w * it[i].h):
                sp = self._loose_spot(i, need)
                if sp:
                    return self._from_inv(i, sp)
        big = max(((it[i].w, it[i].h) for i in pend), key=lambda x: (x[0] * x[1], x[1]))
        out = [i for i in pend if self.at[i] == k and self.home[i] != k]
        for i in sorted(out, key=lambda i: (self.home[i], -it[i].w * it[i].h)):     # load up for the other tabs
            mv = self._to_inv(i, big)
            if mv:
                return mv
        n = len(self.boards)
        others = [t for t in range(n) if t != k and any(self.home[i] == t or self.at[i] == t for i in pend)]
        if others and self.idle < n and (not here or any(self.at[i] is None and self.home[i] != k for i in pend)):
            return self._open(others, pend)
        mv = self._make_room(here) or next((m for m in map(self._to_inv, out) if m), None)
        if mv:
            return mv
        if others and self.idle < 3 * n:
            return self._open(others, pend)
        raise sc.Stuck("there's no room to move things aside - free some inventory space")

    def _open(self, others, pend) -> sc.Move:
        k, it, n = self.cur, self.items, len(self.boards)
        if self.idle:                                    # going round without progress: take the next one
            t = min(others, key=lambda t: (t - k) % n)
        else:                                            # the tab most of the carried items belong to
            t = max(others, key=lambda t: (sum(it[i].w * it[i].h for i in pend if self.at[i] is None
                                               and self.home[i] == t), -((t - k) % n)))
        return sc.Move("tab", -1, 0, 0, (k, 0), (t, 0))

    def _needed(self, here) -> dict:
        need = {}
        for n, i in enumerate(here):
            c0, r0 = self.target[i]
            for r in range(r0, r0 + self.items[i].h):
                for c in range(c0, c0 + self.items[i].w):
                    need[(c, r)] = n
        return need

    def _loose_spot(self, i, need):
        """A free spot for a carried item: one nothing is waiting for, else the one needed latest."""
        w, h, b = self.items[i].w, self.items[i].h, self.stash
        best = None
        for r in range(b.rows - h + 1):
            for c in range(b.cols - w + 1):
                if b.g[r][c] is None and b.free(c, r, w, h):
                    v = min(need.get((x, y), 10 ** 6) for y in range(r, r + h) for x in range(c, c + w))
                    if best is None or v > best[0]:
                        best = (v, (c, r))
                        if v == 10 ** 6:
                            return best[1]
        return best[1] if best else None

    def _make_room(self, here) -> Optional[sc.Move]:
        it = self.items
        need = self._needed(here)
        for p in here[:40]:
            mv = self._clear_one(p, need)
            if mv:
                return mv
        for i in here:                                   # last resort: put a carried item down somewhere unneeded
            if self.at[i] is None:
                sp = sc.fit_spot(lambda c, r: self.stash.g[r][c] is None and (c, r) not in need,
                                 self.stash.cols, self.stash.rows, it[i].w, it[i].h)
                if sp:
                    return self._from_inv(i, sp)
        return None

    def _clear_one(self, p, need):
        for b in self.stash.blockers(*self.target[p], self.items[p].w, self.items[p].h) - {p}:
            if b in self.home and self.home[b] != self.cur:
                mv = self._to_inv(b)
                if mv:
                    return mv
        return super()._clear_one(p, need)

    def simulate(self, limit: int = 4000) -> List[sc.Move]:
        try:
            return super().simulate(limit)
        except sc.Stuck:
            raise sc.Stuck("the tabs and inventory are too full to shuffle things around - free some space")

    def apply(self, mv: sc.Move, actual_dst=None) -> None:
        if mv.kind == "tab":
            self.cur, self.stash = mv.dst[0], self.boards[mv.dst[0]]
            self.idle += 1
            return
        super().apply(mv, actual_dst)
        self.at[mv.iid] = None if mv.kind == "to_inv" else self.cur
        self.idle = 0


# ----------------------------------------------------------------------------- saved sets

def clean_sets(lst) -> List[dict]:
    """Saved tab sets, dropping anything damaged."""
    out = []
    for d in lst if isinstance(lst, list) else []:
        try:
            pic = lambda t: {"w": int(t["w"]), "h": int(t["h"]), "rgb": str(t["rgb"])}
            tabs = [dict(pic(t), **{"not": [pic(o) for o in t.get("not", [])][:MAX_RIVALS]}) for t in d["tabs"]][:MAX_TABS]
            if tabs and all(len(base64.b64decode(p["rgb"])) == p["w"] * p["h"] * 3 for t in tabs for p in [t] + t["not"]):
                out.append({"id": str(d["id"]), "name": str(d["name"])[:16] or "Tabs", "game": str(d["game"]),
                            "tabs": tabs})
        except (KeyError, TypeError, ValueError):
            continue
    return out


def pic_likeness(a: dict, b: dict) -> float:
    """How alike two saved row pictures are (0..1)."""
    if (a["w"], a["h"]) != (b["w"], b["h"]):
        return 0.0
    x, sx, _ = _norm(base64.b64decode(a["rgb"]))
    y, sy, _ = _norm(base64.b64decode(b["rgb"]))
    return _ncc(x, sx, y, sy)

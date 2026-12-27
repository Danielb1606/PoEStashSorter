"""PoE Stash Sorter - the logic that doesn't need Windows (fully tested).

Pictures are `Shot`s: raw 32-bit BGRA bytes, top-down (what GetDIBits gives us), so the app needs no
numpy/OpenCV and stays small. Everything here works on a Shot plus a `Grid` (where the cells are).

What we learned from Dan's PoE2 client (2560x1440, Windowed Fullscreen):
- Stash grid: bright grey frame lines at x=20/866, y=166/1012; the cells start 3 px inside and cover
  840 px = 12 x 70 (normal tab) or 24 x 35 (quad tab): x 23..862, y 169..1008 (measured from the search
  outlines). Inventory 12 x 5 at (1696, 788), 70 px cells.
  The game UI scales with the window height, so other sizes use h/1440.
- Cell background: empty = near black, occupied = navy (~3,3,30), unusable item = dark red (~44,2,2).
  Grid lines run through item backgrounds, so neighbouring items can't be told apart by background.
- Stash search ("Highlight Items" box at the bottom): non-matching items turn grey and every matching
  item gets a 1-px outline of exactly (235,184,121) just inside its footprint. So one search gives
  both the type AND each matched item's exact rectangle.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

# ----------------------------------------------------------------------------- pictures

OUTLINE = (235, 184, 121)       # search-match outline
OUTLINE_TOL = 34


class Shot:
    """A screenshot (or part of one): BGRA bytes, top-down. ox/oy = where its top-left is on screen."""
    __slots__ = ("w", "h", "buf", "ox", "oy")

    def __init__(self, w: int, h: int, buf: bytes, ox: int = 0, oy: int = 0):
        assert len(buf) >= w * h * 4, "picture data too short"
        self.w, self.h, self.buf, self.ox, self.oy = w, h, buf, ox, oy

    @classmethod
    def from_rgb(cls, w: int, h: int, rgb: bytes, ox: int = 0, oy: int = 0) -> "Shot":
        out = bytearray(w * h * 4)
        out[0::4], out[1::4], out[2::4] = rgb[2::3], rgb[1::3], rgb[0::3]
        return cls(w, h, bytes(out), ox, oy)

    def px(self, x: int, y: int) -> Tuple[int, int, int]:
        """(r, g, b) at SCREEN coordinates x, y."""
        x -= self.ox
        y -= self.oy
        if not (0 <= x < self.w and 0 <= y < self.h):
            return (0, 0, 0)
        i = (y * self.w + x) * 4
        b = self.buf
        return (b[i + 2], b[i + 1], b[i])

    def crop(self, x: int, y: int, w: int, h: int) -> "Shot":
        """Part of the shot (screen coordinates)."""
        x0, y0 = max(x - self.ox, 0), max(y - self.oy, 0)
        x1, y1 = min(x - self.ox + w, self.w), min(y - self.oy + h, self.h)
        rows = [self.buf[(r * self.w + x0) * 4:(r * self.w + x1) * 4] for r in range(y0, y1)]
        return Shot(x1 - x0, y1 - y0, b"".join(rows), x0 + self.ox, y0 + self.oy)


def is_outline(p) -> bool:
    return abs(p[0] - OUTLINE[0]) + abs(p[1] - OUTLINE[1]) + abs(p[2] - OUTLINE[2]) <= OUTLINE_TOL


def bg_kind(p) -> str:
    """What a background pixel is: 'navy' (item), 'red' (unusable item), 'empty' or 'other' (item art)."""
    r, g, b = p
    if b >= 16 and b - r >= 12 and b - g >= 12 and r < 40 and g < 40:
        return "navy"
    if r >= 26 and r - g >= 18 and r - b >= 18 and g < 30 and b < 30:
        return "red"
    if max(p) <= 26:
        return "empty"
    return "other"


# ----------------------------------------------------------------------------- grids

@dataclass
class Grid:
    """cols x rows cells, top-left (x0, y0) on screen, cell size `cell` (float, px)."""
    x0: float
    y0: float
    cell: float
    cols: int
    rows: int

    def span_x(self, c: int) -> Tuple[int, int]:
        """First and last screen pixel column that belongs to cell column c (by pixel centre)."""
        a = self.x0 + c * self.cell
        b = a + self.cell
        return int(-(-(a - 0.5) // 1)), int(-(-(b - 0.5) // 1)) - 1

    def span_y(self, r: int) -> Tuple[int, int]:
        a = self.y0 + r * self.cell
        b = a + self.cell
        return int(-(-(a - 0.5) // 1)), int(-(-(b - 0.5) // 1)) - 1

    def centre(self, c: float, r: float) -> Tuple[int, int]:
        """Screen point at the middle of cell (c, r); fractional c/r allowed (centre of a footprint)."""
        return int(round(self.x0 + (c + 0.5) * self.cell)), int(round(self.y0 + (r + 0.5) * self.cell))

    def rect_centre(self, c: int, r: int, w: int, h: int) -> Tuple[int, int]:
        return int(round(self.x0 + (c + w / 2) * self.cell)), int(round(self.y0 + (r + h / 2) * self.cell))

    def bbox(self) -> Tuple[int, int, int, int]:
        """x, y, w, h on screen covering the whole grid (+2 px)."""
        x, y = int(self.x0) - 2, int(self.y0) - 2
        return x, y, int(self.cols * self.cell) + 5, int(self.rows * self.cell) + 5

    def cell_bbox(self, c: int, r: int, w: int = 1, h: int = 1) -> Tuple[int, int, int, int]:
        x0, _ = self.span_x(c)
        _, x1 = self.span_x(c + w - 1)
        y0, _ = self.span_y(r)
        _, y1 = self.span_y(r + h - 1)
        return x0 - 1, y0 - 1, x1 - x0 + 3, y1 - y0 + 3

    def to_dict(self) -> dict:
        return {"x0": self.x0, "y0": self.y0, "cell": self.cell, "cols": self.cols, "rows": self.rows}

    @classmethod
    def from_dict(cls, d) -> "Grid":
        return cls(float(d["x0"]), float(d["y0"]), float(d["cell"]), int(d["cols"]), int(d["rows"]))


# Measured on Dan's 2560x1440 client (see module notes). Scaled by height for other sizes.
REF_H = 1440
REF_STASH_FRAME = (20, 166, 866, 1012)      # centres of the bright frame lines: left, top, right, bottom
REF_FRAME_INSET = 3.0                       # frame-line centre -> first cell edge
REF_GRID = 840.0                            # cells cover 840 px (frame lines are 846 apart)
REF_INV = (1696.0, 788.0, 70.0)             # inventory x0, y0 (x measured from the RIGHT edge: 2560-x0), cell
REF_SEARCH_BOX = (560, 1191)                # middle of the "Highlight Items" box
REF_PARK = (443, 52)                        # the "Stash" title plaque: a safe place to rest the mouse


def default_layout(w: int, h: int) -> dict:
    """Where things should be for a client of w x h (UI scales with height, inventory sits on the right)."""
    s = h / REF_H
    l, t, r, b = REF_STASH_FRAME
    inner = REF_GRID * s
    ix, iy, ic = REF_INV
    return {
        "stash": {"x0": (l + REF_FRAME_INSET) * s, "y0": (t + REF_FRAME_INSET) * s, "size": inner},
        "inv": Grid(w - (2560 - ix) * s, iy * s, ic * s, 12, 5).to_dict(),
        "search": [round(REF_SEARCH_BOX[0] * s), round(REF_SEARCH_BOX[1] * s)],
        "park": [round(REF_PARK[0] * s), round(REF_PARK[1] * s)],
    }


def find_stash_frame(shot: Shot, s: float) -> Optional[Tuple[float, float, float, float]]:
    """Find the stash grid's bright grey frame in the left part of the client.
    Returns (left, top, right, bottom) line centres, or None."""
    exp = [v * s for v in REF_STASH_FRAME]
    size = exp[2] - exp[0]

    def grey(p):
        return p[0] > 175 and abs(p[0] - p[1]) < 10 and abs(p[1] - p[2]) < 10

    def best(axis_is_x: bool, guess: float):
        lo, hi = int(guess - 60 * s), int(guess + 60 * s)
        span0, span1 = (exp[1], exp[3]) if axis_is_x else (exp[0], exp[2])
        samples = [int(span0 + (span1 - span0) * k / 64) for k in range(4, 61)]
        scores = []
        for v in range(max(lo, 0), hi):
            n = sum(grey(shot.px(v, u) if axis_is_x else shot.px(u, v)) for u in samples)
            scores.append((n, v))
        top = max(scores) if scores else (0, 0)
        if top[0] < len(samples) * 0.7:
            return None
        return float(top[1])                 # the strongest line (the frame is 1-2 px thick)

    l, r = best(True, exp[0]), best(True, exp[2])
    t, b = best(False, exp[1]), best(False, exp[3])
    if None in (l, r, t, b):
        return None
    if abs((r - l) - size) > 25 * s or abs((b - t) - size) > 25 * s:
        return None
    return l, t, r, b


def stash_grid(frame, quad: bool) -> Grid:
    l, t, r, b = frame
    k = ((r - l) + (b - t)) / 2 / (REF_STASH_FRAME[2] - REF_STASH_FRAME[0])     # scale vs the reference
    n = 24 if quad else 12
    return Grid(l + REF_FRAME_INSET * k, t + REF_FRAME_INSET * k, REF_GRID * k / n, n, n)


def looks_quad(shot: Shot, frame) -> bool:
    """Quad tab (24 x 24) or normal (12 x 12)? A quad tab has grid lines halfway across each normal cell.
    Compares how strongly lines show at odd 1/24 boundaries vs at the 1/12 boundaries."""
    g = stash_grid(frame, quad=True)

    def line_strength(k: int) -> float:
        x = g.x0 + k * g.cell
        tot, n = 0.0, 0
        for r in range(g.rows):
            y0, y1 = g.span_y(r)
            for y in range(y0 + 3, y1 - 2, 2):
                on = shot.px(int(round(x)), y)
                on2 = shot.px(int(round(x)) - 1, y)
                off = shot.px(int(round(x)) + 4, y)
                off2 = shot.px(int(round(x)) - 5, y)
                d = max(abs(sum(on) - sum(off)), abs(sum(on2) - sum(off2)))
                tot += min(d, 120)
                n += 1
        return tot / max(n, 1)

    odd = sum(line_strength(k) for k in range(1, 24, 2)) / 12
    even = sum(line_strength(k) for k in range(2, 24, 2)) / 11
    return odd > even * 0.6


# ----------------------------------------------------------------------------- reading cells

def cell_state(shot: Shot, g: Grid, c: int, r: int) -> str:
    """'empty', 'navy', 'red' or 'other' for one cell, from small patches just inside its corners."""
    x0, x1 = g.span_x(c)
    y0, y1 = g.span_y(r)
    m = max(2, int(g.cell * 0.08))
    k = max(2, int(g.cell * 0.12))
    votes: Dict[str, int] = {}
    for xs in (range(x0 + m, x0 + m + k), range(x1 - m - k + 1, x1 - m + 1)):
        for ys in (range(y0 + m, y0 + m + k), range(y1 - m - k + 1, y1 - m + 1)):
            for x in xs:
                for y in ys:
                    kind = bg_kind(shot.px(x, y))
                    votes[kind] = votes.get(kind, 0) + 1
    tot = sum(votes.values())
    bgs = votes.get("navy", 0) + votes.get("red", 0)
    if votes.get("empty", 0) >= tot * 0.75:
        return "empty"
    if bgs >= tot * 0.2:
        return "red" if votes.get("red", 0) > votes.get("navy", 0) else "navy"
    if votes.get("empty", 0) >= tot * 0.5:
        return "empty"
    return "other"


def patch_sample(shot: Shot, step: int = 3) -> List[int]:
    """A small picture as a flat list of grey levels (every `step` pixels), for 'does it look the same?'."""
    out = []
    for y in range(0, shot.h, step):
        for x in range(0, shot.w, step):
            b, g_, r = shot.px(shot.ox + x, shot.oy + y)
            out.append((r + g_ + b) // 3)
    return out


def patch_diff(shot: Shot, ref: Sequence[int], step: int = 3) -> float:
    """Mean difference (0-255) between a picture and a patch_sample of the same box."""
    now = patch_sample(shot, step)
    if len(now) != len(ref) or not ref:
        return 255.0
    return sum(abs(a - b) for a, b in zip(now, ref)) / len(ref)


def occupancy(shot: Shot, g: Grid) -> List[List[str]]:
    """rows x cols of cell states."""
    return [[cell_state(shot, g, c, r) for c in range(g.cols)] for r in range(g.rows)]


def edge_scores(shot: Shot, g: Grid, c: int, r: int) -> Tuple[float, float, float, float]:
    """How much of each edge (top, right, bottom, left) of a cell carries the search outline (0..1)."""
    x0, x1 = g.span_x(c)
    y0, y1 = g.span_y(r)
    d = 3
    pad = max(2, int(g.cell * 0.12))
    xs = range(x0 + pad, x1 - pad + 1)
    ys = range(y0 + pad, y1 - pad + 1)

    def frac(points):
        pts = list(points)
        return sum(1 for line in pts if any(is_outline(shot.px(x, y)) for x, y in line)) / max(len(pts), 1)

    top = frac([[(x, y0 + i) for i in range(d)] for x in xs])
    bot = frac([[(x, y1 - i) for i in range(d)] for x in xs])
    left = frac([[(x0 + i, y) for i in range(d)] for y in ys])
    right = frac([[(x1 - i, y) for i in range(d)] for y in ys])
    return top, right, bot, left


EDGE_ON = 0.5


def outlined_rects(shot: Shot, g: Grid) -> List[Tuple[int, int, int, int]]:
    """Every item the current search outlines, as (col, row, w, h)."""
    E = [[edge_scores(shot, g, c, r) for c in range(g.cols)] for r in range(g.rows)]
    on = lambda c, r, i: E[r][c][i] >= EDGE_ON
    used = [[False] * g.cols for _ in range(g.rows)]
    rects = []
    for r in range(g.rows):
        for c in range(g.cols):
            if used[r][c] or not (on(c, r, 0) and on(c, r, 3)):
                continue
            # width: walk right along the top edge until a right edge
            w = 0
            for cc in range(c, g.cols):
                if not on(cc, r, 0) or used[r][cc]:
                    break
                if on(cc, r, 1):
                    w = cc - c + 1
                    break
            if not w:
                continue
            h = 0
            for rr in range(r, g.rows):
                if not on(c, rr, 3) or used[rr][c]:
                    break
                if on(c, rr, 2):
                    h = rr - r + 1
                    break
            if not h:
                continue
            # check the whole border; allow one weak cell edge for art drawn over the line
            border = ([on(cc, r, 0) for cc in range(c, c + w)] + [on(cc, r + h - 1, 2) for cc in range(c, c + w)]
                      + [on(c, rr, 3) for rr in range(r, r + h)] + [on(c + w - 1, rr, 1) for rr in range(r, r + h)])
            if border.count(False) > (1 if len(border) > 8 else 0):
                continue
            for rr in range(r, r + h):
                for cc in range(c, c + w):
                    used[rr][cc] = True
            rects.append((c, r, w, h))
    return rects


# ----------------------------------------------------------------------------- item types

@dataclass
class TypeDef:
    key: str            # short id
    name: str           # shown in the app
    term: str           # what goes in the stash search box
    group: int          # packing group: 0 = big gear, 1 = 2x2 armour, 2 = the rest
    colour: str         # preview colour


# Each term searches PoE2's hidden "Item Class" property, e.g. "item class: helmets": exact, so "ring" can't
# hit "Searing" or a mod. Tested on Dan's D1 tab (Dec 2026): the search takes quoted regex (alternation, ?,
# "." matches everything) but NOT ^ / $ anchors - those match nothing. First match wins, in this order.
POE2_TYPES = [
    TypeDef("body", "Body armour", '"item class: body armours"', 0, "#b0503c"),
    TypeDef("shield", "Shields & foci",
            '"item class: (crest shields?|shields|bucklers|foci)|crest shield"', 0, "#8a6a3a"),   # Crest Shields show as their own class
    TypeDef("twohand", "Two-hand weapons", '"item class: (two hand|quarterstaves|bows|crossbows|staves)"', 0, "#c0703a"),
    TypeDef("quiver", "Quivers", '"item class: quivers"', 0, "#9a7a4a"),
    TypeDef("onehand", "One-hand weapons",
            '"item class: (one hand|wands|sceptres|spears|flails|claws|daggers)"', 0, "#d09040"),
    TypeDef("talisman", "Talismans", '"item class: talismans"', 0, "#b08a5a"),
    TypeDef("trap", "Traps", '"item class: traps"', 0, "#7a8a6a"),
    TypeDef("helmet", "Helmets", '"item class: helmets"', 1, "#5a7ab0"),
    TypeDef("gloves", "Gloves", '"item class: gloves"', 1, "#4a9a9a"),
    TypeDef("boots", "Boots", '"item class: boots"', 1, "#6a5ab0"),
    TypeDef("belt", "Belts", '"item class: belts"', 2, "#8a7a5a"),
    TypeDef("flask", "Flasks", '"item class: (life|mana) flasks"', 2, "#c04040"),
    TypeDef("charm", "Charms", '"item class: charms"', 2, "#a0a040"),
    TypeDef("ring", "Rings", '"item class: rings"', 2, "#e0c040"),
    TypeDef("amulet", "Amulets", '"item class: amulets"', 2, "#e09040"),
    TypeDef("jewel", "Jewels", '"item class: jewels"', 2, "#40c070"),
    TypeDef("currency", "Currency", '"item class: stackable currency"', 2, "#c0b090"),
]
UNKNOWN_COLOUR = "#555a62"

PACK_GROUPS = {0: "big gear", 1: "2x2 armour", 2: "the rest"}


def default_types(game: str = "poe2") -> List[dict]:
    return [t.__dict__.copy() for t in POE2_TYPES] if game == "poe2" else []


def types_from(lst) -> List[TypeDef]:
    out = []
    for d in lst or []:
        try:
            out.append(TypeDef(str(d["key"]), str(d["name"]), str(d["term"]), int(d["group"]), str(d["colour"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out


@dataclass
class Item:
    c: int
    r: int
    w: int
    h: int
    type: str = ""                  # TypeDef.key, "" = unknown
    also: List[str] = field(default_factory=list)   # other types that matched too (flag)
    exact: bool = True              # footprint seen as an outline (False = guessed from the background)
    ilvl: int = 0                   # item level read with the level searches (0 = none / unknown)
    tab: int = 0                    # which tab of a tab set it's in (always 0 when sorting the open tab)

    @property
    def cells(self) -> List[Tuple[int, int]]:
        return [(cc, rr) for rr in range(self.r, self.r + self.h) for cc in range(self.c, self.c + self.w)]

    @property
    def area(self) -> int:
        return self.w * self.h

    def to_dict(self) -> dict:
        return {"c": self.c, "r": self.r, "w": self.w, "h": self.h, "type": self.type, "also": self.also,
                "exact": self.exact, "ilvl": self.ilvl, "tab": self.tab}


def assemble(occ: List[List[str]], matches: Sequence[Tuple[str, List[Tuple[int, int, int, int]]]]) -> List[Item]:
    """Build the item list from the background read (occ) and each search's outlined rectangles,
    in term order (first match wins; later matches go in `also`). Key "" = a catch-all search that
    only measures footprints (never flags). Occupied cells no search outlined
    become 1x1 'guessed' blobs grouped by flood fill (marked exact=False)."""
    rows, cols = len(occ), len(occ[0]) if occ else 0
    owner: Dict[Tuple[int, int], Item] = {}
    items: List[Item] = []
    for key, rects in matches:
        for (c, r, w, h) in rects:
            cells = [(cc, rr) for rr in range(r, r + h) for cc in range(c, c + w)]
            hit = {id(owner[x]): owner[x] for x in cells if x in owner}
            same = [it for it in hit.values() if (it.c, it.r, it.w, it.h) == (c, r, w, h)]
            if same:
                if key and key != same[0].type and key not in same[0].also:
                    same[0].also.append(key)
                continue
            if hit:                      # overlaps a different rectangle: trust the first, flag it
                for it in hit.values():
                    if key and key not in it.also and key != it.type:
                        it.also.append(key)
                continue
            it = Item(c, r, w, h, key)
            items.append(it)
            for x in cells:
                owner[x] = it
    # leftovers: occupied but never outlined -> flood-fill blobs (footprint unknown)
    seen = set()
    for r in range(rows):
        for c in range(cols):
            if occ[r][c] == "empty" or (c, r) in owner or (c, r) in seen:
                continue
            stack, blob = [(c, r)], []
            seen.add((c, r))
            while stack:
                x, y = stack.pop()
                blob.append((x, y))
                for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                    if 0 <= nx < cols and 0 <= ny < rows and (nx, ny) not in seen and (nx, ny) not in owner \
                            and occ[ny][nx] != "empty":
                        seen.add((nx, ny))
                        stack.append((nx, ny))
            xs, ys = [p[0] for p in blob], [p[1] for p in blob]
            bw, bh = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
            if bw * bh == len(blob):
                items.append(Item(min(xs), min(ys), bw, bh, "", exact=False))
            else:
                for (x, y) in blob:
                    items.append(Item(x, y, 1, 1, "", exact=False))
    items.sort(key=lambda it: (it.r, it.c))
    return items


def type_counts(items: Iterable[Item]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for it in items:
        out[it.type] = out.get(it.type, 0) + 1
    return out


# ----------------------------------------------------------------------------- planning the layout

def pack_order(items: Sequence[Item], types: Sequence[TypeDef]) -> List[Item]:
    """Packing groups in order (big gear, 2x2 armour, the rest), then by type, biggest items first."""
    order = {t.key: i for i, t in enumerate(types)}
    group = {t.key: t.group for t in types}

    def key(it: Item):
        # grouped by type (Dan: "grouped by item type"); tallest/biggest first inside each type
        # biggest first (tight packing), then item level high to low (Dan)
        return (group.get(it.type, 3), order.get(it.type, 99), -it.h, -it.area, -it.ilvl, it.r, it.c)
    return sorted(items, key=key)


FILLS = ("columns", "rows")

# Item level, read with 8 searches instead of 100: each one asks "is this bit of the tens (or units) digit
# set?" e.g. tens bit 1 = tens digit in 2,3,6,7 -> '"item level: [2367][0-9]"'. One-digit levels match none
# (they count as 0, i.e. lowest) - fine for sorting high to low.
_BITS = [(1, "13579"), (2, "2367"), (4, "4567"), (8, "89")]
ILVL_TERMS = ([("tens", v, f'"item level: [{d}][0-9]"') for v, d in _BITS]
              + [("units", v, f'"item level: [0-9][{d}]"') for v, d in _BITS])


def apply_levels(items: Sequence[Item], results: Sequence[Tuple[str, int, List[Tuple[int, int, int, int]]]]) -> int:
    """Set item.ilvl from the level searches' outlined rects. Returns how many items got a level."""
    owner = {}
    for it in items:
        it.ilvl = 0
        for x in it.cells:
            owner[x] = it
    tens: Dict[int, int] = {}
    units: Dict[int, int] = {}
    for place, bit, rects in results:
        for (c, r, w, h) in rects:
            it = owner.get((c, r))
            if it is None:
                continue
            d = tens if place == "tens" else units
            d[id(it)] = d.get(id(it), 0) | bit
    n = 0
    for it in items:
        t, u = tens.get(id(it), 0), units.get(id(it), 0)
        if t or u:
            it.ilvl = min(t, 9) * 10 + min(u, 9)
            n += 1
    return n


def fit_spot(free, cols, rows, w, h, fill="columns"):
    """First spot where a w x h item fits. fill="columns": top to bottom, then left to right (types form
    vertical bands); "rows": left to right, then top to bottom (horizontal bands). `free(c, r)` -> bool."""
    if fill == "rows":
        order = ((c, r) for r in range(rows - h + 1) for c in range(cols - w + 1))
    else:
        order = ((c, r) for c in range(cols - w + 1) for r in range(rows - h + 1))
    for c, r in order:
        if all(free(cc, rr) for rr in range(r, r + h) for cc in range(c, c + w)):
            return c, r
    return None


def _first_fit(order, cols, rows, fill, blocked=frozenset()):
    grid = [[(c, r) in blocked for c in range(cols)] for r in range(rows)]
    slots, left = [], []
    for it in order:
        spot = fit_spot(lambda c, r: not grid[r][c], cols, rows, it.w, it.h, fill)
        if spot is None:
            left.append(it)
            continue
        for rr in range(spot[1], spot[1] + it.h):
            for cc in range(spot[0], spot[0] + it.w):
                grid[rr][cc] = True
        slots.append((it, spot))
    return slots, left


def intruders(slots, cols, rows, fill="columns") -> List[Tuple[Item, Tuple[int, int]]]:
    """Items cut off from the main block of their own type (Dan saw a ring land in a gap among the one-hand
    weapons). Items touch when they share an edge, or when one cell follows the other in fill order
    (a band wrapping to the next column/row is still one band)."""
    owner = {}
    for k, (it, (c, r)) in enumerate(slots):
        for rr in range(r, r + it.h):
            for cc in range(c, c + it.w):
                owner[(cc, rr)] = k

    def follow(c, r):
        if fill == "rows":
            return (c + 1, r) if c + 1 < cols else (0, r + 1)
        return (c, r + 1) if r + 1 < rows else (c + 1, 0)
    link: Dict[int, set] = {k: set() for k in range(len(slots))}
    for (c, r), k in owner.items():
        for n in ((c + 1, r), (c, r + 1), follow(c, r)):
            o = owner.get(n)
            if o is not None and o != k and slots[o][0].type == slots[k][0].type:
                link[k].add(o)
                link[o].add(k)
    comps: Dict[str, List[List[int]]] = {}
    seen = set()
    for k in range(len(slots)):
        if k in seen:
            continue
        stack, comp = [k], []
        seen.add(k)
        while stack:
            x = stack.pop()
            comp.append(x)
            for y in link[x] - seen:
                seen.add(y)
                stack.append(y)
        comps.setdefault(slots[k][0].type, []).append(comp)
    out = []
    for lst in comps.values():
        if len(lst) < 2:
            continue
        big = max(lst, key=lambda cp: sum(slots[x][0].area for x in cp))
        for cp in lst:
            if cp is not big:
                out.extend(slots[x] for x in cp)
    return out


LANE = 2                        # lanes are 2 cells wide: every PoE item is 1 or 2 wide


def _fill_lane(items, cap):
    """Stack one type's items in a lane `cap` cells tall: 2-wide items first, 1-wide ones below them in two
    side-by-side columns. Returns ([(item, dc, dr)], height used, items that didn't fit)."""
    put, rest, y = [], [], 0
    for it in items:
        if it.w == 2:
            if y + it.h <= cap:
                put.append((it, 0, y))
                y += it.h
            else:
                rest.append(it)
    ends = [y, y]
    for it in items:
        if it.w == 1:
            k = 0 if ends[0] + it.h <= cap else 1
            if ends[k] + it.h <= cap:
                put.append((it, k, ends[k]))
                ends[k] += it.h
            else:
                rest.append(it)
    return put, max(ends), rest


def _pack_bins(sizes, big, bins, cap):
    """Put blocks (key -> height) into at most `bins` lanes, at most two `big` ones (types that also fill
    whole lanes of their own, next door) per lane. Returns lists of keys, or None."""
    keys = sorted(sizes, key=lambda k: (-sizes[k], k))
    lanes, budget = [], [20000]

    def go(i):
        if i == len(keys):
            return True
        budget[0] -= 1
        if budget[0] < 0:
            return False
        k = keys[i]
        used = [sum(sizes[x] for x in ln) for ln in lanes]
        tried = set()
        for j in sorted(range(len(lanes)), key=lambda j: (-used[j], j)):    # tightest lane first
            if used[j] + sizes[k] > cap or (k in big and sum(x in big for x in lanes[j]) >= 2):
                continue
            sig = (used[j], sum(x in big for x in lanes[j]))
            if sig in tried:
                continue
            tried.add(sig)
            lanes[j].append(k)
            if go(i + 1):
                return True
            lanes[j].pop()
        if len(lanes) < bins:
            lanes.append([k])
            if go(i + 1):
                return True
            lanes.pop()
        return False
    return lanes if go(0) else None


def lane_layout(items, types, cols, rows):
    """Straight vertical lanes: each type is one solid block. A type only continues in the next lane when it
    is taller than the tab, and types never fill each other's gaps. None if the tab is too full for that."""
    if any(it.w > LANE or it.h > rows for it in items):
        return None
    n_lanes = cols // LANE
    order = {t.key: i for i, t in enumerate(types)}
    by: Dict[int, list] = {}
    for it in pack_order(items, types):
        by.setdefault(order.get(it.type, 99), []).append(it)
    full, tail, height = {}, {}, {}
    for k, lst in by.items():
        full[k] = []
        while True:
            put, h, rest = _fill_lane(lst, rows)
            if not rest:
                break
            full[k].append(put)
            lst = rest
        while h > 1:                                   # shortest block that still holds the last lot
            p2, h2, r2 = _fill_lane(lst, h - 1)
            if r2:
                break
            put, h = p2, h2
        tail[k], height[k] = put, h
    big = {k for k in full if full[k]}
    room = n_lanes - sum(len(v) for v in full.values())
    if room < 0:
        return None
    bins = _pack_bins(height, big, room, rows)
    if bins is None:
        return None
    lanes = []                                         # each lane: [(placed items, start row)]
    for ln in sorted(bins, key=min):
        # a block that carries on from the lane next door starts at the top, level with it
        ln = sorted(ln, key=lambda k: (k not in big, k))
        bigs = [k for k in ln if k in big]
        mixed, y = [], 0
        for k in ln:
            mixed.append((tail[k], y))
            y += height[k]
        before = [[(p, 0)] for p in full[bigs[0]]] if bigs else []
        after = [[(p, 0)] for p in full[bigs[1]]] if len(bigs) > 1 else []
        lanes += before + [mixed] + after
    return [(it, (i * LANE + dc, y + dr)) for i, ln in enumerate(lanes) for put, y in ln for it, dc, dr in put]


def shelf_layout(items, types, cols, rows):
    """Straight horizontal shelves for the "rows" fill: one shelf per item height, types side by side.
    None if it doesn't fit."""
    order = {t.key: i for i, t in enumerate(types)}
    out, y, x, h = [], 0, 0, 0
    for it in sorted(items, key=lambda it: (-it.h, order.get(it.type, 99), -it.w, -it.ilvl, it.r, it.c)):
        if it.h != h or x + it.w > cols:
            y, x, h = y + h, 0, it.h
        if y + h > rows or it.w > cols:
            return None
        out.append((it, (x, y)))
        x += it.w
    return out


def _gap_layout(items, types, cols, rows, fill):
    """Fallback for a tab too full for straight lanes: first fit into any gap."""
    order = {t.key: i for i, t in enumerate(types)}
    group = {t.key: t.group for t in types}
    tries = [pack_order(items, types),
             sorted(items, key=lambda it: (group.get(it.type, 3), -it.h, -it.area, order.get(it.type, 99), -it.ilvl,
                                           it.r, it.c)),
             sorted(items, key=lambda it: (-it.h, -it.area, group.get(it.type, 3), order.get(it.type, 99), it.r, it.c))]
    best = None
    for o in tries:
        slots, left = _first_fit(o, cols, rows, fill)
        if best is None or len(left) < len(best[1]):
            best = (slots, left, o)
        if not left:
            break
    slots, left, o = best
    blocked = set()
    for _ in range(40):
        bad = intruders(slots, cols, rows, fill)
        if not bad:
            break
        trial = set(blocked)
        for it, (c, r) in bad:
            trial.update((cc, rr) for rr in range(r, r + it.h) for cc in range(c, c + it.w))
        s2, l2 = _first_fit(o, cols, rows, fill, trial)
        if len(l2) > len(left):
            break
        blocked, slots, left = trial, s2, l2
    return slots, left


def plan_layout(items: Sequence[Item], types: Sequence[TypeDef], cols: int, rows: int, fill: str = "columns"):
    """Where every item goes: one straight block per type (lanes for "columns", shelves for "rows"). Only when
    the tab is too full for that does it fall back to filling gaps. The slots depend only on what's in the tab,
    not on where it is, so a sorted tab stays put. Returns ({id(item): (c, r)}, unplaced items)."""
    slots, left = (shelf_layout if fill == "rows" else lane_layout)(items, types, cols, rows), []
    if slots is None:
        slots, left = _gap_layout(items, types, cols, rows, fill)
    # within each type and size: highest item level on the earliest slot (in fill order); items with the
    # same level are interchangeable, so one already on a slot of its kind keeps it (fewer moves)
    idx = (lambda c, r: r * cols + c) if fill == "rows" else (lambda c, r: c * rows + r)
    groups: Dict[tuple, list] = {}
    for it, spot in slots:
        groups.setdefault((it.type, it.w, it.h), []).append((it, spot))
    place = {}
    for lst in groups.values():
        spots = sorted((sp for _, sp in lst), key=lambda sp: idx(*sp))
        its = sorted((it for it, _ in lst), key=lambda it: -it.ilvl)
        k = 0
        while k < len(its):
            j = k
            while j < len(its) and its[j].ilvl == its[k].ilvl:
                j += 1
            run, free, rest = its[k:j], set(spots[k:j]), []
            for it in run:
                here = (it.c, it.r)
                if here in free:
                    place[id(it)] = here
                    free.discard(here)
                else:
                    rest.append(it)
            for it, sp in zip(rest, [sp for sp in spots[k:j] if sp in free]):
                place[id(it)] = sp
            k = j
    return place, left


# ----------------------------------------------------------------------------- planning the moves

class Board:
    """Which item id sits in each cell (None = empty, -1 = something we must not touch)."""

    def __init__(self, cols: int, rows: int):
        self.cols, self.rows = cols, rows
        self.g = [[None] * cols for _ in range(rows)]

    def copy(self) -> "Board":
        b = Board(self.cols, self.rows)
        b.g = [row[:] for row in self.g]
        return b

    def put(self, iid, c, r, w, h):
        for rr in range(r, r + h):
            for cc in range(c, c + w):
                self.g[rr][cc] = iid

    def take(self, iid, c, r, w, h):
        for rr in range(r, r + h):
            for cc in range(c, c + w):
                if self.g[rr][cc] == iid:
                    self.g[rr][cc] = None

    def inside(self, c, r, w, h) -> bool:
        return c >= 0 and r >= 0 and c + w <= self.cols and r + h <= self.rows

    def free(self, c, r, w, h, ignore=None) -> bool:
        return self.inside(c, r, w, h) and all(self.g[rr][cc] in (None, ignore)
                                               for rr in range(r, r + h) for cc in range(c, c + w))

    def blockers(self, c, r, w, h) -> set:
        return {self.g[rr][cc] for rr in range(r, r + h) for cc in range(c, c + w)} - {None}

    def fit(self, w, h, fill="columns"):
        return fit_spot(lambda c, r: self.g[r][c] is None, self.cols, self.rows, w, h, fill)


@dataclass
class Move:
    kind: str                   # "stash" (stash -> stash), "to_inv", "from_inv", or "tab" (open tab dst[0])
    iid: int
    w: int
    h: int
    src: Tuple[int, int]
    dst: Tuple[int, int]        # for to_inv: where we expect the game to put it (it may choose another spot)


class Stuck(Exception):
    pass


class Planner:
    """Works out the next move from the current state, so after any surprise the rest is re-planned
    from what's really there. Rules: drop only into empty cells (never a swap); park blocking items in
    the inventory; bring them back as soon as their spot is free."""

    def __init__(self, items: Sequence[Item], targets: Dict[int, Tuple[int, int]], cols: int, rows: int,
                 inv_busy: Sequence[Sequence[bool]], where: Optional[Dict[int, tuple]] = None):
        self.items = list(items)
        self.target = dict(targets)                    # iid -> (c, r); items without one stay where they are
        self.stash = Board(cols, rows)
        irows, icols = len(inv_busy), len(inv_busy[0]) if inv_busy else 12
        self.inv = Board(icols, irows)
        for r in range(irows):
            for c in range(icols):
                if inv_busy[r][c]:
                    self.inv.g[r][c] = -1
        self.where = {}
        for iid, it in enumerate(self.items):
            loc = (where or {}).get(iid, ("stash", (it.c, it.r)))
            self.where[iid] = loc
            (self.stash if loc[0] == "stash" else self.inv).put(iid, *loc[1], it.w, it.h)
        self.order = sorted(self.target, key=lambda i: (self.target[i][0], self.target[i][1]))

    def copy(self) -> "Planner":
        p = Planner.__new__(Planner)
        p.items, p.target, p.order = self.items, self.target, self.order
        p.stash, p.inv, p.where = self.stash.copy(), self.inv.copy(), dict(self.where)
        return p

    def pending(self) -> List[int]:
        return [i for i in self.order if self.where[i] != ("stash", self.target[i])]

    def next_move(self) -> Optional[Move]:
        pend = self.pending()
        if not pend:
            return None
        it = self.items
        for i in pend:                                 # parked items go home as soon as their spot is free
            if self.where[i][0] == "inv" and self.stash.free(*self.target[i], it[i].w, it[i].h):
                return Move("from_inv", i, it[i].w, it[i].h, self.where[i][1], self.target[i])
        for i in pend:                                 # any item whose spot is already empty: straight in
            if self.where[i][0] == "stash" and self.stash.free(*self.target[i], it[i].w, it[i].h, ignore=i):
                return Move("stash", i, it[i].w, it[i].h, self.where[i][1], self.target[i])
        # the earliest slot whose blockers can be moved: move one of them somewhere else, biggest first
        need = {}                                      # cell -> position in the order of the item that needs it
        for k, i in enumerate(pend):
            c0, r0 = self.target[i]
            for r in range(r0, r0 + it[i].h):
                for c in range(c0, c0 + it[i].w):
                    need[(c, r)] = k
        for p in pend[:40]:
            mv = self._clear_one(p, need)
            if mv:
                return mv
        raise Stuck("there's no room to move things aside - free some inventory space")

    def _clear_one(self, p: int, need: dict) -> Optional[Move]:
        it = self.items
        tc, tr = self.target[p]
        slot = {(c, r) for r in range(tr, tr + it[p].h) for c in range(tc, tc + it[p].w)}
        cols, rows = self.stash.cols, self.stash.rows
        for b in sorted(self.stash.blockers(tc, tr, it[p].w, it[p].h) - {p},
                        key=lambda b: -it[b].w * it[b].h if b >= 0 else 0):
            if b < 0 or b not in self.target:
                return None
            w, h = it[b].w, it[b].h
            open_ = lambda c, r: self.stash.g[r][c] in (None, b) and (c, r) not in slot
            spare = fit_spot(lambda c, r: open_(c, r) and (c, r) not in need, cols, rows, w, h)
            if spare and spare != self.where[b][1]:
                return Move("stash", b, w, h, self.where[b][1], spare)
            best = None                                # else the free spot needed latest
            for r in range(rows - h + 1):
                for c in range(cols - w + 1):
                    cells = [(cc, rr) for rr in range(r, r + h) for cc in range(c, c + w)]
                    if (c, r) != self.where[b][1] and all(open_(*x) for x in cells):
                        score = min(need.get(x, 10 ** 6) for x in cells)
                        if best is None or score > best[0]:
                            best = (score, (c, r))
            if best and best[0] > need.get((tc, tr), 0):
                return Move("stash", b, w, h, self.where[b][1], best[1])
            spot = self.inv.fit(w, h)
            if spot:
                return Move("to_inv", b, w, h, self.where[b][1], spot)
        return None

    def apply(self, mv: Move, actual_dst: Optional[Tuple[int, int]] = None) -> None:
        it = self.items[mv.iid]
        dst = actual_dst or mv.dst
        loc = self.where[mv.iid]
        (self.stash if loc[0] == "stash" else self.inv).take(mv.iid, *loc[1], it.w, it.h)
        to_inv = mv.kind == "to_inv"
        (self.inv if to_inv else self.stash).put(mv.iid, *dst, it.w, it.h)
        self.where[mv.iid] = ("inv" if to_inv else "stash", dst)

    def simulate(self, limit: int = 5000) -> List[Move]:
        p, out = self.copy(), []
        while len(out) < limit:
            mv = p.next_move()
            if mv is None:
                return out
            p.apply(mv)
            out.append(mv)
        raise Stuck("the plan doesn't finish")


def reads_like(occ, board: Board) -> bool:
    """Does a reading of a grid show exactly the full and empty cells we expect everywhere? If not, something
    is covering part of it (an item's info popup, usually) or the game hasn't caught up yet."""
    return all((v != "empty") == (board.g[r][c] is not None) for r, row in enumerate(occ) for c, v in enumerate(row))


def watch_landed(read, src, dst, timeout, now, sleep, grace: float = 0.35):
    """Wait until a move shows on screen. `read()` -> (src_occ, dst_occ, clear); `src` cells must be empty and
    `dst` cells full. A picture is trusted at once only if `clear` (the whole grid reads as expected): right
    after a drop, the item's info popup can hide cells or make them look full. If the rest never reads as
    expected, the move is accepted after `grace` s, but the picture isn't kept.
    Returns (landed, src_occ, dst_occ), the pictures None unless they can be reused."""
    end, since = now() + timeout, None
    while True:
        socc, docc, clear = read()
        if all(docc[r][c] != "empty" for c, r in dst) and all(socc[r][c] == "empty" for c, r in src):
            if clear:
                return True, socc, docc
            since = now() if since is None else since
            if now() - since >= grace:
                return True, None, None
        else:
            since = None
        if now() > end and since is None:
            return False, None, None
        sleep(0.025)


MOVE_SECONDS = {"stash": 0.75, "to_inv": 0.5, "from_inv": 0.75, "tab": 1.2}


def plan_stats(moves: Sequence[Move], items_total: int, speed: float = 1.0) -> dict:
    """Numbers for the plan screen: moves, items already in place, inventory trips, seconds."""
    trips, prev = 0, ""
    for m in moves:
        if m.kind == "to_inv" and prev != "to_inv":
            trips += 1
        prev = m.kind
    moved = {m.iid for m in moves if m.iid >= 0}
    secs = sum(MOVE_SECONDS[m.kind] for m in moves) * speed
    return {"moves": len(moves), "in_place": items_total - len(moved), "trips": trips, "seconds": round(secs)}


def describe_move(mv: Move, name: str) -> str:
    """'Helmet -> column 9, row 4' (1-based, as Dan reads the grid)."""
    where = "inventory" if mv.kind == "to_inv" else f"column {mv.dst[0] + 1}, row {mv.dst[1] + 1}"
    return f"{name} \u2192 {where}"


# ----------------------------------------------------------------------------- settings + hotkeys

MOD_VKS = {0x10: "shift", 0xA0: "shift", 0xA1: "shift", 0x11: "ctrl", 0xA2: "ctrl", 0xA3: "ctrl",
           0x12: "alt", 0xA4: "alt", 0xA5: "alt"}
MAX_KEYS = 6
BAD_VKS = {0x01, 0x02, 0x1B, 0x0D, 0x20, 0x5B, 0x5C}     # clicks, Esc, Enter, Space, Windows keys
BAD_MOUSE = {"left", "right"}
VK_ESC = 0x1B

VK_NAMES = {0x08: "Backspace", 0x09: "Tab", 0x13: "Pause", 0x14: "Caps Lock", 0x21: "Page Up", 0x22: "Page Down",
            0x23: "End", 0x24: "Home", 0x25: "Left", 0x26: "Up", 0x27: "Right", 0x28: "Down", 0x2C: "Print Screen",
            0x2D: "Insert", 0x2E: "Delete", 0x90: "Num Lock", 0x91: "Scroll Lock", 0xC0: "`", 0xBD: "-",
            0xBB: "=", 0xDB: "[", 0xDD: "]", 0xDC: "\\", 0xBA: ";", 0xDE: "'", 0xBC: ",", 0xBE: ".", 0xBF: "/",
            0x6A: "Num *", 0x6B: "Num +", 0x6D: "Num -", 0x6E: "Num .", 0x6F: "Num /"}
MOUSE_NAMES = {"middle": "Middle click", "x1": "Mouse 4", "x2": "Mouse 5", "wheel_up": "Wheel up",
               "wheel_down": "Wheel down"}


def vk_name(vk: int) -> str:
    if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
        return chr(vk)
    if 0x70 <= vk <= 0x87:
        return f"F{vk - 0x6F}"
    if 0x60 <= vk <= 0x69:
        return f"Num {vk - 0x60}"
    return VK_NAMES.get(vk, f"Key {vk}")


def make_binding(dev: str, code, mods) -> dict:
    b = {"dev": dev, "mods": sorted(set(mods))}
    if dev == "key":
        b["vk"] = int(code)
    else:
        b["btn"] = str(code)
    return b


def binding_label(b: dict) -> str:
    mods = "+".join(m.capitalize() for m in b.get("mods", []))
    base = vk_name(b["vk"]) if b.get("dev") == "key" else MOUSE_NAMES.get(b.get("btn"), str(b.get("btn")))
    return f"{mods}+{base}" if mods else base


def matches(b: dict, dev: str, code, mods) -> bool:
    if b.get("dev") != dev:
        return False
    if (b.get("vk") if dev == "key" else b.get("btn")) != code:
        return False
    need = set(b.get("mods", []))
    return need <= set(mods) if need else True


def matches_any(lst, dev, code, mods) -> bool:
    return any(matches(b, dev, code, mods) for b in lst or [])


def same_key(a: dict, b: dict) -> bool:
    return a.get("dev") == b.get("dev") and a.get("vk") == b.get("vk") and a.get("btn") == b.get("btn") \
        and sorted(a.get("mods", [])) == sorted(b.get("mods", []))


def add_binding(lst, b, other, other_name):
    """(new list, '') or (old list, reason it wasn't added)."""
    if b.get("dev") == "key" and b.get("vk") in BAD_VKS:
        return lst, "that key can't be used"
    if b.get("dev") == "mouse" and b.get("btn") in BAD_MOUSE:
        return lst, "left/right click can't be used"
    if any(same_key(b, x) for x in lst):
        return lst, "it's already there"
    if any(same_key(b, x) for x in other):
        return lst, f"it's already the {other_name} key"
    if len(lst) >= MAX_KEYS:
        return lst, f"{MAX_KEYS} keys at most"
    return list(lst) + [b], ""


def mouse_input(msg: int, data: int):
    """Low-level mouse message -> (button, down) or None."""
    hi = (data >> 16) & 0xFFFF
    if msg == 0x207:
        return "middle", True
    if msg == 0x208:
        return "middle", False
    if msg in (0x20B, 0x20C):
        return ("x1" if hi == 1 else "x2"), msg == 0x20B
    if msg == 0x20A:
        return ("wheel_up" if hi < 0x8000 else "wheel_down"), True
    return None


DEFAULTS = {
    "game": "poe2",
    "sort_keys": [],                # hotkeys ship unbound (Dan's rule)
    "kill_keys": [],
    "types": {"poe2": None, "poe1": None},     # None = use the built-in starter list
    "calib": {},                    # "<w>x<h>": {stash frame, inv grid, search, park}
    "settle_ms": 260,               # wait after typing a search before the screenshot
    "fill": "columns",              # sort direction: "columns" (vertical bands) or "rows" (horizontal)
    "move_ms": 130,                 # pause after each click (start slow; tuned with Dan watching)
    "sec_per_move": 0.0,            # measured on the last sort, for the plan's time estimate
    "levels": True,                 # read item levels while scanning (8 more searches) and order by them
    "topmost": True,
    "geom": "",
    "sets": [],                     # tab sets: [{"id", "name", "game", "tabs": [picture of each tab's row]}]
    "active": "",                   # id of the set that Scan/Sort work on; "" = the tab that's open
}


def merge_settings(d) -> dict:
    s = json.loads(json.dumps(DEFAULTS))
    if isinstance(d, dict):
        for k, v in d.items():
            if k in s and (s[k] is None or isinstance(v, type(s[k])) or (isinstance(s[k], dict) and isinstance(v, dict))):
                s[k] = v
    if s["game"] not in ("poe1", "poe2"):
        s["game"] = "poe2"
    for k in ("sort_keys", "kill_keys"):
        s[k] = [b for b in s[k] if isinstance(b, dict) and b.get("dev") in ("key", "mouse")][:MAX_KEYS]
    s["settle_ms"] = max(80, min(2000, int(s.get("settle_ms", 260))))
    s["move_ms"] = max(20, min(1000, int(s.get("move_ms", 60))))
    if s["fill"] not in FILLS:
        s["fill"] = "columns"
    return s


def term_list(s: dict) -> List[TypeDef]:
    custom = (s.get("types") or {}).get(s.get("game", "poe2"))
    return types_from(custom) if custom else types_from(default_types(s.get("game", "poe2")))


# ----------------------------------------------------------------------------- PoE

def is_poe_process(name) -> bool:
    return bool(name) and str(name).lower().startswith("pathofexile")


def game_of(exe: str) -> str:
    return "poe2" if "path of exile 2" in (exe or "").lower() else "poe1"


def scan_summary(items: Sequence[Item], types: Sequence[TypeDef]) -> List[Tuple[str, str, int]]:
    """[(name, colour, count)] in term order, unknown last."""
    counts = type_counts(items)
    out = [(t.name, t.colour, counts[t.key]) for t in types if counts.get(t.key)]
    if counts.get(""):
        out.append(("Not recognised", UNKNOWN_COLOUR, counts[""]))
    return out


def safe_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")

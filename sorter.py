"""PoE Stash Sorter - tidies a Path of Exile stash tab, or several tabs as one, grouped by item type.

Scan never moves anything: it reads the tab, then types each search term into the stash's "Highlight Items"
box (Ctrl+F, paste) and reads which items light up. Sort plans first, then moves items one checked move at a time.
"""
import base64
import ctypes
import json
import os
import queue
import struct
import sys
import threading
import time
import tkinter as tk
import traceback
import zlib
from ctypes import wintypes
from pathlib import Path

import stashcore as sc
import stashtabs as st

__version__ = "0.5.0"
APP = "PoE Stash Sorter"
IS_WIN = sys.platform == "win32"
BASE = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
RES = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
DATA = BASE / "poe_stash_sorter_data"
SETTINGS = DATA / "settings.json"
ERRLOG = DATA / "errors.txt"
LAST = DATA / "last_scan"

# Dan's Workshop look (graphite and gold)
BG, CARD, RAISED, LINE = "#16181c", "#1f2227", "#262a30", "#2c3036"
TEXT, MUTED, GREEN, RED, AMBER = "#e8e6e1", "#8b8f97", "#4cc38a", "#d9776b", "#d8a24a"
GOLD, GOLD_HI, GOLD_BG = "#c9a24a", "#dcb76a", "#231f15"
F, FS, FB, FBIG = ("Segoe UI", 10), ("Segoe UI", 9), ("Segoe UI Semibold", 10), ("Segoe UI Semibold", 15)


def load_json(p: Path, default):
    try:
        return json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return default


def save_json(p: Path, data) -> None:
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), "utf-8")
        os.replace(tmp, p)
    except OSError:
        pass


def log_error(where: str) -> None:
    try:
        DATA.mkdir(exist_ok=True)
        with open(ERRLOG, "a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} {where}\n{traceback.format_exc()}\n")
        if ERRLOG.stat().st_size > 200_000:
            ERRLOG.write_text(ERRLOG.read_text("utf-8")[-100_000:], "utf-8")
    except OSError:
        pass


def png_bytes(shot: "sc.Shot") -> bytes:
    """Small PNG writer (no Pillow in the app)."""
    raw = bytearray()
    w = shot.w
    for y in range(shot.h):
        row = shot.buf[y * w * 4:(y + 1) * w * 4]
        rgb = bytearray(w * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = row[2::4], row[1::4], row[0::4]
        raw += b"\x00" + rgb

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, shot.h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 3)) + chunk(b"IEND", b""))


def write_png(path: Path, shot: "sc.Shot") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png_bytes(shot))


# ----------------------------------------------------------------------------- Windows bits

LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM) if IS_WIN else None
OUR_TAG = 0x504F4553  # "POES" in dwExtraInfo: marks our own input so our hooks ignore it

if IS_WIN:
    _u32 = ctypes.windll.user32
    _k32 = ctypes.windll.kernel32
    _gdi = ctypes.windll.gdi32
    _u32.GetForegroundWindow.restype = wintypes.HWND
    _u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _u32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    _u32.SetWindowsHookExW.restype = wintypes.HHOOK
    _u32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    _u32.CallNextHookEx.restype = LRESULT
    _u32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    _u32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    _u32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _u32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _u32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _u32.IsWindowVisible.argtypes = [wintypes.HWND]
    _u32.IsIconic.argtypes = [wintypes.HWND]
    _u32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _u32.GetDC.restype = wintypes.HDC
    _u32.GetDC.argtypes = [wintypes.HWND]
    _u32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _gdi.CreateCompatibleDC.restype = wintypes.HDC
    _gdi.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _gdi.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    _gdi.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    _gdi.SelectObject.restype = wintypes.HGDIOBJ
    _gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _gdi.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                            wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    _gdi.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                               ctypes.c_void_p, wintypes.UINT]
    _gdi.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi.DeleteDC.argtypes = [wintypes.HDC]
    _u32.OpenClipboard.argtypes = [wintypes.HWND]
    _u32.GetClipboardData.restype = wintypes.HANDLE
    _u32.GetClipboardData.argtypes = [wintypes.UINT]
    _u32.SetClipboardData.restype = wintypes.HANDLE
    _u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _u32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    _k32.GlobalAlloc.restype = wintypes.HGLOBAL
    _k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _k32.GlobalLock.restype = ctypes.c_void_p
    _k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _k32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    _k32.GetModuleHandleW.restype = wintypes.HMODULE
    _ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def foreground_pid() -> int:
    if not IS_WIN:
        return 0
    pid = wintypes.DWORD(0)
    _u32.GetWindowThreadProcessId(_u32.GetForegroundWindow(), ctypes.byref(pid))
    return int(pid.value)


def find_poe():
    """{pid: exe path} of running Path of Exile 1/2 clients."""
    import psutil
    out = {}
    for p in psutil.process_iter(["name", "exe"]):
        if sc.is_poe_process(p.info.get("name")):
            out[p.pid] = p.info.get("exe") or ""
    return out


def poe_window(pids) -> int:
    """The game's main window (biggest visible top-level window of those processes)."""
    best = [0, 0]

    def cb(hwnd, _):
        pid = wintypes.DWORD(0)
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and _u32.IsWindowVisible(hwnd):
            r = wintypes.RECT()
            _u32.GetWindowRect(hwnd, ctypes.byref(r))
            area = (r.right - r.left) * (r.bottom - r.top)
            if area > best[1]:
                best[:] = [hwnd, area]
        return True
    _u32.EnumWindows(_ENUMPROC(cb), 0)
    return best[0]


def client_rect(hwnd):
    """(x, y, w, h) of the window's inside, on screen."""
    r = wintypes.RECT()
    _u32.GetClientRect(hwnd, ctypes.byref(r))
    p = wintypes.POINT(0, 0)
    _u32.ClientToScreen(hwnd, ctypes.byref(p))
    return p.x, p.y, r.right - r.left, r.bottom - r.top


def grab(x: int, y: int, w: int, h: int) -> sc.Shot:
    """Screenshot of a screen rectangle (BitBlt; works with Windowed Fullscreen)."""
    sdc = _u32.GetDC(None)
    mdc = _gdi.CreateCompatibleDC(sdc)
    bmp = _gdi.CreateCompatibleBitmap(sdc, w, h)
    old = _gdi.SelectObject(mdc, bmp)
    try:
        _gdi.BitBlt(mdc, 0, 0, w, h, sdc, x, y, 0x00CC0020 | 0x40000000)    # SRCCOPY | CAPTUREBLT
        bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(w * h * 4)
        _gdi.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
        return sc.Shot(w, h, buf.raw, x, y)
    finally:
        _gdi.SelectObject(mdc, old)
        _gdi.DeleteObject(bmp)
        _gdi.DeleteDC(mdc)
        _u32.ReleaseDC(None, sdc)


SC = {"ctrl": 0x1D, "f": 0x21, "a": 0x1E, "v": 0x2F, "backspace": 0x0E}


def _key(scan: int, up: bool) -> INPUT:
    i = INPUT()
    i.type = 1
    i.u.ki = KEYBDINPUT(0, scan, 0x0008 | (0x0002 if up else 0), 0, OUR_TAG)
    return i


def press(*names, gap: float = 0.018) -> None:
    """Press a key combo, e.g. press('ctrl', 'f'): downs in order, ups in reverse."""
    for n in names:
        _u32.SendInput(1, ctypes.byref(_key(SC[n], False)), ctypes.sizeof(INPUT))
        time.sleep(gap)
    for n in reversed(names):
        _u32.SendInput(1, ctypes.byref(_key(SC[n], True)), ctypes.sizeof(INPUT))
        time.sleep(gap)


def move_mouse(x: int, y: int) -> None:
    """Move the pointer (no click)."""
    vx, vy = _u32.GetSystemMetrics(76), _u32.GetSystemMetrics(77)
    vw, vh = _u32.GetSystemMetrics(78), _u32.GetSystemMetrics(79)
    i = INPUT()
    i.type = 0
    i.u.mi = MOUSEINPUT(int((x - vx) * 65535 / max(vw - 1, 1)), int((y - vy) * 65535 / max(vh - 1, 1)), 0,
                        0x0001 | 0x8000 | 0x4000, 0, OUR_TAG)       # MOVE | ABSOLUTE | VIRTUALDESK
    _u32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))


def click(x: int, y: int, ctrl: bool = False) -> None:
    """Move there and left-click once (with Ctrl held for Ctrl+click). Screen coordinates."""
    move_mouse(x, y)
    time.sleep(0.012)
    if ctrl:
        _u32.SendInput(1, ctypes.byref(_key(SC["ctrl"], False)), ctypes.sizeof(INPUT))
        time.sleep(0.025)
    for flag in (0x0002, 0x0004):                                  # LEFTDOWN, LEFTUP
        i = INPUT()
        i.type = 0
        i.u.mi = MOUSEINPUT(0, 0, 0, flag, 0, OUR_TAG)
        _u32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))
        time.sleep(0.012)
    if ctrl:
        time.sleep(0.02)
        _u32.SendInput(1, ctypes.byref(_key(SC["ctrl"], True)), ctypes.sizeof(INPUT))


def wheel(x: int, y: int, notches: int) -> None:
    """Move there and turn the mouse wheel (positive = up)."""
    move_mouse(x, y)
    time.sleep(0.02)
    i = INPUT()
    i.type = 0
    i.u.mi = MOUSEINPUT(0, 0, (notches * 120) & 0xFFFFFFFF, 0x0800, 0, OUR_TAG)
    _u32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))


def clipboard_get():
    """Text on the clipboard (None if it holds something else / nothing)."""
    if not _u32.OpenClipboard(None):
        return None
    try:
        if not _u32.IsClipboardFormatAvailable(13):
            return None
        h = _u32.GetClipboardData(13)
        if not h:
            return None
        p = _k32.GlobalLock(h)
        try:
            return ctypes.wstring_at(p) if p else None
        finally:
            _k32.GlobalUnlock(h)
    finally:
        _u32.CloseClipboard()


def clipboard_set(text: str) -> bool:
    data = ctypes.create_unicode_buffer(text)
    size = ctypes.sizeof(data)
    for _ in range(10):
        if _u32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        return False
    try:
        _u32.EmptyClipboard()
        h = _k32.GlobalAlloc(0x0002, size)
        p = _k32.GlobalLock(h)
        ctypes.memmove(p, data, size)
        _k32.GlobalUnlock(h)
        if not _u32.SetClipboardData(13, h):
            _k32.GlobalFree(h)
            return False
        return True
    finally:
        _u32.CloseClipboard()


def set_window_icon(root, ico: Path) -> None:
    """Exact-size icons for the title bar and taskbar (same picture as the Workshop tile)."""
    if not IS_WIN or not ico.is_file():
        return
    try:
        root.update_idletasks()
        hwnd = int(root.wm_frame(), 16)
        try:
            dpi = _u32.GetDpiForWindow(hwnd) or 96
            big, small = _u32.GetSystemMetricsForDpi(11, dpi), _u32.GetSystemMetricsForDpi(49, dpi)
        except AttributeError:
            big, small = _u32.GetSystemMetrics(11), _u32.GetSystemMetrics(49)
        _u32.LoadImageW.restype = wintypes.HANDLE
        _u32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        _u32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        hb = _u32.LoadImageW(None, str(ico), 1, big, big, 0x10)
        hs = _u32.LoadImageW(None, str(ico), 1, small, small, 0x10)
        if hb:
            _u32.SendMessageW(hwnd, 0x80, 1, hb)
        if hs:
            _u32.SendMessageW(hwnd, 0x80, 0, hs)
        root._icons = (hb, hs)
    except Exception:
        log_error("icon")


def it_cells(at, it):
    """The cells an item of it.w x it.h covers with its top-left at `at`."""
    return [(c, r) for r in range(at[1], at[1] + it.h) for c in range(at[0], at[0] + it.w)]


def fmt_secs(s) -> str:
    s = max(0, int(round(s)))
    return f"{s // 60}:{s % 60:02d}"


class Stopped(Exception):
    """Stop now. `move` = the move that was going on (shown in the red stop message)."""

    def __init__(self, why, move=""):
        super().__init__(why)
        self.move = move


# ----------------------------------------------------------------------------- hotkeys

class Hooks(threading.Thread):
    """Low-level keyboard + mouse hooks for the Sort and Kill keys (and choosing them).
    Callbacks stay tiny and hand work to the app; our own injected input is ignored."""

    def __init__(self, app):
        super().__init__(daemon=True)
        self.app = app
        self.tid = 0
        self.mods = set()
        self.held = set()
        self.swallow_up = set()
        self.ok = False
        self._kb = HOOKPROC(self._on_key)
        self._ms = HOOKPROC(self._on_mouse)

    def run(self):
        self.tid = _k32.GetCurrentThreadId()
        hmod = _k32.GetModuleHandleW(None)
        hk = _u32.SetWindowsHookExW(13, self._kb, hmod, 0)
        hm = _u32.SetWindowsHookExW(14, self._ms, hmod, 0)
        self.ok = bool(hk and hm)
        msg = wintypes.MSG()
        while _u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        for h in (hk, hm):
            if h:
                _u32.UnhookWindowsHookEx(h)

    def stop(self):
        if self.tid:
            _u32.PostThreadMessageW(self.tid, 0x0012, 0, 0)

    def _on_key(self, n, wp, lp):
        try:
            if n == 0:
                k = ctypes.cast(lp, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if not (k.flags & 0x10) and k.dwExtraInfo != OUR_TAG:
                    down = wp in (0x100, 0x104)
                    mod = sc.MOD_VKS.get(k.vkCode)
                    if mod:
                        (self.mods.add if down else self.mods.discard)(mod)
                    elif self.handle("key", int(k.vkCode), down):
                        return 1
        except Exception:
            log_error("key hook")
        return _u32.CallNextHookEx(None, n, wp, lp)

    def _on_mouse(self, n, wp, lp):
        try:
            if n == 0 and wp != 0x200:
                m = ctypes.cast(lp, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                if not (m.flags & 0x01) and m.dwExtraInfo != OUR_TAG:
                    ev = sc.mouse_input(int(wp), int(m.mouseData))
                    if ev and self.handle("mouse", ev[0], ev[1]):
                        return 1
        except Exception:
            log_error("mouse hook")
        return _u32.CallNextHookEx(None, n, wp, lp)

    def handle(self, dev, code, down) -> bool:
        a = self.app
        ident = (dev, code)
        if not down:
            self.held.discard(ident)
            if ident in self.swallow_up:
                self.swallow_up.discard(ident)
                return True
            return False
        if a.capturing:
            if dev == "key" and code == sc.VK_ESC:
                a.ui.put(("captured", None))
                self.swallow_up.add(ident)
                return True
            if dev == "mouse" and code in sc.BAD_MOUSE:
                return False
            a.ui.put(("captured", sc.make_binding(dev, code, self.mods)))
            if dev == "key" or code in ("middle", "x1", "x2"):
                self.swallow_up.add(ident)
            return True
        repeat = ident in self.held
        if not (dev == "mouse" and code.startswith("wheel")):
            self.held.add(ident)
        if repeat:
            return False
        if sc.matches_any(a.s["kill_keys"], dev, code, self.mods):
            a.kill("kill key")                    # works everywhere, instantly
            return False
        if sc.matches_any(a.s["sort_keys"], dev, code, self.mods) and a.poe_in_front():
            a.ui.put(("hotkey_sort", None))
        return False


# ----------------------------------------------------------------------------- the window

class SorterApp:
    def __init__(self):
        self.s = sc.merge_settings(load_json(SETTINGS, {}))
        self.s["sets"] = st.clean_sets(self.s["sets"])
        self.admin = is_admin()
        self.ui: "queue.Queue" = queue.Queue()       # (what, arg) for the Tk thread
        self.capturing = ""
        self.busy = ""                               # "" | "calibrate" | "scan"
        self.stop = threading.Event()
        self.poe = {}
        self.pids = frozenset()
        self.hwnd = 0
        self.client = None                           # (x, y, w, h)
        self.ready = {"poe": (False, "Looking for Path of Exile…"), "stash": (False, "Not calibrated yet"),
                      "inv": (False, "Not checked yet")}
        self.scan = None                             # last scan result
        self.view = "after"
        self.settings_open = False
        self.mode = "main"                           # main | plan | bar | done | settings | pick
        self.pick = None                             # the tab picker's state while it's open
        self.stop_info = None                        # (why, move, extra) after a stopped sort
        self.after_scan = ""                         # "plan" = show the plan when the scan finishes
        self.inv_busy = None                         # inventory cells in use, from the last look

        r = self.root = tk.Tk()
        r.title(APP)
        r.configure(bg=BG)
        r.resizable(False, False)
        r.attributes("-topmost", self.s["topmost"])
        if self.s["geom"]:
            try:
                r.geometry(self.s["geom"])
            except tk.TclError:
                pass
        r.protocol("WM_DELETE_WINDOW", self.close)

        self.wrap = tk.Frame(r, bg=BG, padx=16, pady=14)
        self.wrap.pack(fill="both", expand=True)
        self.build_main()
        set_window_icon(r, RES / "sorter.ico")
        r.update_idletasks()
        self.my_hwnd = int(r.wm_frame(), 16) if IS_WIN else 0

        self.hooks = Hooks(self) if IS_WIN else None
        if self.hooks:
            self.hooks.start()
        r.after(100, self.pump)
        r.after(300, self.refresh)
        self.load_last_scan()

    # ---------------------------------------------------------------- widgets
    def button(self, parent, text, cmd, primary=False, small=False):
        b = tk.Label(parent, text=text, font=FS if small else FB, cursor="hand2", padx=8 if small else 14,
                     pady=1 if small else 5)
        b._primary, b._enabled, b._cmd = primary, True, cmd
        b.bind("<Button-1>", lambda e: b._enabled and b._cmd())
        b.bind("<Enter>", lambda e: b._enabled and b.configure(bg=GOLD_HI if b._primary else LINE))
        b.bind("<Leave>", lambda e: self.paint(b))
        self.paint(b)
        return b

    def paint(self, b):
        if not b._enabled:
            b.configure(fg="#5c6068", bg="#1c1e22", cursor="arrow")
        else:
            b.configure(fg="#1a1610" if b._primary else TEXT, bg=GOLD if b._primary else RAISED, cursor="hand2")

    def enable(self, b, on):
        b._enabled = bool(on)
        self.paint(b)

    def clear(self):
        for w in self.wrap.winfo_children():
            w.destroy()

    def header(self, title=APP, sub=f"v{__version__}", game_toggle=True):
        head = tk.Frame(self.wrap, bg=BG)
        head.pack(fill="x")
        tk.Label(head, text=title, font=FBIG, fg=TEXT, bg=BG).pack(side="left")
        tk.Label(head, text=sub, font=FS, fg=MUTED, bg=BG).pack(side="left", padx=(8, 0), pady=(6, 0))
        if game_toggle:
            gear = tk.Label(head, text="⚙", font=("Segoe UI Symbol", 14), fg=MUTED, bg=BG, cursor="hand2")
            gear.pack(side="right", padx=(8, 0))
            gear.bind("<Button-1>", lambda e: self.build_settings())
            gear.bind("<Enter>", lambda e: gear.configure(fg=GOLD_HI))
            gear.bind("<Leave>", lambda e: gear.configure(fg=MUTED))
            self.segmented(head, [("poe1", "PoE 1"), ("poe2", "PoE 2")], self.s["game"], self.set_game).pack(side="right")
        return head

    def segmented(self, parent, options, current, pick, bg=CARD):
        seg = tk.Frame(parent, bg=LINE, padx=1, pady=1)
        for key, label in options:
            on = key == current
            b = tk.Label(seg, text=label, font=FS, padx=9, pady=2, cursor="hand2",
                         fg="#1a1610" if on else MUTED, bg=GOLD if on else bg)
            b.pack(side="left")
            b.bind("<Button-1>", lambda e, k=key: pick(k))
        return seg

    def card(self, pady=(10, 0), **kw):
        c = tk.Frame(self.wrap, bg=CARD, highlightthickness=1, highlightbackground=LINE, padx=12, pady=10, **kw)
        c.pack(fill="x", pady=pady)
        return c

    def draw_grid(self, cv, px, items, spots, n, types):
        """Mini stash: items (Item) drawn at spots (list of (c, r) or None), px wide."""
        cv.delete("all")
        size = px / n
        cv.create_rectangle(0, 0, px, px, fill="#121418", outline="")
        for it, spot in zip(items, spots):
            if not spot:
                continue
            c, r = spot
            t = types.get(it.type)
            cv.create_rectangle(c * size + 1, r * size + 1, (c + it.w) * size - 1, (r + it.h) * size - 1,
                                fill=t.colour if t else sc.UNKNOWN_COLOUR, outline="#0c0d10")

    def draw_tabs(self, cv, w, h, items, spots, sizes, types):
        """Several mini stashes on one canvas. spots: (tab, (c, r)) or None per item."""
        n, gap = len(sizes), 8
        if n == 1:
            return self.draw_grid(cv, w, items, [p and p[1] for p in spots], sizes[0], types)
        cv.delete("all")
        cols = min(range(1, n + 1), key=lambda c: (-min((w - gap * (c - 1)) / c, (h - gap * (-(-n // c) - 1)) / -(-n // c)), c))
        rows = -(-n // cols)
        side = min((w - gap * (cols - 1)) / cols, (h - gap * (rows - 1)) / rows)
        x0 = (w - side * cols - gap * (cols - 1)) / 2
        y0 = (h - side * rows - gap * (rows - 1)) / 2
        at = [(x0 + (t % cols) * (side + gap), y0 + (t // cols) * (side + gap)) for t in range(n)]
        for x, y in at:
            cv.create_rectangle(x, y, x + side, y + side, fill="#121418", outline=LINE)
        for it, spot in zip(items, spots):
            if not spot:
                continue
            t, (c, r) = spot
            (x, y), k = at[t], side / sizes[t]
            ty = types.get(it.type)
            m = 1 if k * it.w > 6 else 0.5
            cv.create_rectangle(x + c * k + m, y + r * k + m, x + (c + it.w) * k - m, y + (r + it.h) * k - m,
                                fill=ty.colour if ty else sc.UNKNOWN_COLOUR, outline="#0c0d10")

    def pic_image(self, pic, cut=0):
        """A tab's saved picture as a Tk image (kept alive on self)."""
        im = tk.PhotoImage(data=base64.b64encode(png_bytes(st.pic_shot(pic))))
        self._pics.append(im)
        return im

    # ---------------------------------------------------------------- what to sort: the open tab, or a tab set
    def sets(self):
        return [d for d in self.s["sets"] if d["game"] == self.s["game"]]

    def active(self):
        """The chosen tab set, or None for the tab that's open."""
        return next((d for d in self.sets() if d["id"] == self.s["active"]), None)

    def set_active(self, sid):
        if self.busy or sid == self.s["active"]:
            return
        self.s["active"] = sid
        self.save()
        self.scan = None                             # another tab: the old scan says nothing about it
        self.build_main()

    def build_what(self):
        """The "what to sort" row on the main screen."""
        c = self.card()
        top = tk.Frame(c, bg=CARD)
        top.pack(fill="x")
        tk.Label(top, text="Sort", font=FS, fg=MUTED, bg=CARD).pack(side="left", padx=(0, 8))
        cur = self.active()
        self.segmented(top, [("", "Open tab")] + [(d["id"], d["name"]) for d in self.sets()],
                       cur["id"] if cur else "", self.set_active).pack(side="left")
        if len(self.sets()) < st.MAX_SETS:
            self.button(c if len(self.sets()) > 1 else top, "+ Tabs", lambda: self.open_picker(None), small=True
                        ).pack(side="right", anchor="e")
        if cur:
            row = tk.Frame(c, bg=CARD)
            row.pack(fill="x", pady=(8, 0))
            for i, t in enumerate(cur["tabs"][:4]):
                tk.Label(row, image=self.pic_image(t), bg=LINE, bd=1).grid(row=i // 2, column=i % 2, padx=(0, 6), pady=(0, 4))
            self.button(row, "Edit", lambda: self.open_picker(cur), small=True).grid(row=0, column=2, sticky="e")
            more = f" (+{len(cur['tabs']) - 4} more)" if len(cur["tabs"]) > 4 else ""
            tk.Label(c, text=("Sorted as one big tab: every type stays whole in one of them." if len(cur["tabs"]) > 1
                              else "It opens this tab by itself.") + more,
                     font=FS, fg=MUTED, bg=CARD, anchor="w").pack(fill="x")

    def build_main(self):
        self.mode = "main"
        self.settings_open = False
        self._drawn = None
        self.clear()
        self._pics = []
        self.root.geometry("")
        w = self.wrap
        self.header()
        if not self.admin:
            tk.Label(w, text="Not running as administrator - it can't send input to the game.\n"
                             "Open it from Dan's Workshop.", font=FS, fg=RED, bg="#2a1c1a", justify="left",
                     padx=10, pady=6, anchor="w").pack(fill="x", pady=(10, 0))
        if self.s["game"] == "poe1":
            tk.Label(w, text="PoE 1 support comes later - PoE 2 first.", font=FS, fg=AMBER, bg=GOLD_BG,
                     padx=10, pady=6, anchor="w").pack(fill="x", pady=(10, 0))
        if self.stop_info:
            why, move, extra = self.stop_info
            box = tk.Frame(w, bg="#2a1c1a", highlightthickness=1, highlightbackground="#6a3530", padx=12, pady=8)
            box.pack(fill="x", pady=(10, 0))
            tk.Label(box, text=f"Stopped: {why}", font=FB, fg=RED, bg="#2a1c1a", anchor="w", justify="left",
                     wraplength=360).pack(fill="x")
            if move:
                tk.Label(box, text=f"Now: {move}", font=FS, fg=TEXT, bg="#2a1c1a", anchor="w").pack(fill="x", pady=(2, 0))
            if extra:
                tk.Label(box, text=extra, font=FS, fg=MUTED, bg="#2a1c1a", anchor="w", justify="left",
                         wraplength=360).pack(fill="x", pady=(2, 0))

        card = self.card(pady=(12, 0))
        self.check_rows = {}
        for key, title in (("poe", "Path of Exile window found"), ("stash", "Stash open & grid locked"),
                           ("inv", "Inventory has room")):
            row = tk.Frame(card, bg=CARD)
            row.pack(fill="x", pady=2)
            mark = tk.Label(row, text="•", font=FB, width=2, bg=CARD, fg=MUTED)
            mark.pack(side="left")
            box = tk.Frame(row, bg=CARD)
            box.pack(side="left", fill="x", expand=True)
            tk.Label(box, text=title, font=F, fg=TEXT, bg=CARD, anchor="w").pack(fill="x")
            sub = tk.Label(box, text="", font=FS, fg=MUTED, bg=CARD, anchor="w", justify="left", wraplength=290)
            sub.pack(fill="x")
            self.check_rows[key] = (mark, sub)
            if key == "stash":
                self.cal_btn = self.button(row, "Calibrate", self.calibrate, small=True)
                self.cal_btn.pack(side="right", anchor="n")

        self.build_what()
        pv = self.card()
        top = tk.Frame(pv, bg=CARD)
        top.pack(fill="x")
        self.pv_title = tk.Label(top, text="Planned layout", font=FB, fg=TEXT, bg=CARD)
        self.pv_title.pack(side="left")
        self.view_box = tk.Frame(top, bg=CARD)
        self.view_box.pack(side="right")
        self.canvas = tk.Canvas(pv, width=360, height=360, bg="#101216", highlightthickness=0)
        self.canvas.pack(pady=(8, 6))
        self.fill_box = tk.Frame(pv, bg=CARD)
        self.fill_box.pack(fill="x", pady=(0, 6))
        self.legend = tk.Frame(pv, bg=CARD)
        self.legend.pack(fill="x")
        self.flags = tk.Label(pv, text="", font=FS, fg=AMBER, bg=CARD, anchor="w", justify="left", wraplength=360)
        self.flags.pack(fill="x", pady=(4, 0))

        btns = tk.Frame(w, bg=BG)
        btns.pack(fill="x", pady=(12, 0))
        self.scan_btn = self.button(btns, "Scan", self.start_scan)
        self.scan_btn.pack(side="left")
        self.sort_btn = self.button(btns, "Sort", self.open_plan, primary=True)
        self.sort_btn.pack(side="left", padx=(8, 0))
        tk.Label(btns, text="Sort shows the plan first", font=FS, fg=MUTED, bg=BG).pack(side="left", padx=(10, 0))
        self.status = tk.Label(w, text="", font=FS, fg=MUTED, bg=BG, anchor="w", justify="left", wraplength=380)
        self.status.pack(fill="x", pady=(10, 0))
        self.kill_lbl = tk.Label(w, text="", font=FS, bg=BG, anchor="w")
        self.kill_lbl.pack(fill="x", pady=(2, 0))
        self.render()

    def fill_toggle(self, parent):
        row = tk.Frame(parent, bg=CARD)
        tk.Label(row, text="Fill by", font=FS, fg=MUTED, bg=CARD).pack(side="left", padx=(0, 6))
        self.segmented(row, [("columns", "Columns ↓"), ("rows", "Rows →")], self.s["fill"], self.set_fill).pack(side="left")
        return row

    def set_fill(self, f):
        if self.busy or f == self.s["fill"]:
            return
        self.s["fill"] = f
        self.save()
        if self.scan:
            self.make_plan(self.scan)
        self._drawn = None
        (self.build_plan if self.mode == "plan" else self.build_main)()

    # ---------------------------------------------------------------- D: the plan, before anything moves
    def open_plan(self):
        """Sort button / Sort hotkey: scan first if needed, then show the plan."""
        if self.busy or self.s["game"] != "poe2" or not self.calib():
            return
        self.stop_info = None
        if not self.scan or time.time() - self.scan.get("t", 0) > 600:
            self.after_scan = "plan"
            self.start_scan()
            return
        self.make_plan(self.scan)
        self.build_plan()

    def build_plan(self):
        self.mode = "plan"
        self.settings_open = False
        self.clear()
        self.root.geometry("")
        scan = self.scan
        st = scan.get("stats") or {}
        self.header("Ready to sort", f"scanned {scan.get('when', '')}", game_toggle=False)
        tiles = tk.Frame(self.wrap, bg=BG)
        tiles.pack(fill="x", pady=(12, 0))
        moved = st.get("items_moved", 0)
        vals = [(str(moved) if st else "–", "items to move", GOLD_HI),
                (str(st.get("in_place", "–")), "already in place", TEXT),
                (str(st.get("trips", "–")), "inventory trips", TEXT),
                (fmt_secs(st["seconds"]) if st else "–", f"estimated · {st.get('moves', 0)} moves", TEXT)]
        for i, (big, small, colour) in enumerate(vals):
            t = tk.Frame(tiles, bg=CARD, highlightthickness=1, highlightbackground=LINE, padx=10, pady=6)
            t.grid(row=i // 2, column=i % 2, sticky="nsew", padx=(0 if i % 2 == 0 else 4, 0 if i % 2 else 4), pady=3)
            tk.Label(t, text=big, font=("Segoe UI Semibold", 17), fg=colour, bg=CARD, anchor="w").pack(fill="x")
            tk.Label(t, text=small, font=FS, fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
        tiles.columnconfigure(0, weight=1)
        tiles.columnconfigure(1, weight=1)

        grids = self.card()
        self.fill_toggle(grids).pack(anchor="w", pady=(0, 8))
        row = tk.Frame(grids, bg=CARD)
        row.pack()
        items = scan["items"]
        self.two_grids(row, scan["types"], items, scan["sizes"],
                       (("Now", [(it.tab, (it.c, it.r)) for it in items]),
                        ("After", [scan["plan"].get(id(it)) for it in items])))

        pre = self.card()
        tk.Label(pre, text="Before it starts", font=FB, fg=TEXT, bg=CARD, anchor="w").pack(fill="x")
        self.pre_rows = tk.Frame(pre, bg=CARD)
        self.pre_rows.pack(fill="x", pady=(4, 0))

        btns = tk.Frame(self.wrap, bg=BG)
        btns.pack(fill="x", pady=(12, 0))
        self.start_btn = self.button(btns, "Start sort", self.start_sort, primary=True)
        self.start_btn.pack(side="left")
        self.button(btns, "Rescan", self.rescan_for_plan).pack(side="left", padx=(8, 0))
        self.button(btns, "Back", self.build_main).pack(side="left", padx=(8, 0))
        self.status = tk.Label(self.wrap, text="", font=FS, fg=MUTED, bg=BG, anchor="w", justify="left",
                               wraplength=380)
        self.status.pack(fill="x", pady=(8, 0))
        tk.Label(self.wrap, text="Pressing the Sort hotkey again also starts it. While it runs, the window "
                                 "shrinks to a small bar between your stash and inventory.", font=FS, fg=MUTED,
                 bg=BG, anchor="w", justify="left", wraplength=380).pack(fill="x", pady=(10, 0))
        self.render()

    def two_grids(self, row, types, items, sizes, pair):
        """Now / After (or Before / After): side by side for one tab, one above the other for several."""
        types = {t.key: t for t in types}
        n = len(sizes)
        w, h = (172, 172) if n == 1 else (360, 172 if n == 2 else 114 if n == 3 else 172)
        for label, spots in pair:
            col = tk.Frame(row, bg=CARD)
            col.pack(side="left" if n == 1 else "top", padx=4, pady=(0, 0 if n == 1 else 4))
            cv = tk.Canvas(col, width=w, height=h, bg="#101216" if n == 1 else CARD, highlightthickness=0)
            cv.pack()
            self.draw_tabs(cv, w, h, items, spots, sizes, types)
            tk.Label(col, text=label, font=FS, fg=MUTED, bg=CARD).pack()

    def rescan_for_plan(self):
        self.after_scan = "plan"
        self.start_scan()

    def preflight(self):
        """[(ok, text)] for the plan screen; Start needs them all."""
        cal = self.calib() or {}
        scan = self.scan or {}
        kk = " / ".join(sc.binding_label(b) for b in self.s["kill_keys"])
        out = [(self.ready["stash"][0], "Stash open, grid locked" if self.ready["stash"][0]
                else self.ready["stash"][1]),
               (bool(scan.get("moves") is not None) and self.ready["inv"][0],
                f"Inventory room to move things aside ({self.ready['inv'][1]})" if scan.get("moves") is not None
                else f"Can't plan it: {scan.get('stuck', 'no plan')}"),
               (bool(kk), f"Kill key set: {kk}" if kk else "Set a kill key first (⚙ Settings)"),
               (bool(cal.get("park_ref")), "Cursor check ready" if cal.get("park_ref")
                else "Press Back → Recalibrate once (it now remembers an empty cursor)")]
        return out

    # ---------------------------------------------------------------- C: the slim bar while it runs
    def build_bar(self):
        self.mode = "bar"
        self.clear()
        self.wrap.configure(padx=10, pady=8)
        b = self.bar = {}
        top = tk.Frame(self.wrap, bg=BG)
        top.pack(fill="x")
        b["count"] = tk.Label(top, text="Starting…", font=("Segoe UI Semibold", 12), fg=GOLD_HI, bg=BG)
        b["count"].pack(side="left")
        b["what"] = tk.Label(top, text="", font=FS, fg=TEXT, bg=BG)
        b["what"].pack(side="right")
        b["track"] = tk.Frame(self.wrap, bg=LINE, height=6, width=260)
        b["track"].pack(fill="x", pady=(5, 5))
        b["fill"] = tk.Frame(b["track"], bg=GOLD, height=6)
        b["fill"].place(x=0, y=0, relheight=1, relwidth=0)
        low = tk.Frame(self.wrap, bg=BG)
        low.pack(fill="x")
        b["eta"] = tk.Label(low, text="", font=FS, fg=MUTED, bg=BG)
        b["eta"].pack(side="left")
        kk = " / ".join(sc.binding_label(x) for x in self.s["kill_keys"])
        b["kill"] = tk.Label(low, text=f"Kill: {kk}", font=("Segoe UI Semibold", 9), fg=TEXT, bg=BG)
        b["kill"].pack(side="right")
        self.root.geometry("300x78")

    def update_bar(self, d):
        b = getattr(self, "bar", None)
        if self.mode != "bar" or not b:
            return
        if "note" in d:
            b["what"].configure(text=d["note"])
            return
        b["count"].configure(text=f"{d['done']} / {d['total']}")
        b["what"].configure(text=d.get("name", ""))
        b["fill"].place_configure(relwidth=min(1.0, d["done"] / max(d["total"], 1)))
        b["eta"].configure(text=f"about {fmt_secs(d['eta'])} left" if d.get("eta") is not None else "")

    def place_bar(self, xy):
        self.root.geometry("300x78+%d+%d" % xy)

    def bar_stopped(self, info):
        """Red bar with the reason, then the full window comes back."""
        why, move, extra = info
        self.stop_info = info
        b = getattr(self, "bar", None)
        if self.mode == "bar" and b:
            for k in ("count", "what", "eta", "kill"):
                b[k].configure(bg="#5a1f1a", fg="#ffd9d2")
            b["count"].configure(text="Stopped")
            b["what"].configure(text=why[:34])
            b["fill"].configure(bg=RED)
            for wdg in self.wrap.winfo_children():
                wdg.configure(bg="#5a1f1a")
            self.wrap.configure(bg="#5a1f1a")
            self.root.after(1600, self.leave_bar)
        else:
            self.leave_bar()

    def leave_bar(self):
        self.root.attributes("-topmost", self.s["topmost"])
        self.wrap.configure(bg=BG, padx=16, pady=14)
        self.build_main()

    # ---------------------------------------------------------------- done
    def build_done(self, info):
        self.root.attributes("-topmost", self.s["topmost"])
        self.wrap.configure(bg=BG, padx=16, pady=14)
        self.mode = "done"
        self.clear()
        self.root.geometry("")
        self.header("Tabs sorted" if len(info["sizes"]) > 1 else "Tab sorted", "", game_toggle=False)
        c = self.card(pady=(12, 0))
        row = tk.Frame(c, bg=CARD)
        row.pack(fill="x")
        tk.Label(row, text="✓", font=("Segoe UI Semibold", 16), fg=GREEN, bg=CARD).pack(side="left")
        tk.Label(row, text=f"{info['moves']} moves · {fmt_secs(info['secs'])}", font=FB, fg=TEXT, bg=CARD
                 ).pack(side="left", padx=(8, 0))
        tk.Label(c, text=info["note"], font=FS, fg=MUTED, bg=CARD, anchor="w", justify="left", wraplength=360
                 ).pack(fill="x", pady=(6, 0))
        self.done_grids = self.card()
        self.done_grids.pack_forget()
        btns = tk.Frame(self.wrap, bg=BG)
        btns.pack(fill="x", pady=(12, 0))
        self.button(btns, "Done", self.build_main, primary=True).pack(side="left")
        self.button(btns, "Show before / after", lambda: self.toggle_done_grids(info, btns)).pack(side="left", padx=(8, 0))

    def toggle_done_grids(self, info, btns):
        g = self.done_grids
        if g.winfo_ismapped():
            g.pack_forget()
            return
        for x in g.winfo_children():
            x.destroy()
        row = tk.Frame(g, bg=CARD)
        row.pack()
        self.two_grids(row, info["types"], info["items"], info["sizes"],
                       (("Before", info["before"]), ("After", info["after"])))
        g.pack(fill="x", pady=(10, 0), before=btns)

    # ---------------------------------------------------------------- picking the tabs of a set
    def open_picker(self, d):
        """Photograph the game's tab list, then let Dan click the tabs that belong together."""
        if self.busy:
            return
        if not self.calib() or not self.ready["poe"][0]:
            self.set_status("Open the game with your stash showing and press Calibrate first.", AMBER)
            return
        self.pick = {"id": d["id"] if d else "", "name": d["name"] if d else f"Tabs {len(self.sets()) + 1}",
                     "tabs": [dict(t) for t in d["tabs"]] if d else [], "rows": [], "shot": None, "msg": ""}
        self.look_at_tabs()

    def look_at_tabs(self):
        if self.busy:
            return
        if self.pick.get("var"):
            self.pick["name"] = self.pick["var"].get()
        self.busy = "pick"
        self.stop.clear()
        self.set_status("Looking at the tab list…", GOLD_HI)
        self.run_worker(self._look_at_tabs)

    def _look_at_tabs(self):
        try:
            cal = self.calib()
            if not self.bring_poe_front():
                raise Stopped("couldn't bring Path of Exile to the front")
            self.keep_clear_of_grid(cal, tabs=True)
            self.park_clean(cal)
            s = self.client[3] / sc.REF_H
            shot = self.tab_list(s)
            tops = st.row_tops(shot, s)
            ay = st.arrow_y(shot, s)
            if not tops or ay is None:
                raise Stopped("can't see the tab list - open your stash and the list to the right of it")
            k = min(range(len(tops)), key=lambda i: abs(tops[i] + st.ROW_H * s / 2 - ay))
            # the open tab is drawn lighter: open its neighbour for a moment to see how it normally looks
            nb = k + 1 if k + 1 < len(tops) else k - 1
            self.click_row(tops[nb], s)
            self.move_to_park(cal)
            time.sleep(0.5)
            other = self.tab_list(s)
            self.click_row(tops[k], s)
            self.move_to_park(cal)
            plain = st.with_rows_from(shot, other, tops[k], s)       # the list with no row highlighted
            rows = []
            for i, y in enumerate(tops):
                try:
                    rows.append((y, st.remember_tab(plain, tops, i, s)))
                except st.TabError:
                    continue
            self.ui.put(("tab_list", {"shot": plain, "rows": rows, "s": s}))
        except (Stopped, st.TabError) as e:
            self.ui.put(("tab_list", {"error": str(e)}))
        except Exception:
            log_error("tab list")
            self.ui.put(("tab_list", {"error": "something went wrong - see poe_stash_sorter_data\\errors.txt"}))
        self.ui.put(("done", None))

    def got_tab_list(self, d):
        if not self.pick:
            return
        self.pick["msg"] = d.get("error", "")
        if "shot" in d:
            self.pick.update(shot=d["shot"], rows=d["rows"], s=d["s"])
            # the same tabs again, freshly photographed, so the ticks show in the new picture
            for i, t in enumerate(self.pick["tabs"]):
                v = sorted(((st.pic_likeness(t, p), n) for n, (_, p) in enumerate(d["rows"])), reverse=True)
                if v and v[0][0] >= st.MATCH_MIN and (len(v) < 2 or v[1][0] <= v[0][0] - st.MATCH_GAP):
                    self.pick["tabs"][i] = d["rows"][v[0][1]][1]
        self.build_picker()

    def build_picker(self):
        self.mode = "pick"
        self.settings_open = False
        self.clear()
        self._pics = []
        self.root.geometry("")
        p, w = self.pick, self.wrap
        self.header("Choose tabs", "sorted together as one", game_toggle=False)
        body = tk.Frame(w, bg=BG)
        body.pack(fill="x", pady=(10, 0))
        if p["shot"] is not None:
            s = p["s"]
            x0, y0 = int(st.ROW_X[0] * s), p["shot"].oy
            im = p["shot"].crop(x0, y0, int((st.ROW_X[1] - st.ROW_X[0]) * s), p["shot"].h)
            img = tk.PhotoImage(data=base64.b64encode(png_bytes(im)))
            self._pics.append(img)
            cv = tk.Canvas(body, width=im.w + 34, height=im.h, bg=BG, highlightthickness=0, cursor="hand2")
            cv.pack(side="left", anchor="n")
            cv.create_image(34, 0, image=img, anchor="nw")
            for y, pic in p["rows"]:
                n = next((i + 1 for i, t in enumerate(p["tabs"]) if t["rgb"] == pic["rgb"]), 0)
                top, bot = y - y0, y - y0 + st.ROW_H * s
                if n:
                    cv.create_rectangle(35, top + 1, 34 + im.w - 1, bot - 1, outline=GOLD_HI, width=3)
                    cv.create_rectangle(4, top + 4, 28, bot - 4, fill=GOLD, outline="")
                    cv.create_text(16, (top + bot) / 2, text=str(n), font=FB, fill="#1a1610")
                else:
                    cv.create_rectangle(9, top + 8, 23, bot - 8, outline="#5c6068")
            cv.bind("<Button-1>", lambda e: self.toggle_tab(e.y + y0))
        side = tk.Frame(body, bg=BG)
        side.pack(side="left", anchor="n", padx=(14, 0))
        tk.Label(side, text="Click the tabs to sort together,\nas if they were one big tab.", font=F, fg=TEXT, bg=BG,
                 justify="left", anchor="w").pack(fill="x")
        tk.Label(side, text="They're recognised by name, icon and\ncolour, so you can move them around\nin the list. Pick them "
                            "again after you\nrename or recolour one, or in a new\nleague.", font=FS, fg=MUTED, bg=BG,
                 justify="left", anchor="w").pack(fill="x", pady=(6, 0))
        tk.Label(side, text="Not in the picture? Scroll the list in the\ngame, then press Look again.", font=FS, fg=MUTED,
                 bg=BG, justify="left", anchor="w").pack(fill="x", pady=(6, 0))
        self.button(side, "Look again", self.look_at_tabs, small=True).pack(anchor="w", pady=(6, 0))
        tk.Label(side, text="Name", font=FS, fg=MUTED, bg=BG, anchor="w").pack(fill="x", pady=(16, 2))
        p["var"] = tk.StringVar(value=p["name"])
        tk.Entry(side, textvariable=p["var"], font=F, bg=CARD, fg=TEXT, insertbackground=TEXT, relief="flat", width=18,
                 highlightthickness=1, highlightbackground=LINE, highlightcolor=GOLD).pack(anchor="w", ipady=3)
        tk.Label(side, text="Chosen", font=FS, fg=MUTED, bg=BG, anchor="w").pack(fill="x", pady=(14, 2))
        if not p["tabs"]:
            tk.Label(side, text="none yet", font=FS, fg=MUTED, bg=BG, anchor="w").pack(fill="x")
        for i, t in enumerate(p["tabs"]):
            row = tk.Frame(side, bg=BG)
            row.pack(anchor="w", pady=(0, 4))
            tk.Label(row, image=self.pic_image(t), bg=GOLD, bd=1).pack(side="left")
            x = tk.Label(row, text="✕", font=FS, fg=MUTED, bg=BG, padx=6, cursor="hand2")
            x.pack(side="left")
            x.bind("<Button-1>", lambda e, n=i: self.drop_tab(n))
        if p["msg"]:
            tk.Label(side, text=p["msg"], font=FS, fg=RED, bg=BG, justify="left", anchor="w", wraplength=230
                     ).pack(fill="x", pady=(10, 0))
        btns = tk.Frame(side, bg=BG)
        btns.pack(anchor="w", pady=(18, 0))
        sv = self.button(btns, "Save", self.save_set, primary=True)
        sv.pack(side="left")
        self.enable(sv, bool(p["tabs"]))
        self.button(btns, "Cancel", self.leave_picker).pack(side="left", padx=(8, 0))
        if p["id"]:
            self.button(side, "Delete this set", self.delete_set, small=True).pack(anchor="w", pady=(12, 0))
        self.status = tk.Label(side, text="", font=FS, fg=MUTED, bg=BG, anchor="w")
        self.status.pack(fill="x", pady=(8, 0))

    def toggle_tab(self, y):
        p = self.pick
        if self.busy or not p:
            return
        hit = next((pic for t, pic in p["rows"] if t <= y < t + st.ROW_H * p["s"]), None)
        if not hit:
            return
        p["name"], p["msg"] = p["var"].get(), ""
        at = next((i for i, t in enumerate(p["tabs"]) if t["rgb"] == hit["rgb"]), None)
        if at is not None:
            del p["tabs"][at]
        elif len(p["tabs"]) >= st.MAX_TABS:
            p["msg"] = f"{st.MAX_TABS} tabs at most"
        else:
            p["tabs"].append(hit)
        self.build_picker()

    def drop_tab(self, n):
        self.pick["name"] = self.pick["var"].get()
        del self.pick["tabs"][n]
        self.build_picker()

    def save_set(self):
        p = self.pick
        d = {"id": p["id"] or f"{time.time():.0f}", "name": p["var"].get().strip()[:16] or "Tabs", "game": self.s["game"],
             "tabs": p["tabs"]}
        old = [x["id"] for x in self.s["sets"]]
        if d["id"] in old:
            self.s["sets"][old.index(d["id"])] = d
        else:
            self.s["sets"].append(d)
        self.s["active"] = d["id"]
        self.scan = None
        self.save()
        self.leave_picker()

    def delete_set(self):
        self.s["sets"] = [x for x in self.s["sets"] if x["id"] != self.pick["id"]]
        self.s["active"] = ""
        self.scan = None
        self.save()
        self.leave_picker()

    def leave_picker(self):
        if self.busy:
            return
        self.pick = None
        self.build_main()

    # ---------------------------------------------------------------- settings page
    def build_settings(self):
        if self.busy:
            return
        self.settings_open = True
        self.mode = "settings"
        self.clear()
        w = self.wrap
        head = tk.Frame(w, bg=BG)
        head.pack(fill="x")
        tk.Label(head, text="Settings", font=FBIG, fg=TEXT, bg=BG).pack(side="left")
        self.button(head, "Done", self.close_settings, primary=True).pack(side="right")

        self.key_boxes = {}
        for which, title, sub in (("sort_keys", "Sort", "scan + sort the tab"),
                                  ("kill_keys", "Kill", "stops at once")):
            row = tk.Frame(w, bg=BG)
            row.pack(fill="x", pady=(12, 0))
            left = tk.Frame(row, bg=BG)
            left.pack(side="left", anchor="n")
            tk.Label(left, text=title, font=F, fg=TEXT, bg=BG, anchor="w", width=10).pack(anchor="w")
            tk.Label(left, text=sub, font=FS, fg=MUTED, bg=BG, anchor="w").pack(anchor="w")
            box = tk.Frame(row, bg=BG)
            box.pack(side="left", fill="x", expand=True, anchor="n")
            self.key_boxes[which] = box
        self.render_keys()

        tk.Frame(w, bg=LINE, height=1).pack(fill="x", pady=(14, 8))
        th = tk.Frame(w, bg=BG)
        th.pack(fill="x")
        tk.Label(th, text=f"Search terms ({'PoE 2' if self.s['game'] == 'poe2' else 'PoE 1'})", font=FB,
                 fg=TEXT, bg=BG).pack(side="left")
        self.button(th, "Starter list", self.reset_terms, small=True).pack(side="right")
        tk.Label(w, text="Typed into the stash search, top to bottom; first match wins. \"item class: …\" "
                         "matches the item's class exactly. Quoted regex works, but not ^ or $.", font=FS, fg=MUTED, bg=BG,
                 anchor="w", justify="left", wraplength=380).pack(fill="x", pady=(2, 6))
        self.term_vars = []
        box = tk.Frame(w, bg=BG)
        box.pack(fill="x")
        for t in sc.term_list(self.s):
            row = tk.Frame(box, bg=BG)
            row.pack(fill="x", pady=1)
            tk.Label(row, text="■", font=FS, fg=t.colour, bg=BG).pack(side="left")
            tk.Label(row, text=t.name, font=FS, fg=TEXT, bg=BG, width=15, anchor="w").pack(side="left")
            v = tk.StringVar(value=t.term)
            tk.Entry(row, textvariable=v, font=("Consolas", 9), bg=CARD, fg=TEXT, insertbackground=TEXT,
                     relief="flat", highlightthickness=1, highlightbackground=LINE, highlightcolor=GOLD
                     ).pack(side="left", fill="x", expand=True, ipady=2)
            self.term_vars.append((t, v))

        tk.Frame(w, bg=LINE, height=1).pack(fill="x", pady=(12, 8))
        row = tk.Frame(w, bg=BG)
        row.pack(fill="x")
        tk.Label(row, text="Wait after each search", font=FS, fg=TEXT, bg=BG).pack(side="left")
        self.settle_btn = self.button(row, f"{self.s['settle_ms']} ms", self.cycle_settle, small=True)
        self.settle_btn.pack(side="left", padx=(8, 0))
        tk.Label(row, text="Pause between clicks", font=FS, fg=TEXT, bg=BG).pack(side="left", padx=(16, 0))
        self.speed_btn = self.button(row, f"{self.s['move_ms']} ms", self.cycle_speed, small=True)
        self.speed_btn.pack(side="left", padx=(8, 0))
        v = tk.BooleanVar(value=self.s["topmost"])

        def top_changed():
            self.s["topmost"] = bool(v.get())
            self.root.attributes("-topmost", self.s["topmost"])
            self.save()
        tk.Checkbutton(w, text="Keep this window on top", variable=v, command=top_changed, font=FS, fg=TEXT,
                       bg=BG, selectcolor=CARD, activebackground=BG, activeforeground=TEXT, anchor="w",
                       highlightthickness=0, bd=0).pack(fill="x", pady=(8, 0))
        lv = tk.BooleanVar(value=self.s.get("levels", True))

        def lv_changed():
            self.s["levels"] = bool(lv.get())
            self.save()
        tk.Checkbutton(w, text="Order each type by item level, high to low (8 more searches per scan)",
                       variable=lv, command=lv_changed, font=FS, fg=TEXT, bg=BG, selectcolor=CARD,
                       activebackground=BG, activeforeground=TEXT, anchor="w", highlightthickness=0,
                       bd=0).pack(fill="x", pady=(4, 0))
        o = tk.Label(w, text="Open the data folder", font=FS, fg=GOLD_HI, bg=BG, cursor="hand2", anchor="w")
        o.pack(fill="x", pady=(8, 0))
        o.bind("<Button-1>", lambda e: (DATA.mkdir(exist_ok=True), os.startfile(DATA)))

    def render_keys(self):
        for which, box in self.key_boxes.items():
            for x in box.winfo_children():
                x.destroy()
            if not self.s[which] and self.capturing != which:
                tk.Label(box, text="not set", font=FS, fg=MUTED, bg=BG).pack(anchor="w", pady=(0, 4))
            for i, b in enumerate(self.s[which]):
                chip = tk.Frame(box, bg=GOLD_BG)
                chip.pack(anchor="w", pady=(0, 4))
                tk.Label(chip, text=sc.binding_label(b), font=FB, fg=GOLD_HI, bg=GOLD_BG, padx=10, pady=2).pack(side="left")
                x = tk.Label(chip, text="✕", font=FS, fg=MUTED, bg=GOLD_BG, padx=8, cursor="hand2")
                x.pack(side="left")
                x.bind("<Button-1>", lambda e, w=which, n=i: self.remove_key(w, n))
            if self.capturing == which:
                tk.Label(box, text="press a key or mouse button…", font=FB, fg=TEXT, bg=RAISED, padx=10, pady=2
                         ).pack(anchor="w", pady=(0, 4))
                self.button(box, "Cancel", lambda w=which: self.change_key(w), small=True).pack(anchor="w")
            elif len(self.s[which]) < sc.MAX_KEYS:
                self.button(box, "+ Add a key", lambda w=which: self.change_key(w), small=True).pack(anchor="w")

    def remove_key(self, which, n):
        if self.capturing:
            return
        self.s[which] = [b for i, b in enumerate(self.s[which]) if i != n]
        self.save()
        self.render_keys()

    def change_key(self, which):
        if self.capturing == which:
            self.capturing = ""
        elif not self.capturing:
            self.capturing = which
        self.render_keys()

    def key_chosen(self, b):
        which, self.capturing = self.capturing, ""
        if not which:
            return
        if b is not None:
            other = "kill_keys" if which == "sort_keys" else "sort_keys"
            new, why = sc.add_binding(self.s[which], b, self.s[other], "kill" if other == "kill_keys" else "sort")
            if why:
                self.set_status(f"Not added: {why}.", RED)
            else:
                self.s[which] = new
                self.save()
        if self.settings_open:
            self.render_keys()

    def cycle_settle(self):
        steps = [160, 200, 260, 350, 500, 800]
        cur = self.s["settle_ms"]
        self.s["settle_ms"] = next((x for x in steps if x > cur), steps[0])
        self.settle_btn.configure(text=f"{self.s['settle_ms']} ms")
        self.save()

    def cycle_speed(self):
        steps = [40, 60, 90, 130, 200, 300]
        cur = self.s["move_ms"]
        self.s["move_ms"] = next((x for x in steps if x > cur), steps[0])
        self.speed_btn.configure(text=f"{self.s['move_ms']} ms")
        self.save()

    def reset_terms(self):
        self.s["types"][self.s["game"]] = None
        self.save()
        self.build_settings()

    def close_settings(self):
        if getattr(self, "term_vars", None):
            new = []
            for t, v in self.term_vars:
                d = dict(t.__dict__)
                d["term"] = v.get().strip() or t.term
                new.append(d)
            starter = sc.default_types(self.s["game"])
            self.s["types"][self.s["game"]] = None if new == starter else new
        self.capturing = ""
        self.save()
        self.build_main()

    # ---------------------------------------------------------------- state
    def save(self):
        save_json(SETTINGS, self.s)

    def set_game(self, g):
        if self.busy or g == self.s["game"]:
            return
        self.s["game"] = g
        self.s["active"] = ""
        self.scan = None
        self.save()
        self.build_main()

    def set_view(self, v):
        self.view = v
        self.render()

    def set_status(self, text, colour=MUTED):
        st = getattr(self, "status", None)
        if st is not None and st.winfo_exists():          # the main and plan screens have a status line
            st.configure(text=text, fg=colour)

    def poe_in_front(self) -> bool:
        return foreground_pid() in self.pids

    def calib(self):
        if not self.client:
            return None
        return self.s["calib"].get(f"{self.client[2]}x{self.client[3]}")

    def kill(self, why):
        if self.busy:
            self.stop.set()

    def render(self):
        if self.mode == "plan":
            if not getattr(self, "pre_rows", None) or not self.pre_rows.winfo_exists():
                return
            checks = self.preflight()
            sig = repr(checks) + self.busy
            if sig != getattr(self, "_pre_sig", None):
                self._pre_sig = sig
                for x in self.pre_rows.winfo_children():
                    x.destroy()
                for ok, text in checks:
                    tk.Label(self.pre_rows, text=("✓ " if ok else "✗ ") + text, font=FS, fg=GREEN if ok else RED,
                             bg=CARD, anchor="w", justify="left", wraplength=360).pack(fill="x")
                left = (self.scan or {}).get("left") or []
                unk = [it for it in (self.scan or {}).get("items", []) if not it.type]
                if unk:
                    tk.Label(self.pre_rows, text=f"{len(unk)} not recognised - they go last, together", font=FS,
                             fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
                split = (self.scan or {}).get("split") or []
                if split:
                    nm = {t.key: t.name for t in self.scan["types"]}
                    tk.Label(self.pre_rows, text="Too full to keep every type whole - split over two tabs: "
                             + ", ".join(nm.get(k, "not recognised") for k in split)
                             + ". Add another tab to the set to avoid that.", font=FS, fg=AMBER, bg=CARD, anchor="w",
                             justify="left", wraplength=360).pack(fill="x")
                if left:
                    tk.Label(self.pre_rows, text=f"{len(left)} don't fit the new layout - they stay where they are",
                             font=FS, fg=AMBER, bg=CARD, anchor="w").pack(fill="x")
                self.enable(self.start_btn, all(ok for ok, _ in checks) and not self.busy)
            return
        if self.mode != "main":
            return
        for key, (mark, sub) in self.check_rows.items():
            ok, text = self.ready[key]
            mark.configure(text="✓" if ok else "✗", fg=GREEN if ok else RED)
            sub.configure(text=text)
        self.cal_btn.configure(text="Recalibrate" if self.calib() else "Calibrate")
        can = not self.busy and self.s["game"] == "poe2" and self.ready["poe"][0] and bool(self.calib())
        self.enable(self.scan_btn, can)
        self.enable(self.sort_btn, can)
        self.enable(self.cal_btn, not self.busy and self.ready["poe"][0] and self.s["game"] == "poe2")
        kk = " / ".join(sc.binding_label(b) for b in self.s["kill_keys"])
        self.kill_lbl.configure(text=f"Kill key: {kk}" if kk else "Kill key: not set - set one in Settings (⚙)",
                                fg=GOLD_HI if kk else AMBER)
        key = (id(self.scan), self.view, self.s["fill"])
        if key != getattr(self, "_drawn", None):          # redraw only when the scan, view or fill changes
            self._drawn = key
            self.draw_preview()

    def draw_preview(self):
        for box in (self.view_box, self.fill_box, self.legend):
            for x in box.winfo_children():
                x.destroy()
        self.segmented(self.view_box, [("now", "Now"), ("after", "After sort")], self.view, self.set_view).pack()
        self.fill_toggle(self.fill_box).pack(anchor="w")
        cv = self.canvas
        sc_ = self.scan
        if not sc_:
            cv.delete("all")
            cv.configure(height=360, bg="#101216")
            what = "the open tab" if not self.active() else "these tabs"
            cv.create_text(180, 180, text=f"Press Scan to read {what}.\nNothing gets moved.",
                           fill=MUTED, font=F, justify="center")
            self.flags.configure(text="")
            self.pv_title.configure(text="Planned layout")
            return
        types = {t.key: t for t in sc_["types"]}
        items = sc_["items"]
        spots = ([sc_["plan"].get(id(it)) for it in items] if self.view == "after" else
                 [(it.tab, (it.c, it.r)) for it in items])
        n = len(sc_["sizes"])
        h = 360 if n not in (2, 3) else 176 if n == 2 else 115
        cv.configure(height=h, bg="#101216" if n == 1 else CARD)
        self.draw_tabs(cv, 360, h, items, spots, sc_["sizes"], types)
        self.pv_title.configure(text=("Planned layout" if self.view == "after" else "Tab now" if n == 1 else "Tabs now")
                                + f"  ·  {len(items)} items")
        for i, (name, colour, count) in enumerate(sc.scan_summary(items, sc_["types"])):
            cell = tk.Frame(self.legend, bg=CARD)
            cell.grid(row=i // 2, column=i % 2, sticky="w", padx=(0, 14))
            tk.Label(cell, text="■", font=FS, fg=colour, bg=CARD).pack(side="left")
            tk.Label(cell, text=f"{name}  {count}", font=FS, fg=TEXT, bg=CARD).pack(side="left", padx=(3, 0))
        notes = []
        twice = [it for it in items if it.also]
        unk = [it for it in items if not it.type]
        if twice:
            notes.append(f"{len(twice)} matched two types - first match used")
        if unk:
            notes.append(f"{len(unk)} not recognised by any term (grey)")
        if sc_["left"]:
            notes.append(f"{len(sc_['left'])} wouldn't fit the new layout - they'd stay put")
        self.flags.configure(text="\n".join(notes))

    def make_plan(self, scan, inv_busy=None):
        """Target layout (Columns/Rows) + the simulated moves and their numbers, stored on the scan."""
        busy = inv_busy or self.inv_busy or [[False] * 12 for _ in range(5)]
        scan["plan"], scan["left"], scan["split"] = {}, [], []       # plan: id(item) -> (tab, (c, r))
        try:
            if len(scan["sizes"]) > 1:
                scan["plan"], scan["split"] = st.plan_tabs(items := scan["items"], scan["types"], scan["sizes"], self.s["fill"])
            else:
                items, n = scan["items"], scan["sizes"][0]
                place, scan["left"] = sc.plan_layout(items, scan["types"], n, n, self.s["fill"])
                scan["plan"] = {k: (0, v) for k, v in place.items()}
            moves = self.planner_for(scan, busy).simulate()
            scan["moves"], scan["stuck"] = moves, ""
            nums = sc.plan_stats(moves, len(items), self.s.get("speed", 1.0))
            nums["items_moved"] = len({m.iid for m in moves if m.iid >= 0})
            if self.s.get("sec_per_move"):
                nums["seconds"] = round(len(moves) * self.s["sec_per_move"])
            scan["stats"] = nums
        except sc.Stuck as e:
            scan["moves"], scan["stats"], scan["stuck"] = None, None, str(e)

    @staticmethod
    def planner_for(scan, busy):
        items, sizes, plan = scan["items"], scan["sizes"], scan["plan"]
        targets = {i: plan[id(it)] for i, it in enumerate(items) if id(it) in plan}
        if len(sizes) > 1:
            return st.TabPlanner(items, targets, sizes, busy)
        return sc.Planner(items, {i: v[1] for i, v in targets.items()}, sizes[0], sizes[0], busy)

    # ---------------------------------------------------------------- the loop
    def pump(self):
        try:
            while True:
                what, arg = self.ui.get_nowait()
                try:
                    self.handle_msg(what, arg)
                except Exception:
                    log_error(f"ui message {what}")
                    if what == "done":
                        self.busy = ""
        except queue.Empty:
            pass
        self.root.after(100, self.pump)

    def run_worker(self, fn):
        def go():
            try:
                fn()
            except Exception:                            # anything a worker didn't catch: never stay 'busy'
                log_error(fn.__name__)
                if self.busy == "sort":
                    self.ui.put(("stopped", ("something went wrong - see poe_stash_sorter_data\\errors.txt", "", "")))
                self.ui.put(("done", None))
        self.worker = threading.Thread(target=go, daemon=True)
        self.worker.start()

    def handle_msg(self, what, arg):
        if what == "captured":
            self.key_chosen(arg)
        elif what == "status":
            self.set_status(*arg)
        elif what == "render":
            self.render()
        elif what == "hotkey_sort":
            if self.mode == "plan":
                self.start_sort()
            elif self.mode in ("main", "done"):
                self.open_plan()
        elif what == "move":
            self.root.geometry("+%d+%d" % arg)
        elif what == "bar":
            self.update_bar(arg)
        elif what == "bar_place":
            self.place_bar(arg)
        elif what == "stopped":
            self.bar_stopped(arg)
        elif what == "finished":
            self.build_done(arg)
        elif what == "tab_list":
            self.got_tab_list(arg)
        elif what == "scanned":
            if self.after_scan == "plan" and self.scan:
                self.after_scan = ""
                self.make_plan(self.scan)
                self.build_plan()
        elif what == "done":
            self.busy = ""
            self.after_scan = ""
            self._pre_sig = None
            self.render()

    def refresh(self):
        """Every 1.5 s: is PoE running, and (when it's in front) is the stash open / inventory free?"""
        try:
            w = getattr(self, "worker", None)
            if self.busy and (w is None or not w.is_alive()) and self.ui.empty():
                self.busy = ""                           # its worker is gone: don't stay greyed out
                self.after_scan = ""
                self.render()
            if not self.busy:
                self.poe = find_poe()
                self.pids = frozenset(self.poe)
                self.hwnd = poe_window(self.pids) if self.pids else 0
                if not self.hwnd:
                    self.client = None
                    self.ready["poe"] = (False, "Path of Exile isn't running")
                else:
                    self.client = client_rect(self.hwnd)
                    game = "PoE 2" if sc.game_of(next(iter(self.poe.values()), "")) == "poe2" else "PoE 1"
                    x, y, cw, ch = self.client
                    self.ready["poe"] = (True, f"{game}, {cw}×{ch}")
                    cal = self.calib()
                    if not cal:
                        self.ready["stash"] = (False, "Open your stash in the game, then press Calibrate")
                    elif self.poe_in_front():
                        self.check_live(cal)
                    elif not self.ready["stash"][0]:
                        self.ready["stash"] = (False, "Calibrated - switch to the game with the stash open")
                if not self.settings_open:
                    self.render()
        except Exception:
            log_error("refresh")
        self.root.after(1500, self.refresh)

    def check_live(self, cal):
        """Quick look at the game (only while it's in front): stash frame where we expect, inventory room."""
        x, y, cw, ch = self.client
        s = ch / sc.REF_H
        l, t, r, b = cal["frame"]
        shot = grab(x + int(l - 8), y + int(t - 8), int(r - l + 17), int(b - t + 17))
        shot.ox, shot.oy = shot.ox - x, shot.oy - y               # work in client coordinates
        fr = sc.find_stash_frame(shot, s)
        if fr and abs(fr[0] - l) <= 3 and abs(fr[1] - t) <= 3:
            self.ready["stash"] = (True, "Stash is open")
        else:
            self.ready["stash"] = (False, "Open your stash (the grid isn't where it was calibrated)")
        inv = sc.Grid.from_dict(cal["inv"])
        bx, by, bw, bh = inv.bbox()
        ishot = grab(x + bx, y + by, bw, bh)
        ishot.ox, ishot.oy = bx, by
        occ = sc.occupancy(ishot, inv)
        self.inv_busy = [[v != "empty" for v in row] for row in occ]
        free = sum(row.count("empty") for row in occ)
        need = self.largest()
        if need and not sc_free_spot(occ, *need):
            self.ready["inv"] = (False, f"{free} free cells, but no {need[0]}×{need[1]} space for the largest item")
        elif free == 0:
            self.ready["inv"] = (False, "Inventory is full")
        else:
            self.ready["inv"] = (True, f"{free} of 60 cells free" + (f" (fits a {need[0]}×{need[1]})" if need else ""))

    def largest(self):
        if not self.scan or not self.scan["items"]:
            return None
        it = max(self.scan["items"], key=lambda i: (i.area, i.h))
        return it.w, it.h

    # ---------------------------------------------------------------- talking to the game
    def bring_poe_front(self):
        if self.poe_in_front():
            return True
        if _u32.IsIconic(self.hwnd):
            _u32.ShowWindow(self.hwnd, 9)
        _u32.SetForegroundWindow(self.hwnd)
        for _ in range(20):
            time.sleep(0.05)
            if self.poe_in_front():
                time.sleep(0.25)                      # let it draw a frame
                return True
        return False

    def guard(self):
        """Called before every input we send: stop on kill key or if the game isn't in front."""
        if self.stop.is_set():
            raise Stopped("kill key")
        if not self.poe_in_front():
            self.stop.set()
            raise Stopped("Path of Exile lost focus")

    def grab_client(self, x, y, w, h) -> sc.Shot:
        cx, cy = self.client[0], self.client[1]
        shot = grab(cx + x, cy + y, w, h)
        shot.ox, shot.oy = x, y
        return shot

    def keep_clear_of_grid(self, cal, tabs=False):
        """Our window must not cover the stash or inventory in screenshots: park it in the gap between.
        (Runs on the worker thread, so it reads our window with Win32 and asks the Tk thread to move it.)"""
        try:
            r = wintypes.RECT()
            _u32.GetWindowRect(self.my_hwnd, ctypes.byref(r))
            wx, wy, ww, wh = r.left, r.top, r.right - r.left, r.bottom - r.top
            cx, cy, cw, ch = self.client
            l, t, rr, b = cal["frame"]
            ib = sc.Grid.from_dict(cal["inv"]).bbox()
            stash_box = (cx + l - 10, cy + t - 10, cx + rr + 10, cy + b + 10)
            inv_box = (cx + ib[0] - 10, cy + ib[1] - 10, cx + ib[0] + ib[2] + 10, cy + ib[1] + ib[3] + 10)

            def hits(box):
                return not (wx + ww < box[0] or wx > box[2] or wy + wh < box[1] or wy > box[3])
            pb = st.panel_box(ch / sc.REF_H)                 # the tab list, when we need to see and click it
            tab_box = (cx + pb[0], cy + pb[1], cx + pb[0] + pb[2] + 50, cy + pb[1] + pb[3])
            if hits(stash_box) or hits(inv_box) or (tabs and hits(tab_box)):
                gap_l, gap_r = tab_box[2] if tabs else stash_box[2], inv_box[0]
                nx = int(gap_l + max(0, (gap_r - gap_l - ww) / 2))
                self.ui.put(("move", (nx, int(cy + 60))))
                time.sleep(0.35)
        except Exception:
            log_error("keep clear")

    def calibrate(self):
        if self.busy or not self.hwnd:
            return
        self.busy = "calibrate"
        self.stop.clear()
        self.render()
        self.run_worker(self._calibrate)

    def _calibrate(self):
        try:
            self.ui.put(("status", ("Calibrating - switching to the game…", GOLD_HI)))
            if not self.bring_poe_front():
                raise Stopped("couldn't bring Path of Exile to the front")
            x, y, cw, ch = self.client = client_rect(self.hwnd)
            s = ch / sc.REF_H
            lay = sc.default_layout(cw, ch)
            self.keep_clear_of_grid({"frame": [lay["stash"]["x0"] - 3 * s, lay["stash"]["y0"] - 3 * s,
                                               lay["stash"]["x0"] + lay["stash"]["size"] + 3 * s,
                                               lay["stash"]["y0"] + lay["stash"]["size"] + 3 * s],
                                     "inv": lay["inv"]})
            shot = self.grab_client(0, 0, min(cw, int(1000 * s) + 40), min(ch, int(1100 * s)))
            fr = sc.find_stash_frame(shot, s)
            if not fr:
                raise Stopped("couldn't find the stash grid - open your stash (a normal or quad tab) and try again")
            quad = sc.looks_quad(shot, fr)
            g = sc.stash_grid(fr, quad)
            inv = sc.Grid.from_dict(lay["inv"])
            ib = inv.bbox()
            ishot = self.grab_client(*ib)
            iocc = sc.occupancy(ishot, inv)
            odd = sum(row.count("other") for row in iocc)
            if odd > 20:
                raise Stopped("found the stash, but the inventory doesn't look right - open it (I) and try again")
            self.guard()
            move_mouse(x + lay["park"][0], y + lay["park"][1])
            time.sleep(0.3)
            pb = (int(lay["park"][0] - 24 * s), int(lay["park"][1] - 14 * s), int(48 * s), int(28 * s))
            cal = {"frame": list(fr), "inv": lay["inv"], "search": lay["search"], "park": lay["park"],
                   "cell": round(g.cell, 2), "when": time.strftime("%Y-%m-%d %H:%M"),
                   "park_ref": {"box": list(pb), "px": sc.patch_sample(self.grab_client(*pb))}}
            self.s["calib"][f"{cw}x{ch}"] = cal
            self.save()
            try:
                write_png(LAST / "calibration_stash.png", shot.crop(*g.bbox()))
                write_png(LAST / "calibration_inventory.png", ishot)
            except Exception:
                log_error("calibration pictures")
            self.ready["stash"] = (True, f"Locked on: {'quad 24×24' if quad else 'normal 12×12'} tab, "
                                         f"{g.cell:.0f} px cells; inventory 12×5")
            free = sum(row.count("empty") for row in iocc)
            self.ready["inv"] = (free > 0, f"{free} of 60 cells free")
            self.ui.put(("status", ("Calibrated. Saved for this window size - you won't need to do it again.", GREEN)))
        except Stopped as e:
            self.ui.put(("status", (f"Calibration stopped: {e}.", RED)))
        except Exception:
            log_error("calibrate")
            self.ui.put(("status", ("Calibration failed - see poe_stash_sorter_data\\errors.txt", RED)))
        self.ui.put(("done", None))

    # ---------------------------------------------------------------- opening tabs from the list
    def move_to_park(self, cal):
        self.guard()
        move_mouse(self.client[0] + cal["park"][0], self.client[1] + cal["park"][1])
        time.sleep(0.15)

    def park_clean(self, cal):
        """Rest the mouse on the Stash title; refuse to go on if an item is on the cursor."""
        self.move_to_park(cal)
        if not self.cursor_clean(cal):
            time.sleep(0.35)                             # a popup may still be fading
            if not self.cursor_clean(cal):
                raise Stopped("something is on the cursor - put it down first")

    def tab_list(self, s):
        return self.grab_client(*st.panel_box(s))

    def click_row(self, top, s):
        """Open the tab on that row. Only ever called with an empty cursor (park_clean)."""
        x, y = st.row_centre(top, s)
        if not st.in_rows(x, y, s):
            raise Stopped("refused a click outside the tab list")
        self.guard()
        click(self.client[0] + x, self.client[1] + y)

    def find_row(self, cal, pic, s):
        """Row top y of a tab, scrolling the list if needed."""
        shot = self.tab_list(s)
        y = st.find_tab(shot, pic, s)
        if y is not None:
            return y
        ay, tops = st.arrow_y(shot, s), st.row_tops(shot, s)
        if ay is not None and len(tops) > 1:             # maybe it's the open tab, which is drawn lighter: open another
            k = min(range(len(tops)), key=lambda i: abs(tops[i] + st.ROW_H * s / 2 - ay))
            self.click_row(tops[k + 1 if k + 1 < len(tops) else k - 1], s)
            self.move_to_park(cal)
            time.sleep(0.35)
            y = st.find_tab(self.tab_list(s), pic, s)
            if y is not None:
                return y
        pb = st.panel_box(s)
        mid = (self.client[0] + int(sum(st.ROW_X) / 2 * s), self.client[1] + pb[1] + pb[3] // 2)

        def scroll(n):
            self.guard()
            wheel(*mid, n)
            self.move_to_park(cal)
            time.sleep(0.1)
            return self.tab_list(s)
        last = self.tab_list(s)
        for way in (6, -3):                              # to the top, then down a bit at a time
            for _ in range(40):
                now = scroll(way)
                y = st.find_tab(now, pic, s)
                if y is not None:
                    return y
                if sc.patch_diff(now, sc.patch_sample(last, 6), 6) < 1.5:
                    break
                last = now
        raise Stopped("couldn't find one of the tabs in the list - press Edit and pick the tabs again")

    def open_tab(self, cal, tab_set, k, board=None):
        """Open tab k of the set and make sure it's really open: the arrow must sit next to its row and, with
        `board`, the tab must show what we expect in it. Never called with an item on the cursor."""
        s = self.client[3] / sc.REF_H
        self.seen = {}
        self.park_clean(cal)
        try:
            for go in range(2):
                y = self.find_row(cal, tab_set["tabs"][k], s)
                self.click_row(y, s)
                self.move_to_park(cal)
                end = time.time() + 3
                while time.time() < end:
                    self.guard()
                    ay = st.arrow_y(self.tab_list(s), s)
                    if ay is not None and abs(ay - (y + st.ROW_H * s / 2)) < st.ROW_H * s * 0.35:
                        return self.tab_settled(board)
                    time.sleep(0.05)
        except st.TabError as e:
            raise Stopped(str(e))
        raise Stopped("a tab didn't open")

    def tab_settled(self, board):
        """Wait until the newly opened tab has drawn its items."""
        if board is None:
            time.sleep(0.7)
            return
        g = board[1]
        end = time.time() + 4
        while True:
            occ = self.read_occ(g)
            off = sum((v != "empty") != (board[0].g[r][c] is not None) for r, row in enumerate(occ) for c, v in enumerate(row))
            if not off:
                return
            if time.time() > end:
                if off <= 2:                             # right tab, a cell or two hard to read
                    return
                raise Stopped(f"the tab that opened doesn't look like it should ({off} cells differ)")
            self.guard()
            time.sleep(0.05)

    # ---------------------------------------------------------------- scan (preview)
    def start_scan(self):
        if self.busy or not self.calib():
            return
        self.busy = "scan"
        self.stop.clear()
        self.render()
        self.run_worker(self._scan)

    def search(self, text, g, settle):
        """Type `text` into the stash search (Ctrl+F, select all, paste). Returns (screenshot, outlined rects)
        once two screenshots in a row agree."""
        if not clipboard_set(text):
            raise Stopped("couldn't use the clipboard")
        self.guard()
        press("ctrl", "f")
        time.sleep(0.03)
        self.guard()
        press("ctrl", "a")
        self.guard()
        press("ctrl", "v")
        time.sleep(settle)
        bx = g.bbox()
        prev = None
        for _ in range(4):                               # wait until two shots agree
            shot = self.grab_client(*bx)
            rects = sc.outlined_rects(shot, g)
            if rects == prev:
                break
            prev = rects
            time.sleep(0.08)
        return shot, prev

    def clear_search(self):
        self.guard()
        press("ctrl", "f")
        time.sleep(0.03)
        self.guard()
        press("ctrl", "a")
        self.guard()
        press("backspace")

    def _scan(self):
        saved_clip = None
        self.typed = False
        try:
            cal = self.calib()
            tab_set = self.active()
            saved_clip = clipboard_get()
            types = sc.term_list(self.s)
            self.ui.put(("status", ("Scanning - switching to the game…", GOLD_HI)))
            if not self.bring_poe_front():
                raise Stopped("couldn't bring Path of Exile to the front")
            self.keep_clear_of_grid(cal, tabs=bool(tab_set))
            self.move_to_park(cal)                           # no tooltips over the grid
            n = len(tab_set["tabs"]) if tab_set else 1
            got, pics, occs = [], {}, []
            for k in range(n):
                if tab_set:
                    self.ui.put(("status", (f"Opening tab {k + 1} of {n}…", GOLD_HI)))
                    self.open_tab(cal, tab_set, k)
                t = self.read_tab(cal, types, f"Tab {k + 1}/{n} · " if n > 1 else "", bool(tab_set))
                for it in t["items"]:
                    it.tab = k
                if any(t["occ"] == o and t["items"] for o in occs):
                    raise Stopped("two of the tabs show exactly the same items - pick the tabs again")
                got.append(t)
                occs.append(t["occ"])
                pics.update({(f"T{k + 1}_" if n > 1 else "") + name: p for name, p in t["pics"].items()})
            try:
                self.check_live(cal)                     # inventory room, for the plan
            except Exception:
                log_error("inventory look")
            items = [it for t in got for it in t["items"]]
            leveled = sum(t["leveled"] for t in got)
            scan = {"items": items, "types": types, "sizes": [t["grid"].cols for t in got],
                    "grids": [t["grid"] for t in got], "set": tab_set, "when": time.strftime("%H:%M:%S"), "t": time.time()}
            self.make_plan(scan)
            self.scan = scan
            self.save_last_scan(pics, occs)
            self.ui.put(("scanned", None))
            unk = sum(1 for it in items if not it.type)
            lv = (f", item levels read for {leveled}" if leveled else
                  " - couldn't read item levels" if self.s.get("levels", True) else "")
            self.ui.put(("status", (f"Scanned {len(items)} items{f' in {n} tabs' if n > 1 else ''} at {self.scan['when']}{lv}"
                                    + (f" - {unk} not recognised" if unk else "") + ". Nothing was moved.", GREEN)))
        except Stopped as e:
            self.ui.put(("status", (f"Scan stopped: {e}. Nothing was moved.", RED)))
            if self.typed and not self.stop.is_set():
                try:
                    self.clear_search()
                except Stopped:
                    pass
        except Exception:
            log_error("scan")
            self.ui.put(("status", ("Scan failed - see poe_stash_sorter_data\\errors.txt", RED)))
        finally:
            if saved_clip is not None:
                clipboard_set(saved_clip)
        self.ui.put(("done", None))

    def read_tab(self, cal, types, label="", just_opened=False) -> dict:
        """Read the tab that's open now: its grid, items, types and levels."""
        s = self.client[3] / sc.REF_H
        l, t, r, b = cal["frame"]
        area = self.grab_client(int(l - 8), int(t - 8), int(r - l + 17), int(b - t + 17))
        fr = sc.find_stash_frame(area, s)
        if not fr:
            raise Stopped("the stash isn't open" if not just_opened else
                          "one of the tabs isn't a normal or quad tab - only those can be sorted")
        quad = sc.looks_quad(area, fr)
        g = sc.stash_grid(fr, quad)
        settle = self.s["settle_ms"] / 1000

        # start from an empty search so the background read is clean
        self.ui.put(("status", (label + "Clearing the search…", GOLD_HI)))
        self.clear_search()
        self.typed = True
        time.sleep(settle)
        base = self.grab_client(*g.bbox())
        occ = sc.occupancy(base, g)
        if just_opened and all(v == "empty" for row in occ for v in row):
            time.sleep(1.5)                              # really empty, or still loading?
            base = self.grab_client(*g.bbox())
            occ = sc.occupancy(base, g)
        if sc.outlined_rects(base, g):
            raise Stopped("couldn't clear the stash search (Ctrl+F didn't reach it?)")
        pics = {"00_empty_search": base}
        if all(v == "empty" for row in occ for v in row):
            self.typed = False
            return {"items": [], "occ": occ, "grid": g, "pics": pics, "leveled": 0}

        matches, all_rects = [], []
        for i, ty in enumerate(types, 1):
            self.ui.put(("status", (f"{label}Searching {i}/{len(types)}: {ty.name}…", GOLD_HI)))
            shot, rects = self.search(ty.term, g, settle)
            matches.append((ty.key, rects))
            all_rects.extend(rects)
            pics[f"{i:02d}_{ty.key}"] = shot
            if i == 1 and not rects and not self.search_took(base, shot, g, occ):
                raise Stopped("the search box didn't respond to Ctrl+F")
        levels = []
        if self.s.get("levels", True):
            for k, (place, bit, term) in enumerate(sc.ILVL_TERMS, 1):
                self.ui.put(("status", (f"{label}Reading item levels {k}/{len(sc.ILVL_TERMS)}…", GOLD_HI)))
                shot, rects = self.search(term, g, settle)
                levels.append((place, bit, rects))
                pics[f"L{k}_{place}_{bit}"] = shot
        # footprints for anything no term outlined: a catch-all search
        owned = {(cc, rr) for (c, r, w, h) in all_rects for rr in range(r, r + h) for cc in range(c, c + w)}
        missing = [(c, r) for r in range(g.rows) for c in range(g.cols) if occ[r][c] != "empty" and (c, r) not in owned]
        if missing:
            self.ui.put(("status", (label + "Measuring the items no term caught…", GOLD_HI)))
            for k, term in enumerate(('"."', "e", "a", "o")):
                shot, rects = self.search(term, g, settle)
                pics[f"{len(types) + 1 + k:02d}_any_{sc.safe_name(term) or 'dot'}"] = shot
                matches.append(("", rects))
                for (c, r, w, h) in rects:
                    owned.update((cc, rr) for rr in range(r, r + h) for cc in range(c, c + w))
                missing = [p for p in missing if p not in owned]
                if not missing:
                    break
        self.ui.put(("status", (label + "Clearing the search…", GOLD_HI)))
        self.clear_search()
        self.typed = False
        items = sc.assemble(occ, matches)
        return {"items": items, "occ": occ, "grid": g, "pics": pics,
                "leveled": sc.apply_levels(items, levels) if levels else 0}

    @staticmethod
    def search_took(base, shot, g, occ) -> bool:
        """Did the search do anything? (items turn grey when they don't match)"""
        def colour(sh):
            tot = n = 0
            for r in range(g.rows):
                for c in range(g.cols):
                    if occ[r][c] == "empty":
                        continue
                    x, y = g.centre(c, r)
                    p = sh.px(x, y)
                    tot += max(p) - min(p)
                    n += 1
            return tot / max(n, 1)
        return colour(shot) < colour(base) * 0.75

    def save_last_scan(self, pics, occ):
        try:
            LAST.mkdir(parents=True, exist_ok=True)
            for old in list(LAST.glob("[0-9]*.png")) + list(LAST.glob("L[0-9]*.png")) + list(LAST.glob("T[0-9]*.png")):
                old.unlink()
            for name, shot in pics.items():
                write_png(LAST / f"{name}.png", shot)
            sc_ = self.scan
            save_json(LAST / "scan.json", {
                "when": time.strftime("%Y-%m-%d %H:%M:%S"), "grids": [g.to_dict() for g in sc_["grids"]],
                "set": (sc_["set"] or {}).get("id", ""),
                "items": [it.to_dict() | {"to": sc_["plan"].get(id(it))} for it in sc_["items"]],
                "types": [t.__dict__ for t in sc_["types"]], "occ": occ})
        except Exception:
            log_error("save scan")

    def load_last_scan(self):
        d = load_json(LAST / "scan.json", None)
        if not d or d.get("set", "") != (self.active() or {}).get("id", ""):
            return
        try:
            types = sc.types_from(d["types"])
            items = [sc.Item(x["c"], x["r"], x["w"], x["h"], x["type"], x.get("also", []), x.get("exact", True),
                             x.get("ilvl", 0), x.get("tab", 0)) for x in d["items"]]
            grids = [sc.Grid.from_dict(x) for x in d.get("grids") or [d["grid"]]]
            scan = {"items": items, "types": types, "sizes": [g.cols for g in grids], "grids": grids, "set": self.active(),
                    "when": d.get("when", ""), "t": 0}
            self.make_plan(scan)
            self.scan = scan
            self.set_status(f"Showing the last scan ({d.get('when', '')}).")
            self.render()
        except Exception:
            log_error("load last scan")

    # ---------------------------------------------------------------- sort (real moves)
    def start_sort(self):
        if self.busy or self.mode != "plan" or not self.scan or self.scan.get("moves") is None:
            return
        if not all(ok for ok, _ in self.preflight()):
            return
        self.busy = "sort"
        self.stop.clear()
        self.stop_info = None
        self.build_bar()
        self.root.attributes("-topmost", True)
        self.run_worker(self._sort)

    def read_occ(self, g) -> list:
        return sc.occupancy(self.grab_client(*g.bbox()), g)

    def cursor_clean(self, cal) -> bool:
        """With the mouse on the Stash title, does that spot look like it did at calibration (nothing held)?"""
        ref = cal.get("park_ref")
        if not ref:
            return True
        x, y, w, h = ref["box"]
        now = self.grab_client(x, y, w, h)
        return sc.patch_diff(now, ref["px"]) < 14

    def safe_point(self, x, y, boxes):
        """Refuse any click that isn't inside the stash or inventory grid (never drop an item on the floor)."""
        for (bx, by, bw, bh) in boxes:
            if bx + 2 <= x <= bx + bw - 3 and by + 2 <= y <= by + bh - 3:
                return
        raise Stopped("refused a click outside the stash and inventory grids")

    def place_bar_in_gap(self, cal):
        cx, cy, cw, ch = self.client
        l, t, r, b = cal["frame"]
        ib = sc.Grid.from_dict(cal["inv"]).bbox()
        gap_l, gap_r = cx + r + 12, cx + ib[0] - 12
        x = int(gap_l + max(0, (gap_r - gap_l - 300) / 2))
        y = int(cy + ib[1] - 110)
        self.ui.put(("bar_place", (x, y)))
        time.sleep(0.25)

    def _sort(self):
        cal = self.calib()
        scan = self.scan
        items, grids, tab_set = scan["items"], scan["grids"], scan["set"]
        many = len(grids) > 1
        inv = sc.Grid.from_dict(cal["inv"])
        names = {t.key: t.name for t in scan["types"]}
        name = lambda it: names.get(it.type, "Item") if it.type else "Item"
        before = [(it.tab, (it.c, it.r)) for it in items]
        wait = self.s["move_ms"] / 1000
        t0 = time.time()
        done, cur, holding, retries = 0, "", False, 0
        planner = None
        self.seen = {}

        def boards_of(p):
            return p.boards if many else [p.stash]
        try:
            if not self.bring_poe_front():
                raise Stopped("couldn't bring Path of Exile to the front")
            self.place_bar_in_gap(cal)
            cx, cy = self.client[0], self.client[1]
            park = (cx + cal["park"][0], cy + cal["park"][1])
            self.guard()
            move_mouse(*park)
            time.sleep(0.15)
            if not self.cursor_clean(cal):
                raise Stopped("something is on the cursor - put it down first")
            iocc = self.read_occ(inv)
            planner = self.planner_for(scan, [[v != "empty" for v in row] for row in iocc])
            # every tab must still look like the scan (last one first, so tab 1 is open when the moves start)
            for k in reversed(range(len(grids))):
                if tab_set:
                    self.ui.put(("bar", {"note": f"checking tab {k + 1}…"}))
                    self.open_tab(cal, tab_set, k)
                occ, board = self.read_occ(grids[k]), boards_of(planner)[k]
                t_look = time.time()
                while not sc.reads_like(occ, board) and time.time() - t_look < (3 if tab_set else 0):
                    self.guard()
                    time.sleep(0.1)
                    occ = self.read_occ(grids[k])
                diff = sum((v != "empty") != (board.g[r][c] is not None) for r, row in enumerate(occ) for c, v in enumerate(row))
                if diff:
                    raise Stopped((f"tab {k + 1}" if many else "the tab")
                                  + f" changed since the scan ({diff} cells differ) - press Rescan")
            total = len(planner.simulate())
            per_move = []
            self.seen = {}

            while True:
                mv = planner.next_move()
                if mv is None:
                    break
                g = grids[planner.cur if many else 0]
                if mv.kind == "tab":
                    k = mv.dst[0]
                    cur = f"opening tab {k + 1}"
                    self.ui.put(("bar", {"note": cur + "…"}))
                    self.open_tab(cal, tab_set, k, (planner.boards[k], grids[k]))
                    planner.apply(mv)
                    done += 1
                    continue
                boxes = [(gr.x0, gr.y0, gr.cols * gr.cell, gr.rows * gr.cell) for gr in (g, inv)]   # the grids exactly
                it = items[mv.iid]
                where_to = "inventory" if mv.kind == "to_inv" else "stash"
                cur = sc.describe_move(mv, name(it)) + ("" if where_to == "stash" else " (inventory)")
                remaining = max(total - done, 1)
                eta = (sum(per_move[-20:]) / len(per_move[-20:]) * remaining) if per_move else None
                self.ui.put(("bar", {"done": done, "total": max(total, done + 1), "name": name(it), "eta": eta}))
                t_move = time.time()
                src_g = inv if mv.kind == "from_inv" else g
                dst_g = inv if mv.kind == "to_inv" else g
                src_pt = src_g.rect_centre(*mv.src, it.w, it.h)
                dx, dy = dst_g.rect_centre(*mv.dst, it.w, it.h)
                dst_pt = (dx + dst_g.cell * 0.25 if it.w % 2 == 0 else dx, dy + dst_g.cell * 0.25 if it.h % 2 == 0 else dy)
                self.safe_point(*src_pt, boxes)
                self.safe_point(*dst_pt, boxes)
                # the spot must really be empty before we pick anything up (no swaps, ever)
                docc = self.seen.pop(id(dst_g), None) or self.read_occ(dst_g)
                own = set(it_cells(mv.src, it)) if src_g is dst_g else set()
                need = [x for x in it_cells(mv.dst, it) if x not in own]
                t_look = time.time()                     # nothing is held yet, so it's safe to look again
                while any(docc[r][c] != "empty" for c, r in need):
                    if time.time() - t_look > 1.5:
                        self.save_stop_picture(dst_g)
                        raise Stopped("the spot it was going to isn't empty", cur)
                    self.guard()
                    time.sleep(0.05)
                    docc = self.read_occ(dst_g)
                self.guard()
                click(int(cx + src_pt[0]), int(cy + src_pt[1]))
                holding = True
                time.sleep(wait)
                self.guard()
                click(int(cx + dst_pt[0]), int(cy + dst_pt[1]))
                time.sleep(wait)
                self.guard()
                move_mouse(*park)
                expect = planner.copy()
                expect.apply(mv)
                boards = {id(g): expect.stash, id(inv): expect.inv}
                ok = self.wait_landed(src_g, dst_g, mv, it, boards)
                if ok:
                    holding = False
                else:
                    if not self.cursor_clean(cal):
                        raise Stopped("the item didn't land where planned", cur)
                    holding = False
                    retries += 1
                    if retries > 2:
                        raise Stopped("moves kept failing to check out", cur)
                    time.sleep(0.4)                      # maybe the game was slow: look again, then go on
                    if not self.wait_landed(src_g, dst_g, mv, it, boards, timeout=1.2):
                        raise Stopped("the item didn't land where planned", cur)
                planner.apply(mv)
                done += 1
                per_move.append(time.time() - t_move)
                if done % 15 == 0:
                    total = done + len(planner.simulate())
            self.ui.put(("bar", {"done": done, "total": max(done, 1), "name": "checking…", "eta": 0}))
            plan = scan["plan"]
            order = [planner.cur] + [k for k in range(len(grids)) if k != planner.cur] if many else [0]
            bad = 0
            for n, k in enumerate(order):                # one last look at every tab
                if n:
                    self.open_tab(cal, tab_set, k, (planner.boards[k], grids[k]))
                occ = self.read_occ(grids[k])
                bad += sum(1 for it in items if id(it) in plan and plan[id(it)][0] == k
                           and occ[plan[id(it)][1][1]][plan[id(it)][1][0]] == "empty")
            for it in items:
                if id(it) in plan:
                    it.tab, (it.c, it.r) = plan[id(it)]
            after = [(it.tab, (it.c, it.r)) for it in items]
            scan["t"] = 0                                # next Sort scans again
            self.make_plan(scan)
            note = ("Everything is where the plan put it." if not bad else
                    f"{bad} spots look empty at the end - press Scan to check.")
            if len(per_move) >= 10:
                self.s["sec_per_move"] = round(sum(per_move) / len(per_move), 3)
                self.save()
            if per_move:
                note += (f"\nAverage {sum(per_move) / len(per_move):.2f} s per move with a {self.s['move_ms']} ms"
                         " pause between clicks (Settings).")
            self.ui.put(("finished", {"moves": done, "secs": time.time() - t0, "note": note, "items": items,
                                      "before": before, "after": after, "types": scan["types"], "sizes": scan["sizes"]}))
        except Stopped as e:
            extra = ("An item may still be on your cursor - click it back into the stash." if holding else
                     f"{done} moves were made. Press Sort to scan again and carry on.")
            extra += self.parked_note(planner)
            self.after_stop(scan, done)
            self.ui.put(("stopped", (str(e), e.move or cur, extra)))
        except sc.Stuck as e:
            self.after_stop(scan, done)
            self.ui.put(("stopped", (str(e), cur, f"{done} moves were made." + self.parked_note(planner))))
        except Exception:
            log_error("sort")
            self.after_stop(scan, done)
            self.ui.put(("stopped", ("something went wrong - see poe_stash_sorter_data\\errors.txt", cur,
                                     "An item may still be on your cursor." if holding else "")))
        self.ui.put(("done", None))

    def after_stop(self, scan, done):
        if done:
            scan["t"] = 0                                # the tab changed: Sort rescans first

    def wait_landed(self, src_g, dst_g, mv, it, boards, timeout=0.9) -> bool:
        """Poll until the target cells are filled and the old cells (that aren't also target) are empty.
        `boards`: what each grid should look like after the move, by id(grid)."""
        dst, src = set(it_cells(mv.dst, it)), set(it_cells(mv.src, it))
        if src_g is dst_g:
            src -= dst

        def read():
            docc = self.read_occ(dst_g)
            socc = docc if src_g is dst_g else self.read_occ(src_g)
            return socc, docc, all(sc.reads_like(o, boards[id(x)]) for o, x in ((docc, dst_g), (socc, src_g)))
        ok, socc, docc = sc.watch_landed(read, src, dst, timeout, time.time, time.sleep)
        self.seen = {id(dst_g): docc, id(src_g): socc} if docc else {}     # a clear look is reused by the next move
        return ok

    def save_stop_picture(self, g):
        """Keep what the sorter saw when it stopped (last_scan, stopped.png), for finding out why."""
        try:
            LAST.mkdir(parents=True, exist_ok=True)
            write_png(LAST / "stopped.png", self.grab_client(*g.bbox()))
        except Exception:
            log_error("stop picture")

    @staticmethod
    def parked_note(planner) -> str:
        n = sum(1 for w in planner.where.values() if w[0] == "inv") if planner else 0
        if not n:
            return ""
        return (f"\n{n} stash item{'s are' if n != 1 else ' is'} still in your inventory - put "
                f"{'them' if n != 1 else 'it'} back in {'any of the tabs' if hasattr(planner, 'boards') else 'the tab'}"
                " before you sort again.")

    def close(self):
        self.stop.set()
        try:
            self.s["geom"] = "+%d+%d" % (self.root.winfo_x(), self.root.winfo_y())
            self.save()
            if self.hooks:
                self.hooks.stop()
        except Exception:
            pass
        self.root.destroy()


def sc_free_spot(occ, w, h) -> bool:
    rows, cols = len(occ), len(occ[0])
    for r in range(rows - h + 1):
        for c in range(cols - w + 1):
            if all(occ[rr][cc] == "empty" for rr in range(r, r + h) for cc in range(c, c + w)):
                return True
    return False


def selftest(out: str) -> None:
    """For the build: check the packed exe has what it needs (sends no input)."""
    res = {"ok": False}
    try:
        shot = grab(0, 0, 64, 64)
        res["grab"] = len(shot.buf) == 64 * 64 * 4
        res["icon"] = (RES / "sorter.ico").is_file()
        res["input_size"] = ctypes.sizeof(INPUT)
        res["poe"] = len(find_poe())
        g = sc.Grid(23, 169, 35, 24, 24)
        res["grid"] = g.span_x(1) == (58, 92)
        res["tabs"] = st.in_rows(989, 530, 1.0)
        res["ok"] = res["tabs"] and res["grab"] and res["icon"] and res["grid"] and res["input_size"] in (28, 40)
    except Exception:
        res["error"] = traceback.format_exc()
    Path(out).write_text(json.dumps(res), "utf-8")


def main():
    if "--selftest" in sys.argv:
        selftest(sys.argv[sys.argv.index("--selftest") + 1])
        return
    if IS_WIN:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DansWorkshop.PoEStashSorter")
        except Exception:
            pass
        _k32.CreateMutexW(None, False, "DansWorkshop.PoEStashSorter")
        if _k32.GetLastError() == 183:
            hwnd = _u32.FindWindowW(None, APP)
            if hwnd:
                _u32.ShowWindow(hwnd, 9)
                _u32.SetForegroundWindow(hwnd)
            return
    try:
        SorterApp().root.mainloop()
    except Exception:
        log_error("main")
        raise


if __name__ == "__main__":
    main()

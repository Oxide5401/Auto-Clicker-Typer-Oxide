#!/usr/bin/env python3
"""
AutoClicker Pro By Oxide
================
A robust, cross-platform auto-clicker and auto key-presser with a modern
CustomTkinter GUI.

Features
--------
- Mouse auto-clicking: left/right/middle button, single/double click,
  current cursor position or a fixed screen position (with a hover-to-pick
  tool).
- Keyboard auto-pressing: any key or character, with optional Ctrl / Alt /
  Shift / Win-Cmd modifiers.
- Precise interval control (hours / minutes / seconds / milliseconds) with
  an optional randomized range for more natural timing.
- Run until stopped, or for a fixed number of repetitions.
- Global hotkeys to start/stop each tool even when the window isn't
  focused, with graceful fallback if global hotkeys aren't available on
  the current system.
- Corner-of-screen failsafe: yank the mouse to any screen corner to kill
  everything instantly.
- Settings are saved automatically and reloaded on next launch; you can
  also export/import a settings file.

Dependencies: customtkinter, pynput  (see requirements.txt)
"""

import json
import os
import queue
import random
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk
from pynput.keyboard import Controller as KeyboardController
from pynput.keyboard import Key, KeyCode
from pynput.keyboard import Listener as KeyListener
from pynput.mouse import Button as MouseButton
from pynput.mouse import Controller as MouseController

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

APP_NAME = "AutoClicker Pro"
APP_VERSION = "1.0"
CONFIG_PATH = os.path.join(os.path.expanduser("~"), ".autoclicker_pro_config.json")

TAB_MOUSE = "\U0001F5B1  Mouse Clicker"
TAB_KEY = "\u2328  Key Presser"
TAB_SETTINGS = "\u2699  Settings"

COLOR_GREEN = "#22c55e"
COLOR_GREEN_HOVER = "#16a34a"
COLOR_RED = "#ef4444"
COLOR_RED_HOVER = "#dc2626"
COLOR_MUTED = "#6b7280"

DEFAULT_CONFIG = {
    "click": {
        "button": "Left",
        "click_type": "Single",
        "location_mode": "current",
        "x": 0,
        "y": 0,
        "hours": "0",
        "minutes": "0",
        "seconds": "0",
        "milliseconds": "100",
        "randomize": False,
        "random_min_ms": "50",
        "random_max_ms": "150",
        "repeat_mode": "infinite",
        "repeat_count": "100",
        "hotkey": "f6",
    },
    "press": {
        "key": "space",
        "modifiers": [],
        "hours": "0",
        "minutes": "0",
        "seconds": "0",
        "milliseconds": "200",
        "randomize": False,
        "random_min_ms": "100",
        "random_max_ms": "300",
        "repeat_mode": "infinite",
        "repeat_count": "100",
        "hotkey": "f7",
    },
    "appearance_mode": "dark",
    "failsafe": True,
}


def _build_special_keys():
    names = [
        "space", "enter", "tab", "esc", "backspace", "delete", "up", "down",
        "left", "right", "caps_lock", "page_up", "page_down", "home", "end",
        "insert", "menu", "num_lock", "scroll_lock", "pause", "print_screen",
    ]
    names += [f"f{i}" for i in range(1, 21)]
    result = {}
    for n in names:
        k = getattr(Key, n, None)
        if k is not None:
            result[n] = k
    return result


SPECIAL_KEYS = _build_special_keys()
MODIFIER_KEYS = {
    "ctrl": getattr(Key, "ctrl", None),
    "alt": getattr(Key, "alt", None),
    "shift": getattr(Key, "shift", None),
    "cmd": getattr(Key, "cmd", None),
}

# A single shared controller instance just for *reading* the cursor
# position (used by the location-picker and the corner failsafe).
_position_reader = MouseController()


# --------------------------------------------------------------------------
# Small stateless helpers
# --------------------------------------------------------------------------

def deep_update(base, updates):
    for k, v in updates.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            deep_update(base[k], v)
        else:
            base[k] = v
    return base


def load_config():
    data = json.loads(json.dumps(DEFAULT_CONFIG))
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r") as f:
                saved = json.load(f)
            deep_update(data, saved)
        except Exception:
            pass
    return data


def save_config_to(data, path):
    try:
        with open(path, "w") as f:
            json.dump(data, f, indent=2)
        return True
    except Exception:
        return False


def save_config(data):
    return save_config_to(data, CONFIG_PATH)


def format_elapsed(seconds):
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def parse_float(value, default=0.0, minimum=None):
    try:
        v = float(value)
    except (TypeError, ValueError):
        v = default
    if minimum is not None:
        v = max(minimum, v)
    return v


def parse_int(value, default=0, minimum=None):
    try:
        v = int(float(value))
    except (TypeError, ValueError):
        v = default
    if minimum is not None:
        v = max(minimum, v)
    return v


def key_event_to_string(key):
    """Normalize a pynput key event into a short, lowercase string id."""
    try:
        if isinstance(key, KeyCode):
            if key.char:
                return key.char.lower()
            vk = getattr(key, "vk", None)
            return f"vk{vk}" if vk is not None else "unknown"
        name = key.name
        for base in ("ctrl", "alt", "shift", "cmd"):
            if name in (f"{base}_l", f"{base}_r"):
                return base
        return name
    except Exception:
        return "unknown"


def resolve_key(key_str):
    """Turn a stored key string back into a pynput Key / KeyCode."""
    key_str = (key_str or "space").lower()
    if key_str in SPECIAL_KEYS:
        return SPECIAL_KEYS[key_str]
    if key_str in MODIFIER_KEYS and MODIFIER_KEYS[key_str] is not None:
        return MODIFIER_KEYS[key_str]
    if len(key_str) == 1:
        return KeyCode.from_char(key_str)
    return SPECIAL_KEYS.get("space", Key.space)


def _is_corner(pos, cfg):
    x, y = pos
    w = cfg.get("screen_w") or 1920
    h = cfg.get("screen_h") or 1080
    m = 6
    near_x_edge = x <= m or x >= w - m
    near_y_edge = y <= m or y >= h - m
    return near_x_edge and near_y_edge


class FailsafeTracker:
    """Detects a deliberate 'yank the mouse to a corner' gesture without
    false-triggering on where the cursor merely happens to already be, or
    on the automation's own cursor movement in fixed-position click mode.

    - Current-position mode: only trips on a transition into a corner, so
      starting (or clicking) at a corner on purpose is never mistaken for
      the panic gesture.
    - Fixed-position mode: the engine moves the cursor itself every tick,
      so a plain corner check would misfire whenever the target happens to
      be a corner. Instead this only trips when the observed position is a
      corner the automation did NOT just place it at - i.e. someone else
      moved it there.
    """

    def __init__(self, fixed_target=None):
        self.fixed_target = fixed_target
        self._was_in_corner = None

    def check(self, cfg):
        if not cfg.get("failsafe"):
            return False
        try:
            x, y = _position_reader.position
            pos = (int(x), int(y))
        except Exception:
            return False
        in_corner = _is_corner(pos, cfg)

        if self.fixed_target is not None:
            return in_corner and pos != self.fixed_target

        if self._was_in_corner is None:
            self._was_in_corner = in_corner
            return False
        triggered = in_corner and not self._was_in_corner
        self._was_in_corner = in_corner
        return triggered


def interval_seconds(cfg):
    base = (
        parse_float(cfg.get("hours"), 0) * 3600
        + parse_float(cfg.get("minutes"), 0) * 60
        + parse_float(cfg.get("seconds"), 0)
        + parse_float(cfg.get("milliseconds"), 0) / 1000
    )
    if cfg.get("randomize"):
        lo = parse_float(cfg.get("random_min_ms"), 0) / 1000
        hi = parse_float(cfg.get("random_max_ms"), 0) / 1000
        if hi < lo:
            lo, hi = hi, lo
        return max(0.0, random.uniform(lo, hi))
    return max(0.0, base)


# --------------------------------------------------------------------------
# Automation engines - each runs its loop in a background thread
# --------------------------------------------------------------------------

class BaseEngine:
    UI_UPDATE_INTERVAL = 0.05  # throttle GUI updates at very high click rates

    def __init__(self, status_callback):
        self._stop_event = threading.Event()
        self._thread = None
        self.running = False
        self._status_callback = status_callback

    def start(self, cfg):
        if self.running:
            return
        self._stop_event.clear()
        self.running = True
        self._thread = threading.Thread(target=self._run_safe, args=(dict(cfg),), daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        self.running = False

    def _run_safe(self, cfg):
        try:
            self._run(cfg)
        except Exception:
            pass
        finally:
            self.running = False

    def _sleep_interruptible(self, duration):
        end = time.time() + duration
        while True:
            if self._stop_event.is_set():
                return
            remaining = end - time.time()
            if remaining <= 0:
                return
            time.sleep(min(0.01, remaining))

    def _emit(self, count, start_time, running, force=False, last_emit=None):
        now = time.time()
        if not force and last_emit is not None and (now - last_emit) < self.UI_UPDATE_INTERVAL:
            return last_emit
        if self._status_callback:
            self._status_callback({"count": count, "elapsed": now - start_time, "running": running})
        return now

    def _run(self, cfg):
        raise NotImplementedError


class ClickEngine(BaseEngine):
    def __init__(self, status_callback):
        super().__init__(status_callback)
        self._mouse = MouseController()

    def _run(self, cfg):
        start_time = time.time()
        count = 0
        last_emit = None
        limit = parse_int(cfg.get("repeat_count"), 0, 0) if cfg.get("repeat_mode") == "fixed" else None
        button = {
            "Left": MouseButton.left,
            "Right": MouseButton.right,
            "Middle": MouseButton.middle,
        }.get(cfg.get("button", "Left"), MouseButton.left)
        clicks = 2 if cfg.get("click_type") == "Double" else 1
        fixed = cfg.get("location_mode") == "fixed"
        fx, fy = parse_int(cfg.get("x"), 0), parse_int(cfg.get("y"), 0)
        failsafe = FailsafeTracker(fixed_target=(fx, fy) if fixed else None)

        while not self._stop_event.is_set():
            if failsafe.check(cfg):
                break
            if fixed:
                try:
                    self._mouse.position = (fx, fy)
                except Exception:
                    pass
            try:
                self._mouse.click(button, clicks)
            except Exception:
                pass
            count += 1
            last_emit = self._emit(count, start_time, True, last_emit=last_emit)

            if limit is not None and count >= limit:
                break
            self._sleep_interruptible(interval_seconds(cfg))

        self._emit(count, start_time, False, force=True)


class KeyEngine(BaseEngine):
    def __init__(self, status_callback):
        super().__init__(status_callback)
        self._keyboard = KeyboardController()

    def _run(self, cfg):
        start_time = time.time()
        count = 0
        last_emit = None
        limit = parse_int(cfg.get("repeat_count"), 0, 0) if cfg.get("repeat_mode") == "fixed" else None
        key = resolve_key(cfg.get("key"))
        mods = []
        for m in cfg.get("modifiers", []):
            k = MODIFIER_KEYS.get(m)
            if k is not None:
                mods.append(k)
        failsafe = FailsafeTracker()

        while not self._stop_event.is_set():
            if failsafe.check(cfg):
                break
            try:
                for m in mods:
                    self._keyboard.press(m)
                self._keyboard.press(key)
                self._keyboard.release(key)
                for m in reversed(mods):
                    self._keyboard.release(m)
            except Exception:
                pass
            count += 1
            last_emit = self._emit(count, start_time, True, last_emit=last_emit)

            if limit is not None and count >= limit:
                break
            self._sleep_interruptible(interval_seconds(cfg))

        self._emit(count, start_time, False, force=True)


# --------------------------------------------------------------------------
# Global hotkey manager
# --------------------------------------------------------------------------

class HotkeyManager:
    """Owns one pynput keyboard Listener and dispatches to role callbacks."""

    def __init__(self):
        self._listener = None
        self._roles = {}
        self._lock = threading.Lock()

    def bind(self, role, key_str, callback):
        with self._lock:
            self._roles[role] = (key_str.lower() if key_str else None, callback)

    def start(self):
        self._listener = KeyListener(on_press=self._on_press)
        self._listener.start()

    def stop(self):
        if self._listener:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None

    def _on_press(self, key):
        name = key_event_to_string(key)
        with self._lock:
            roles = list(self._roles.values())
        for key_str, callback in roles:
            if key_str and key_str == name:
                try:
                    callback()
                except Exception:
                    pass


# --------------------------------------------------------------------------
# Main application window
# --------------------------------------------------------------------------

class AutoClickerApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.config_data = load_config()

        ctk.set_appearance_mode(self.config_data.get("appearance_mode", "dark"))
        ctk.set_default_color_theme("blue")

        self.title(APP_NAME)
        self.geometry("880x700")
        self.minsize(780, 580)

        # All cross-thread communication (engine status, hotkey presses,
        # key-capture results) flows through this queue. Nothing outside
        # the main thread ever touches a Tkinter/CTk widget directly -
        # background threads only ever call queue.put(), which is the one
        # thing that's genuinely safe to call from another thread. The
        # main thread drains it via _poll_events(), scheduled with
        # self.after(). This avoids a real deadlock: calling widget.after()
        # itself from a non-main thread is not reliably safe.
        self._event_queue = queue.Queue()

        self.click_engine = ClickEngine(lambda s: self._event_queue.put(("click_status", s)))
        self.press_engine = KeyEngine(lambda s: self._event_queue.put(("press_status", s)))
        self.hotkeys = HotkeyManager()
        self.global_hotkeys_active = False

        self._click_inputs = []
        self._press_inputs = []
        self._capturing_key = False
        self._recording_hotkey_role = None
        self._pick_countdown = 0
        self.captured_key = "space"

        self._build_ui()
        self._load_config_into_ui()
        self._register_hotkeys()
        self._poll_events()  # self-reschedules via after(); main thread only

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------ layout --

    def _build_ui(self):
        self._build_header()
        self._build_statusbar()  # pack bottom-docked bar BEFORE the
        # expanding tabview, so it reserves its strip first.

        self.tabview = ctk.CTkTabview(self, corner_radius=14)
        self.tabview.pack(fill="both", expand=True, padx=20, pady=(4, 8))
        self.tabview.add(TAB_MOUSE)
        self.tabview.add(TAB_KEY)
        self.tabview.add(TAB_SETTINGS)

        self._build_mouse_tab(self.tabview.tab(TAB_MOUSE))
        self._build_key_tab(self.tabview.tab(TAB_KEY))
        self._build_settings_tab(self.tabview.tab(TAB_SETTINGS))

    def _build_header(self):
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=24, pady=(18, 6))
        ctk.CTkLabel(
            header, text=APP_NAME, font=ctk.CTkFont(size=24, weight="bold"), anchor="w"
        ).pack(side="left")
        ctk.CTkLabel(
            header,
            text="   Fast, precise mouse & keyboard automation",
            font=ctk.CTkFont(size=13),
            text_color=COLOR_MUTED,
            anchor="w",
        ).pack(side="left", pady=(6, 0))

    def _build_statusbar(self):
        bar = ctk.CTkFrame(self, height=32, corner_radius=0, fg_color=("gray85", "gray17"))
        bar.pack(fill="x", side="bottom")
        self.status_var = tk.StringVar(value="Ready")
        ctk.CTkLabel(
            bar, textvariable=self.status_var, font=ctk.CTkFont(size=11), text_color=COLOR_MUTED
        ).pack(side="left", padx=14, pady=4)

    def _make_card(self, parent, title_text):
        card = ctk.CTkFrame(parent, corner_radius=12)
        card.pack(fill="x", padx=4, pady=(0, 14))
        ctk.CTkLabel(
            card, text=title_text, font=ctk.CTkFont(size=15, weight="bold"), anchor="w"
        ).pack(fill="x", padx=16, pady=(14, 8))
        body = ctk.CTkFrame(card, fg_color="transparent")
        body.pack(fill="x", padx=16, pady=(0, 16))
        return body

    def _labeled_entry(self, parent, label_text, width=72):
        wrap = ctk.CTkFrame(parent, fg_color="transparent")
        var = tk.StringVar()
        entry = ctk.CTkEntry(wrap, textvariable=var, width=width, justify="center")
        entry.pack()
        ctk.CTkLabel(
            wrap, text=label_text, font=ctk.CTkFont(size=11), text_color=COLOR_MUTED
        ).pack(pady=(2, 0))
        return wrap, entry, var

    # ------------------------------------------------------- Mouse tab ----

    def _build_mouse_tab(self, tab):
        scroll = ctk.CTkScrollableFrame(tab, fg_color="transparent")
        scroll.pack(fill="both", expand=True)
        inputs = self._click_inputs

        body = self._make_card(scroll, "\U0001F5B1  Click Settings")
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x")
        ctk.CTkLabel(row, text="Button", font=ctk.CTkFont(size=12)).pack(side="left", padx=(0, 8))
        self.click_button_seg = ctk.CTkSegmentedButton(row, values=["Left", "Right", "Middle"])
        self.click_button_seg.pack(side="left", padx=(0, 24))
        ctk.CTkLabel(row, text="Click Type", font=ctk.CTkFont(size=12)).pack(side="left", padx=(0, 8))
        self.click_type_seg = ctk.CTkSegmentedButton(row, values=["Single", "Double"])
        self.click_type_seg.pack(side="left")
        inputs += [self.click_button_seg, self.click_type_seg]

        body = self._make_card(scroll, "\U0001F3AF  Click Location")
        self.click_location_var = tk.StringVar(value="current")
        r1 = ctk.CTkRadioButton(
            body, text="Current cursor position", variable=self.click_location_var,
            value="current", command=self._on_location_mode_change,
        )
        r1.pack(anchor="w", pady=(0, 6))
        r2 = ctk.CTkFrame(body, fg_color="transparent")
        r2.pack(anchor="w", fill="x")
        rb2 = ctk.CTkRadioButton(
            r2, text="Fixed position:", variable=self.click_location_var,
            value="fixed", command=self._on_location_mode_change,
        )
        rb2.pack(side="left")
        self.x_var = tk.StringVar(value="0")
        self.y_var = tk.StringVar(value="0")
        ctk.CTkLabel(r2, text="X").pack(side="left", padx=(16, 4))
        self.x_entry = ctk.CTkEntry(r2, textvariable=self.x_var, width=70, justify="center")
        self.x_entry.pack(side="left")
        ctk.CTkLabel(r2, text="Y").pack(side="left", padx=(10, 4))
        self.y_entry = ctk.CTkEntry(r2, textvariable=self.y_var, width=70, justify="center")
        self.y_entry.pack(side="left")
        self.pick_btn = ctk.CTkButton(r2, text="Pick Location", width=120, command=self._start_pick_location)
        self.pick_btn.pack(side="left", padx=(16, 0))
        self.pick_status_label = ctk.CTkLabel(
            body, text="", font=ctk.CTkFont(size=11), text_color=COLOR_MUTED
        )
        self.pick_status_label.pack(anchor="w", pady=(6, 0))
        inputs += [r1, rb2, self.x_entry, self.y_entry, self.pick_btn]

        body = self._make_card(scroll, "\u23F1  Timing")
        trow = ctk.CTkFrame(body, fg_color="transparent")
        trow.pack(fill="x")
        h_wrap, self.click_h_entry, self.click_h_var = self._labeled_entry(trow, "Hours")
        h_wrap.pack(side="left", padx=(0, 14))
        m_wrap, self.click_m_entry, self.click_m_var = self._labeled_entry(trow, "Minutes")
        m_wrap.pack(side="left", padx=(0, 14))
        s_wrap, self.click_s_entry, self.click_s_var = self._labeled_entry(trow, "Seconds")
        s_wrap.pack(side="left", padx=(0, 14))
        ms_wrap, self.click_ms_entry, self.click_ms_var = self._labeled_entry(trow, "Milliseconds")
        ms_wrap.pack(side="left")

        self.click_randomize_var = tk.BooleanVar(value=False)
        rrow = ctk.CTkFrame(body, fg_color="transparent")
        rrow.pack(fill="x", pady=(14, 0))
        sw = ctk.CTkSwitch(
            rrow, text="Randomize interval", variable=self.click_randomize_var,
            command=self._on_click_randomize_toggle,
        )
        sw.pack(side="left")
        self.click_rand_frame = ctk.CTkFrame(body, fg_color="transparent")
        ctk.CTkLabel(self.click_rand_frame, text="Between").pack(side="left", padx=(0, 6))
        self.click_rmin_var = tk.StringVar(value="50")
        self.click_rmin_entry = ctk.CTkEntry(
            self.click_rand_frame, textvariable=self.click_rmin_var, width=70, justify="center"
        )
        self.click_rmin_entry.pack(side="left")
        ctk.CTkLabel(self.click_rand_frame, text="and").pack(side="left", padx=6)
        self.click_rmax_var = tk.StringVar(value="150")
        self.click_rmax_entry = ctk.CTkEntry(
            self.click_rand_frame, textvariable=self.click_rmax_var, width=70, justify="center"
        )
        self.click_rmax_entry.pack(side="left")
        ctk.CTkLabel(self.click_rand_frame, text="ms").pack(side="left", padx=(6, 0))
        inputs += [
            self.click_h_entry, self.click_m_entry, self.click_s_entry, self.click_ms_entry,
            sw, self.click_rmin_entry, self.click_rmax_entry,
        ]

        body = self._make_card(scroll, "\U0001F501  Repeat")
        self.click_repeat_var = tk.StringVar(value="infinite")
        rr1 = ctk.CTkRadioButton(
            body, text="Repeat until stopped", variable=self.click_repeat_var,
            value="infinite", command=self._on_click_repeat_change,
        )
        rr1.pack(anchor="w", pady=(0, 6))
        rr2row = ctk.CTkFrame(body, fg_color="transparent")
        rr2row.pack(anchor="w", fill="x")
        rr2 = ctk.CTkRadioButton(
            rr2row, text="Repeat", variable=self.click_repeat_var,
            value="fixed", command=self._on_click_repeat_change,
        )
        rr2.pack(side="left")
        self.click_count_var = tk.StringVar(value="100")
        self.click_count_entry = ctk.CTkEntry(rr2row, textvariable=self.click_count_var, width=80, justify="center")
        self.click_count_entry.pack(side="left", padx=10)
        ctk.CTkLabel(rr2row, text="times").pack(side="left")
        inputs += [rr1, rr2, self.click_count_entry]

        action = ctk.CTkFrame(scroll, corner_radius=12)
        action.pack(fill="x", padx=4, pady=(4, 20))
        inner = ctk.CTkFrame(action, fg_color="transparent")
        inner.pack(fill="x", padx=16, pady=16)
        self.click_toggle_btn = ctk.CTkButton(
            inner, text="\u25B6  Start", width=160, height=44,
            font=ctk.CTkFont(size=15, weight="bold"),
            fg_color=COLOR_GREEN, hover_color=COLOR_GREEN_HOVER,
            command=self.toggle_click,
        )
        self.click_toggle_btn.pack(side="left")
        stats = ctk.CTkFrame(inner, fg_color="transparent")
        stats.pack(side="left", padx=24)
        self.click_hotkey_btn = ctk.CTkButton(
            stats, text="Hotkey: F6", width=140, height=28, fg_color="transparent",
            border_width=1, text_color=("gray10", "gray90"),
            command=lambda: self._start_hotkey_capture("click"),
        )
        self.click_hotkey_btn.pack(anchor="w")
        self.click_stats_label = ctk.CTkLabel(
            stats, text="Clicks: 0   |   Elapsed: 00:00:00",
            font=ctk.CTkFont(size=12), text_color=COLOR_MUTED,
        )
        self.click_stats_label.pack(anchor="w", pady=(6, 0))

    # -------------------------------------------------------- Key tab -----

    def _build_key_tab(self, tab):
        scroll = ctk.CTkScrollableFrame(tab, fg_color="transparent")
        scroll.pack(fill="both", expand=True)
        inputs = self._press_inputs

        body = self._make_card(scroll, "\u2328  Key Settings")
        krow = ctk.CTkFrame(body, fg_color="transparent")
        krow.pack(fill="x")
        self.key_capture_label = ctk.CTkLabel(
            krow, text="Key: SPACE", font=ctk.CTkFont(size=14, weight="bold"), width=140, anchor="w"
        )
        self.key_capture_label.pack(side="left")
        self.key_capture_btn = ctk.CTkButton(krow, text="Set Key", width=110, command=self._start_key_capture)
        self.key_capture_btn.pack(side="left", padx=(16, 0))
        inputs.append(self.key_capture_btn)

        mrow = ctk.CTkFrame(body, fg_color="transparent")
        mrow.pack(fill="x", pady=(14, 0))
        ctk.CTkLabel(mrow, text="Modifiers:", font=ctk.CTkFont(size=12)).pack(side="left", padx=(0, 10))
        self.mod_ctrl_var = tk.BooleanVar(value=False)
        self.mod_alt_var = tk.BooleanVar(value=False)
        self.mod_shift_var = tk.BooleanVar(value=False)
        self.mod_cmd_var = tk.BooleanVar(value=False)
        for text, var in [
            ("Ctrl", self.mod_ctrl_var), ("Alt", self.mod_alt_var),
            ("Shift", self.mod_shift_var), ("Win / Cmd", self.mod_cmd_var),
        ]:
            cb = ctk.CTkCheckBox(mrow, text=text, variable=var, width=20)
            cb.pack(side="left", padx=(0, 14))
            inputs.append(cb)

        body = self._make_card(scroll, "\u23F1  Timing")
        trow = ctk.CTkFrame(body, fg_color="transparent")
        trow.pack(fill="x")
        h_wrap, self.press_h_entry, self.press_h_var = self._labeled_entry(trow, "Hours")
        h_wrap.pack(side="left", padx=(0, 14))
        m_wrap, self.press_m_entry, self.press_m_var = self._labeled_entry(trow, "Minutes")
        m_wrap.pack(side="left", padx=(0, 14))
        s_wrap, self.press_s_entry, self.press_s_var = self._labeled_entry(trow, "Seconds")
        s_wrap.pack(side="left", padx=(0, 14))
        ms_wrap, self.press_ms_entry, self.press_ms_var = self._labeled_entry(trow, "Milliseconds")
        ms_wrap.pack(side="left")

        self.press_randomize_var = tk.BooleanVar(value=False)
        rrow = ctk.CTkFrame(body, fg_color="transparent")
        rrow.pack(fill="x", pady=(14, 0))
        sw = ctk.CTkSwitch(
            rrow, text="Randomize interval", variable=self.press_randomize_var,
            command=self._on_press_randomize_toggle,
        )
        sw.pack(side="left")
        self.press_rand_frame = ctk.CTkFrame(body, fg_color="transparent")
        ctk.CTkLabel(self.press_rand_frame, text="Between").pack(side="left", padx=(0, 6))
        self.press_rmin_var = tk.StringVar(value="100")
        self.press_rmin_entry = ctk.CTkEntry(
            self.press_rand_frame, textvariable=self.press_rmin_var, width=70, justify="center"
        )
        self.press_rmin_entry.pack(side="left")
        ctk.CTkLabel(self.press_rand_frame, text="and").pack(side="left", padx=6)
        self.press_rmax_var = tk.StringVar(value="300")
        self.press_rmax_entry = ctk.CTkEntry(
            self.press_rand_frame, textvariable=self.press_rmax_var, width=70, justify="center"
        )
        self.press_rmax_entry.pack(side="left")
        ctk.CTkLabel(self.press_rand_frame, text="ms").pack(side="left", padx=(6, 0))
        inputs += [
            self.press_h_entry, self.press_m_entry, self.press_s_entry, self.press_ms_entry,
            sw, self.press_rmin_entry, self.press_rmax_entry,
        ]

        body = self._make_card(scroll, "\U0001F501  Repeat")
        self.press_repeat_var = tk.StringVar(value="infinite")
        pr1 = ctk.CTkRadioButton(
            body, text="Repeat until stopped", variable=self.press_repeat_var,
            value="infinite", command=self._on_press_repeat_change,
        )
        pr1.pack(anchor="w", pady=(0, 6))
        pr2row = ctk.CTkFrame(body, fg_color="transparent")
        pr2row.pack(anchor="w", fill="x")
        pr2 = ctk.CTkRadioButton(
            pr2row, text="Repeat", variable=self.press_repeat_var,
            value="fixed", command=self._on_press_repeat_change,
        )
        pr2.pack(side="left")
        self.press_count_var = tk.StringVar(value="100")
        self.press_count_entry = ctk.CTkEntry(pr2row, textvariable=self.press_count_var, width=80, justify="center")
        self.press_count_entry.pack(side="left", padx=10)
        ctk.CTkLabel(pr2row, text="times").pack(side="left")
        inputs += [pr1, pr2, self.press_count_entry]

        action = ctk.CTkFrame(scroll, corner_radius=12)
        action.pack(fill="x", padx=4, pady=(4, 20))
        inner = ctk.CTkFrame(action, fg_color="transparent")
        inner.pack(fill="x", padx=16, pady=16)
        self.press_toggle_btn = ctk.CTkButton(
            inner, text="\u25B6  Start", width=160, height=44,
            font=ctk.CTkFont(size=15, weight="bold"),
            fg_color=COLOR_GREEN, hover_color=COLOR_GREEN_HOVER,
            command=self.toggle_press,
        )
        self.press_toggle_btn.pack(side="left")
        stats = ctk.CTkFrame(inner, fg_color="transparent")
        stats.pack(side="left", padx=24)
        self.press_hotkey_btn = ctk.CTkButton(
            stats, text="Hotkey: F7", width=140, height=28, fg_color="transparent",
            border_width=1, text_color=("gray10", "gray90"),
            command=lambda: self._start_hotkey_capture("press"),
        )
        self.press_hotkey_btn.pack(anchor="w")
        self.press_stats_label = ctk.CTkLabel(
            stats, text="Presses: 0   |   Elapsed: 00:00:00",
            font=ctk.CTkFont(size=12), text_color=COLOR_MUTED,
        )
        self.press_stats_label.pack(anchor="w", pady=(6, 0))

    # --------------------------------------------------- Settings tab -----

    def _build_settings_tab(self, tab):
        scroll = ctk.CTkScrollableFrame(tab, fg_color="transparent")
        scroll.pack(fill="both", expand=True)

        body = self._make_card(scroll, "\U0001F3A8  Appearance")
        self.appearance_seg = ctk.CTkSegmentedButton(
            body, values=["Light", "Dark", "System"], command=self._on_appearance_change,
        )
        self.appearance_seg.pack(anchor="w")

        body = self._make_card(scroll, "\U0001F6E1  Safety")
        self.failsafe_var = tk.BooleanVar(value=True)
        ctk.CTkSwitch(
            body,
            text="Corner failsafe \u2014 move the mouse to any screen corner to stop everything instantly",
            variable=self.failsafe_var,
        ).pack(anchor="w")

        body = self._make_card(scroll, "\U0001F4BE  Profiles")
        prow = ctk.CTkFrame(body, fg_color="transparent")
        prow.pack(anchor="w")
        ctk.CTkButton(prow, text="Export Settings\u2026", width=150, command=self._export_settings).pack(
            side="left", padx=(0, 10)
        )
        ctk.CTkButton(prow, text="Import Settings\u2026", width=150, command=self._import_settings).pack(
            side="left", padx=(0, 10)
        )
        ctk.CTkButton(
            prow, text="Reset to Defaults", width=150, fg_color="transparent",
            border_width=1, text_color=("gray10", "gray90"), command=self._reset_defaults,
        ).pack(side="left")

        body = self._make_card(scroll, "\u2139  About")
        about_text = (
            f"{APP_NAME}  v{APP_VERSION}\n\n"
            "\u2022 Global hotkeys work even when this window isn't focused.\n"
            "\u2022 On macOS, grant Accessibility permission to your terminal/Python\n"
            "   in System Settings \u2192 Privacy & Security for clicks/keys to register.\n"
            "\u2022 On Linux, this works best under X11; some Wayland compositors\n"
            "   block simulated input for security reasons.\n"
            "\u2022 Some games and apps prohibit automated input in their terms of\n"
            "   service \u2014 check before using this on anything competitive."
        )
        ctk.CTkLabel(body, text=about_text, justify="left", anchor="w", font=ctk.CTkFont(size=12)).pack(anchor="w")

    # -------------------------------------------------------- callbacks ---

    def _on_location_mode_change(self):
        fixed = self.click_location_var.get() == "fixed"
        state = "normal" if fixed else "disabled"
        self.x_entry.configure(state=state)
        self.y_entry.configure(state=state)
        self.pick_btn.configure(state=state)

    def _on_click_randomize_toggle(self):
        entries = [self.click_h_entry, self.click_m_entry, self.click_s_entry, self.click_ms_entry]
        if self.click_randomize_var.get():
            self.click_rand_frame.pack(fill="x", pady=(10, 0))
            for e in entries:
                e.configure(state="disabled")
        else:
            self.click_rand_frame.pack_forget()
            for e in entries:
                e.configure(state="normal")

    def _on_press_randomize_toggle(self):
        entries = [self.press_h_entry, self.press_m_entry, self.press_s_entry, self.press_ms_entry]
        if self.press_randomize_var.get():
            self.press_rand_frame.pack(fill="x", pady=(10, 0))
            for e in entries:
                e.configure(state="disabled")
        else:
            self.press_rand_frame.pack_forget()
            for e in entries:
                e.configure(state="normal")

    def _on_click_repeat_change(self):
        fixed = self.click_repeat_var.get() == "fixed"
        self.click_count_entry.configure(state="normal" if fixed else "disabled")

    def _on_press_repeat_change(self):
        fixed = self.press_repeat_var.get() == "fixed"
        self.press_count_entry.configure(state="normal" if fixed else "disabled")

    def _on_appearance_change(self, value):
        mode = value.lower()
        ctk.set_appearance_mode(mode)
        self.config_data["appearance_mode"] = mode

    # ---- location picker --------------------------------------------

    def _start_pick_location(self):
        self._pick_countdown = 3
        self.pick_btn.configure(state="disabled")
        self._pick_location_tick()

    def _pick_location_tick(self):
        if self._pick_countdown <= 0:
            try:
                x, y = _position_reader.position
            except Exception:
                x, y = 0, 0
            self.x_var.set(str(int(x)))
            self.y_var.set(str(int(y)))
            self.pick_status_label.configure(text=f"Captured position: ({int(x)}, {int(y)})")
            self.pick_btn.configure(state="normal")
            return
        self.pick_status_label.configure(text=f"Hover your target\u2026 capturing in {self._pick_countdown}")
        self._pick_countdown -= 1
        self.after(1000, self._pick_location_tick)

    # ---- key + hotkey capture (pause the global listener meanwhile) --

    def _start_key_capture(self):
        if self._capturing_key or self._recording_hotkey_role is not None:
            return
        self._capturing_key = True
        self.key_capture_label.configure(text="Press any key\u2026")
        self.key_capture_btn.configure(state="disabled")
        if self.global_hotkeys_active:
            self.hotkeys.stop()
        self._temp_key_listener = KeyListener(on_press=self._on_capture_key)
        self._temp_key_listener.start()

    def _on_capture_key(self, key):
        name = key_event_to_string(key)
        self._event_queue.put(("capture_key", name))
        return False

    def _finish_key_capture(self, name):
        self.captured_key = name
        self.key_capture_label.configure(text=f"Key: {name.upper()}")
        self.key_capture_btn.configure(state="normal")
        self._capturing_key = False
        if self.global_hotkeys_active:
            try:
                self.hotkeys.start()
            except Exception:
                pass

    def _start_hotkey_capture(self, role):
        if self._recording_hotkey_role is not None or self._capturing_key:
            return
        self._recording_hotkey_role = role
        btn = self.click_hotkey_btn if role == "click" else self.press_hotkey_btn
        btn.configure(text="Press a key\u2026")
        self.status_var.set("Recording hotkey \u2014 press any key (Esc to cancel)")
        if self.global_hotkeys_active:
            self.hotkeys.stop()
        self._temp_hotkey_listener = KeyListener(on_press=self._on_hotkey_capture_key)
        self._temp_hotkey_listener.start()

    def _on_hotkey_capture_key(self, key):
        name = key_event_to_string(key)
        self._event_queue.put(("capture_hotkey", name))
        return False

    def _finish_hotkey_capture(self, name):
        role = self._recording_hotkey_role
        self._recording_hotkey_role = None
        if role is not None:
            if name == "esc":
                self.status_var.set("Ready")
            else:
                other_role = "press" if role == "click" else "click"
                other_key = self.config_data[other_role]["hotkey"]
                if name == other_key:
                    messagebox.showwarning(
                        APP_NAME, f"'{name.upper()}' is already used by the other tool's hotkey."
                    )
                else:
                    self.config_data[role]["hotkey"] = name
                    self.status_var.set(
                        f"{'Mouse clicker' if role == 'click' else 'Key presser'} hotkey set to {name.upper()}"
                    )
            self._refresh_hotkey_labels()
        if self.global_hotkeys_active:
            try:
                self.hotkeys.start()
            except Exception:
                pass

    def _refresh_hotkey_labels(self):
        self.click_hotkey_btn.configure(text=f"Hotkey: {self.config_data['click']['hotkey'].upper()}")
        self.press_hotkey_btn.configure(text=f"Hotkey: {self.config_data['press']['hotkey'].upper()}")

    def _register_hotkeys(self):
        self.hotkeys.bind(
            "click", self.config_data["click"]["hotkey"],
            lambda: self._event_queue.put(("hotkey", "click")),
        )
        self.hotkeys.bind(
            "press", self.config_data["press"]["hotkey"],
            lambda: self._event_queue.put(("hotkey", "press")),
        )
        if not self.global_hotkeys_active:
            try:
                self.hotkeys.start()
                self.global_hotkeys_active = True
            except Exception:
                self.global_hotkeys_active = False
                self.status_var.set(
                    "Note: global hotkeys unavailable on this system \u2014 use the Start/Stop buttons instead."
                )

    # ---- gathering config for the engines -----------------------------

    def _gather_click_config(self):
        cfg = {
            "button": self.click_button_seg.get() or "Left",
            "click_type": self.click_type_seg.get() or "Single",
            "location_mode": self.click_location_var.get(),
            "x": parse_int(self.x_var.get(), 0),
            "y": parse_int(self.y_var.get(), 0),
            "hours": self.click_h_var.get(),
            "minutes": self.click_m_var.get(),
            "seconds": self.click_s_var.get(),
            "milliseconds": self.click_ms_var.get(),
            "randomize": self.click_randomize_var.get(),
            "random_min_ms": self.click_rmin_var.get(),
            "random_max_ms": self.click_rmax_var.get(),
            "repeat_mode": self.click_repeat_var.get(),
            "repeat_count": self.click_count_var.get(),
            "failsafe": self.failsafe_var.get(),
            "screen_w": self.winfo_screenwidth(),
            "screen_h": self.winfo_screenheight(),
        }
        if cfg["repeat_mode"] == "fixed" and parse_int(cfg["repeat_count"], 0) < 1:
            messagebox.showerror(APP_NAME, "Repeat count must be at least 1.")
            return None
        return cfg

    def _gather_press_config(self):
        modifiers = []
        if self.mod_ctrl_var.get():
            modifiers.append("ctrl")
        if self.mod_alt_var.get():
            modifiers.append("alt")
        if self.mod_shift_var.get():
            modifiers.append("shift")
        if self.mod_cmd_var.get():
            modifiers.append("cmd")
        cfg = {
            "key": self.captured_key,
            "modifiers": modifiers,
            "hours": self.press_h_var.get(),
            "minutes": self.press_m_var.get(),
            "seconds": self.press_s_var.get(),
            "milliseconds": self.press_ms_var.get(),
            "randomize": self.press_randomize_var.get(),
            "random_min_ms": self.press_rmin_var.get(),
            "random_max_ms": self.press_rmax_var.get(),
            "repeat_mode": self.press_repeat_var.get(),
            "repeat_count": self.press_count_var.get(),
            "failsafe": self.failsafe_var.get(),
            "screen_w": self.winfo_screenwidth(),
            "screen_h": self.winfo_screenheight(),
        }
        if cfg["repeat_mode"] == "fixed" and parse_int(cfg["repeat_count"], 0) < 1:
            messagebox.showerror(APP_NAME, "Repeat count must be at least 1.")
            return None
        return cfg

    # ---- start / stop ---------------------------------------------------

    def toggle_click(self):
        if self.click_engine.running:
            self.click_engine.stop()
            self.click_toggle_btn.configure(text="\u25B6  Start", fg_color=COLOR_GREEN, hover_color=COLOR_GREEN_HOVER)
            self.status_var.set("Ready")
        else:
            cfg = self._gather_click_config()
            if cfg is None:
                return
            self.click_engine.start(cfg)
            self.click_toggle_btn.configure(text="\u25A0  Stop", fg_color=COLOR_RED, hover_color=COLOR_RED_HOVER)
            self._set_inputs_state(self._click_inputs, "disabled")
            self.status_var.set("Mouse clicker running\u2026")

    def toggle_press(self):
        if self.press_engine.running:
            self.press_engine.stop()
            self.press_toggle_btn.configure(text="\u25B6  Start", fg_color=COLOR_GREEN, hover_color=COLOR_GREEN_HOVER)
            self.status_var.set("Ready")
        else:
            cfg = self._gather_press_config()
            if cfg is None:
                return
            self.press_engine.start(cfg)
            self.press_toggle_btn.configure(text="\u25A0  Stop", fg_color=COLOR_RED, hover_color=COLOR_RED_HOVER)
            self._set_inputs_state(self._press_inputs, "disabled")
            self.status_var.set("Key presser running\u2026")

    def _set_inputs_state(self, widgets, state):
        for w in widgets:
            try:
                w.configure(state=state)
            except Exception:
                pass
        if state == "normal":
            self._on_location_mode_change()
            self._on_click_randomize_toggle()
            self._on_click_repeat_change()
            self._on_press_randomize_toggle()
            self._on_press_repeat_change()

    def _poll_events(self):
        """Runs only on the main thread (self-scheduled via after()). This
        is the single place that drains work queued by background threads
        and is therefore the only place those updates ever touch a widget."""
        try:
            while True:
                kind, payload = self._event_queue.get_nowait()
                if kind == "click_status":
                    self._update_click_status_ui(payload)
                elif kind == "press_status":
                    self._update_press_status_ui(payload)
                elif kind == "hotkey":
                    if payload == "click":
                        self.toggle_click()
                    elif payload == "press":
                        self.toggle_press()
                elif kind == "capture_key":
                    self._finish_key_capture(payload)
                elif kind == "capture_hotkey":
                    self._finish_hotkey_capture(payload)
        except queue.Empty:
            pass
        finally:
            self.after(30, self._poll_events)

    def _update_click_status_ui(self, status):
        self.click_stats_label.configure(
            text=f"Clicks: {status['count']}   |   Elapsed: {format_elapsed(status['elapsed'])}"
        )
        if not status["running"]:
            self.click_toggle_btn.configure(text="\u25B6  Start", fg_color=COLOR_GREEN, hover_color=COLOR_GREEN_HOVER)
            self._set_inputs_state(self._click_inputs, "normal")
            self.status_var.set("Ready")

    def _update_press_status_ui(self, status):
        self.press_stats_label.configure(
            text=f"Presses: {status['count']}   |   Elapsed: {format_elapsed(status['elapsed'])}"
        )
        if not status["running"]:
            self.press_toggle_btn.configure(text="\u25B6  Start", fg_color=COLOR_GREEN, hover_color=COLOR_GREEN_HOVER)
            self._set_inputs_state(self._press_inputs, "normal")
            self.status_var.set("Ready")

    # ---- settings: persistence -------------------------------------------

    def _snapshot_for_save(self):
        self.config_data["click"].update({
            "button": self.click_button_seg.get(),
            "click_type": self.click_type_seg.get(),
            "location_mode": self.click_location_var.get(),
            "x": parse_int(self.x_var.get(), 0),
            "y": parse_int(self.y_var.get(), 0),
            "hours": self.click_h_var.get(),
            "minutes": self.click_m_var.get(),
            "seconds": self.click_s_var.get(),
            "milliseconds": self.click_ms_var.get(),
            "randomize": self.click_randomize_var.get(),
            "random_min_ms": self.click_rmin_var.get(),
            "random_max_ms": self.click_rmax_var.get(),
            "repeat_mode": self.click_repeat_var.get(),
            "repeat_count": self.click_count_var.get(),
        })
        self.config_data["press"].update({
            "key": self.captured_key,
            "modifiers": [
                m for m, v in [
                    ("ctrl", self.mod_ctrl_var.get()), ("alt", self.mod_alt_var.get()),
                    ("shift", self.mod_shift_var.get()), ("cmd", self.mod_cmd_var.get()),
                ] if v
            ],
            "hours": self.press_h_var.get(),
            "minutes": self.press_m_var.get(),
            "seconds": self.press_s_var.get(),
            "milliseconds": self.press_ms_var.get(),
            "randomize": self.press_randomize_var.get(),
            "random_min_ms": self.press_rmin_var.get(),
            "random_max_ms": self.press_rmax_var.get(),
            "repeat_mode": self.press_repeat_var.get(),
            "repeat_count": self.press_count_var.get(),
        })
        self.config_data["failsafe"] = self.failsafe_var.get()

    def _load_config_into_ui(self):
        c = self.config_data["click"]
        self.click_button_seg.set(c.get("button", "Left"))
        self.click_type_seg.set(c.get("click_type", "Single"))
        self.click_location_var.set(c.get("location_mode", "current"))
        self.x_var.set(str(c.get("x", 0)))
        self.y_var.set(str(c.get("y", 0)))
        self.click_h_var.set(str(c.get("hours", "0")))
        self.click_m_var.set(str(c.get("minutes", "0")))
        self.click_s_var.set(str(c.get("seconds", "0")))
        self.click_ms_var.set(str(c.get("milliseconds", "100")))
        self.click_randomize_var.set(bool(c.get("randomize", False)))
        self.click_rmin_var.set(str(c.get("random_min_ms", "50")))
        self.click_rmax_var.set(str(c.get("random_max_ms", "150")))
        self.click_repeat_var.set(c.get("repeat_mode", "infinite"))
        self.click_count_var.set(str(c.get("repeat_count", "100")))

        p = self.config_data["press"]
        self.captured_key = p.get("key", "space")
        self.key_capture_label.configure(text=f"Key: {self.captured_key.upper()}")
        mods = p.get("modifiers", [])
        self.mod_ctrl_var.set("ctrl" in mods)
        self.mod_alt_var.set("alt" in mods)
        self.mod_shift_var.set("shift" in mods)
        self.mod_cmd_var.set("cmd" in mods)
        self.press_h_var.set(str(p.get("hours", "0")))
        self.press_m_var.set(str(p.get("minutes", "0")))
        self.press_s_var.set(str(p.get("seconds", "0")))
        self.press_ms_var.set(str(p.get("milliseconds", "200")))
        self.press_randomize_var.set(bool(p.get("randomize", False)))
        self.press_rmin_var.set(str(p.get("random_min_ms", "100")))
        self.press_rmax_var.set(str(p.get("random_max_ms", "300")))
        self.press_repeat_var.set(p.get("repeat_mode", "infinite"))
        self.press_count_var.set(str(p.get("repeat_count", "100")))

        self.failsafe_var.set(bool(self.config_data.get("failsafe", True)))
        mode = self.config_data.get("appearance_mode", "dark")
        self.appearance_seg.set(mode.capitalize())
        ctk.set_appearance_mode(mode)

        self._refresh_hotkey_labels()
        self._on_location_mode_change()
        self._on_click_randomize_toggle()
        self._on_click_repeat_change()
        self._on_press_randomize_toggle()
        self._on_press_repeat_change()

    def _export_settings(self):
        self._snapshot_for_save()
        path = filedialog.asksaveasfilename(
            defaultextension=".json", filetypes=[("JSON", "*.json")], initialfile="autoclicker_settings.json",
        )
        if not path:
            return
        if save_config_to(self.config_data, path):
            self.status_var.set(f"Settings exported to {os.path.basename(path)}")
        else:
            messagebox.showerror(APP_NAME, "Could not export settings.")

    def _import_settings(self):
        path = filedialog.askopenfilename(filetypes=[("JSON", "*.json")])
        if not path:
            return
        try:
            with open(path, "r") as f:
                data = json.load(f)
            merged = json.loads(json.dumps(DEFAULT_CONFIG))
            deep_update(merged, data)
            self.config_data = merged
            self._load_config_into_ui()
            self._register_hotkeys()
            self.status_var.set(f"Settings imported from {os.path.basename(path)}")
        except Exception:
            messagebox.showerror(APP_NAME, "Could not read that settings file.")

    def _reset_defaults(self):
        if not messagebox.askyesno(APP_NAME, "Reset all settings to defaults?"):
            return
        self.config_data = json.loads(json.dumps(DEFAULT_CONFIG))
        self._load_config_into_ui()
        self._register_hotkeys()
        self.status_var.set("Settings reset to defaults.")

    # ---- shutdown ----------------------------------------------------

    def _on_close(self):
        try:
            self.click_engine.stop()
            self.press_engine.stop()
            self.hotkeys.stop()
        except Exception:
            pass
        try:
            self._snapshot_for_save()
            save_config(self.config_data)
        except Exception:
            pass
        self.destroy()


def main():
    app = AutoClickerApp()
    app.mainloop()


if __name__ == "__main__":
    main()

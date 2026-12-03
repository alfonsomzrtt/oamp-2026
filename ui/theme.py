"""
ui/theme.py — OAMP design tokens.

Import:
    from ui.theme import CLR, FONT, RADIUS, apply_ctk_theme
"""

from __future__ import annotations
import sys
import os
import subprocess
import tkinter as tk
from pathlib import Path

from config import BASE_DIR, THEME


# ── CTk global theme ─────────────────────────────────────────────────────────

def maximize_window(window) -> None:
    """Maximize a top-level window after its widgets have been laid out."""
    def _apply() -> None:
        try:
            if sys.platform == "linux":
                window.attributes("-zoomed", True)
            else:
                window.state("zoomed")
        except tk.TclError as exc:
            print(f">>> [Window] Failed to maximize window: {exc}")

    window.after_idle(_apply)


def apply_ctk_theme():
    """Harus dipanggil sebelum widget CTk apapun dibuat."""
    import customtkinter
    customtkinter.set_appearance_mode("dark" if THEME == "dark" else "light")
    customtkinter.set_default_color_theme("dark-blue")


def _t(dark_val: str, light_val: str) -> str:
    return dark_val if THEME == "dark" else light_val


# ── Color palette ─────────────────────────────────────────────────────────────

class CLR:
    BG             = _t("#0F1720", "#E8EFF7")
    CARD           = _t("#17222F", "#FFFFFF")
    SIDEBAR        = _t("#111A24", "#F5F7FA")
    SUBTLE_BG      = _t("#1B2734", "#F3F5F8")
    ACCENT         = _t("#3B78A8", "#064477")
    ACCENT2        = _t("#4F93C7", "#0A568F")
    SECONDARY_BLUE = "#3B78A8"
    TEXT           = _t("#F1F5F9", "#222222")
    MUTED          = _t("#A9B4C2", "#666666")
    BORDER         = _t("#334155", "#D1D8E0")
    SUBTLE_BORDER  = _t("#283746", "#D8DDE3")
    TIMER_BG       = _t("#17222F", "#FFFFFF")
    DANGER         = _t("#E06C64", "#B42318")
    DANGER_BG      = _t("#3A2023", "#FFF3F2")
    DANGER_HOVER   = _t("#F08A82", "#8E1B12")
    SUCCESS        = _t("#66B88A", "#287A4D")
    SUCCESS_BG     = _t("#1C3328", "#EDF7F1")
    SUCCESS_HOVER  = _t("#7BCBA0", "#1F633E")
    WARNING        = _t("#D6A15D", "#A15C00")
    GOLD           = _t("#E5B85C", "#B7791F")
    GOLD_DARK      = _t("#C19A45", "#845F12")
    TEAL_SAFE      = _t("#66B88A", "#287A4D")
    ORANGE_WARN    = _t("#D6A15D", "#A15C00")
    FROST          = _t("#F8FAFC", "#FFFFFF")
    LEVEL_DONE     = _t("#66B88A", "#287A4D")
    LEVEL_ACTIVE   = _t("#3B78A8", "#064477")
    LEVEL_UPCOMING = _t("#283746", "#D8DDE3")


# ── Typography ────────────────────────────────────────────────────────────────

class FONT:
    PRIMARY = ("Segoe UI", "Roboto", "Helvetica Neue", "Arial", "sans-serif")
    MONO    = ("SF Mono", "Fira Code", "Consolas", "Courier New", "monospace")

    # Shorthand untuk yang paling sering dipakai
    P  = PRIMARY[0]
    M  = MONO[0]


# ── Corner radii ──────────────────────────────────────────────────────────────

class RADIUS:
    DEFAULT = 2
    SMALL   = 1
    PILL    = 2


# ── Theme persistence ─────────────────────────────────────────────────────────

def set_theme(new_theme: str) -> bool:
    """Persist theme to the application .env file."""
    if new_theme not in ("dark", "light"):
        return False
    env_path = BASE_DIR / ".env"
    lines = env_path.read_text().splitlines(keepends=True) if env_path.exists() else []
    updated = False
    new_lines = []
    for line in lines:
        if line.strip().startswith("THEME="):
            new_lines.append(f"THEME={new_theme}\n")
            updated = True
        else:
            new_lines.append(line)
    if not updated:
        new_lines.append(f"THEME={new_theme}\n")
    env_path.write_text("".join(new_lines))
    return True


def restart_application() -> None:
    """Start a fresh application process using the latest persisted theme."""
    if getattr(sys, "frozen", False):
        command = [sys.executable]
        cwd = str(Path(sys.executable).parent)
    else:
        command = [sys.executable, str(BASE_DIR / "main.py")]
        cwd = str(BASE_DIR)
    subprocess.Popen(command, cwd=cwd, close_fds=True)
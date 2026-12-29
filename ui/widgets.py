"""
ui/widgets.py — reusable CustomTkinter widget components.

Semua widget di sini tidak punya state game — murni presentasi.
"""

from __future__ import annotations
import customtkinter
from core.random_pattern import Pattern, render_pattern
from ui.theme import CLR, FONT, RADIUS


# ── Participant name search bar + autocomplete dropdown ───────────────────────

class ParticipantSearchBarFrame(customtkinter.CTkFrame):
    """
    Debounced name search bar with explicit-click autocomplete list.
    Never auto-selects the first match.
    """

    def __init__(self, master, on_search, on_select, debounce_ms: int = 300, **kwargs):
        super().__init__(master, fg_color="transparent", **kwargs)
        self._on_search = on_search
        self._on_select = on_select
        self._debounce_ms = debounce_ms
        self._debounce_job = None

        self.grid_columnconfigure(0, weight=1)

        row = customtkinter.CTkFrame(self, fg_color="transparent")
        row.grid(row=0, column=0, sticky="ew")
        row.grid_columnconfigure(0, weight=1)

        self._entry = customtkinter.CTkEntry(
            row,
            height=40,
            corner_radius=RADIUS.DEFAULT,
            font=(FONT.P, 14),
            placeholder_text="Cari nama peserta terdaftar...",
            border_width=1,
            border_color=CLR.BORDER,
            fg_color=CLR.CARD,
            text_color=CLR.TEXT,
        )
        self._entry.grid(row=0, column=0, sticky="ew")
        self._entry.bind("<KeyRelease>", self._on_key_release)
        self._entry.bind("<Return>", lambda _e: self._trigger_search_now())

        self._clear_btn = customtkinter.CTkButton(
            row,
            text="✕",
            command=self.clear,
            font=(FONT.P, 12, "bold"),
            fg_color="transparent",
            hover_color=CLR.SUBTLE_BORDER,
            text_color=CLR.MUTED,
            width=32,
            height=36,
            corner_radius=RADIUS.SMALL,
        )
        self._clear_btn.grid(row=0, column=1, padx=(4, 0))

        self._results_frame = customtkinter.CTkScrollableFrame(
            self,
            fg_color=CLR.BG,
            border_width=1,
            border_color=CLR.SUBTLE_BORDER,
            corner_radius=RADIUS.DEFAULT,
            height=130,
        )
        self._results_frame.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        self._results_frame.grid_columnconfigure(0, weight=1)
        self._results_frame.grid_remove()

    def _on_key_release(self, event=None):
        if event and event.keysym in ("Return", "Escape", "Tab", "Shift_L", "Shift_R"):
            return
        if self._debounce_job is not None:
            try:
                self.after_cancel(self._debounce_job)
            except Exception:
                pass
        self._debounce_job = self.after(self._debounce_ms, self._trigger_search_now)

    def _trigger_search_now(self):
        self._debounce_job = None
        query = self.get()
        if not query:
            self.hide_results()
            return
        if self._on_search:
            self._on_search(query)

    def get(self) -> str:
        return self._entry.get().strip()

    def clear(self):
        if self._debounce_job is not None:
            try:
                self.after_cancel(self._debounce_job)
            except Exception:
                pass
            self._debounce_job = None
        self._entry.delete(0, "end")
        self.hide_results()

    def hide_results(self):
        for child in self._results_frame.winfo_children():
            child.destroy()
        self._results_frame.grid_remove()

    def set_results(self, items: list[dict], query: str = ""):
        for child in self._results_frame.winfo_children():
            child.destroy()

        if not query.strip():
            self._results_frame.grid_remove()
            return

        if not items:
            customtkinter.CTkLabel(
                self._results_frame,
                text="Tidak ada peserta yang cocok",
                font=(FONT.P, 12),
                text_color=CLR.MUTED,
            ).grid(row=0, column=0, padx=10, pady=8, sticky="w")
            self._results_frame.grid()
            return

        for idx, item in enumerate(items):
            name = item.get("name", "-")
            cls = item.get("class_name") or item.get("grade") or "-"
            age = item.get("age", "?")
            gender = item.get("gender", "?")
            uid = item.get("uid", "")
            label = f"{name}   |   Kelas {cls}   |   {age} th   |   {gender}   |   {uid}"
            btn = customtkinter.CTkButton(
                self._results_frame,
                text=label,
                anchor="w",
                command=lambda p=item: self._select_item(p),
                font=(FONT.P, 12),
                fg_color=CLR.CARD,
                hover_color=CLR.SUBTLE_BORDER,
                text_color=CLR.TEXT,
                corner_radius=RADIUS.SMALL,
                height=34,
            )
            btn.grid(row=idx, column=0, sticky="ew", padx=4, pady=2)

        self._results_frame.grid()

    def _select_item(self, item: dict):
        self.hide_results()
        if self._on_select:
            self._on_select(item)


# ── Participant entry fields ─────────────────────────────────────────────────

class ParticipantTextboxFrame(customtkinter.CTkFrame):
    def __init__(
        self,
        master,
        title: str,
        placeholder: str = "",
        height: int = 38,
        width: int = 100,
    ):
        super().__init__(master, fg_color="transparent")
        self.grid_columnconfigure(0, weight=1)

        customtkinter.CTkLabel(
            self,
            text=title,
            font=(FONT.P, 12, "bold"),
            text_color=CLR.TEXT,
        ).grid(row=0, column=0, padx=(0, 8), sticky="w")

        self.textbox = customtkinter.CTkEntry(
            self,
            placeholder_text=placeholder,
            height=height,
            width=width,
            font=(FONT.P, 13),
            border_width=1,
            border_color=CLR.BORDER,
            fg_color=CLR.CARD,
            corner_radius=RADIUS.DEFAULT,
        )
        self.textbox.grid(row=1, column=0, pady=(5, 0), sticky="ew")

    def get(self) -> str:
        return self.textbox.get().strip()

    def set(self, text: str):
        self.textbox.delete(0, "end")
        self.textbox.insert(0, text)

    def bind_return(self, callback):
        self.textbox.bind("<Return>", lambda _event: callback())


class ParticipantRadiobuttonFrame(customtkinter.CTkFrame):
    def __init__(
        self,
        master,
        title: str,
        values: list[str],
    ):
        super().__init__(master, fg_color="transparent")

        customtkinter.CTkLabel(
            self,
            text=title,
            font=(FONT.P, 12, "bold"),
            text_color=CLR.TEXT,
        ).pack(anchor="w", pady=(0, 5))

        self.variable = customtkinter.StringVar(value="")
        for value in values:
            customtkinter.CTkRadioButton(
                self,
                text=value,
                value=value,
                variable=self.variable,
                font=(FONT.P, 12),
            ).pack(side="left", padx=(0, 12))

    def get(self) -> str:
        return self.variable.get().strip()

    def set(self, value: str):
        self.variable.set(value if value in ("Laki-laki", "Perempuan") else "")


# ── Section label ─────────────────────────────────────────────────────────────

class SectionLabel(customtkinter.CTkFrame):
    """
    Label judul section dengan warna muted.
    Dulunya TextFrame di main.py.
    """

    def __init__(self, master, title: str, **kwargs):
        super().__init__(master, fg_color="transparent", **kwargs)
        self.grid_columnconfigure(0, weight=1)

        customtkinter.CTkLabel(
            self,
            text=title,
            fg_color="transparent",
            text_color=CLR.MUTED,
            font=(FONT.P, 14, "bold"),
            corner_radius=0,
        ).grid(row=0, column=0, padx=0, pady=(0, 8), sticky="w")


# ── Bordered image frame ──────────────────────────────────────────────────────

class BorderedImageFrame(customtkinter.CTkFrame):
    """
    Frame dengan border accent untuk menampilkan CTkImage / CTkLabel.
    Dulunya ImageFrame di main.py.
    """

    def __init__(
        self,
        master,
        border_width: int = 0,
        border_color: str = CLR.BORDER,
        **kwargs,
    ):
        super().__init__(
            master,
            border_width=border_width,
            border_color=border_color,
            fg_color=CLR.CARD,
            corner_radius=RADIUS.DEFAULT,
            **kwargs,
        )
        self.grid_columnconfigure(0, weight=1)


# ── Stat card ─────────────────────────────────────────────────────────────────

class StatCard(customtkinter.CTkFrame):
    """
    Kecil card untuk menampilkan satu metric (title + value).
    Dipakai di results dashboard.
    """

    def __init__(self, master, title: str, value: str, **kwargs):
        super().__init__(
            master,
            fg_color=CLR.CARD,
            corner_radius=RADIUS.DEFAULT,
            border_width=1,
            border_color=CLR.SUBTLE_BORDER,
            **kwargs,
        )
        self.grid_columnconfigure(0, weight=1)
        self.grid_propagate(False)
        self.configure(height=74)

        customtkinter.CTkLabel(
            self, text=title,
            font=(FONT.P, 11), text_color=CLR.MUTED,
        ).grid(row=0, column=0, padx=6, pady=(8, 2), sticky="ew")

        customtkinter.CTkLabel(
            self, text=value,
            font=(FONT.P, 13, "bold"), text_color=CLR.TEXT,
            wraplength=150, justify="center",
        ).grid(row=1, column=0, padx=6, pady=(0, 8), sticky="ew")


# ── Level progress bar row ────────────────────────────────────────────────────

class LevelTimeRow(customtkinter.CTkFrame):
    """
    Satu baris di results dashboard: label level + progress bar + waktu.
    """

    def __init__(self, master, level: int, time_sec: float, max_time: float = 60.0, **kwargs):
        super().__init__(master, fg_color="transparent", **kwargs)
        self.grid_columnconfigure(1, weight=1)

        if   time_sec < 15: bar_color = CLR.LEVEL_DONE
        elif time_sec < 25: bar_color = CLR.WARNING
        else:               bar_color = CLR.DANGER

        customtkinter.CTkLabel(
            self, text=f"L{level}",
            font=(FONT.P, 12, "bold"), text_color=CLR.MUTED, width=28,
        ).grid(row=0, column=0, padx=(0, 6))

        bar_bg = customtkinter.CTkFrame(
            self, fg_color=CLR.CARD, corner_radius=3, height=20,
        )
        bar_bg.grid(row=0, column=1, sticky="ew")

        fill_pct = min(time_sec / max_time, 1.0)
        customtkinter.CTkFrame(
            bar_bg, fg_color=bar_color, corner_radius=3, height=20,
        ).place(relx=0, rely=0, relwidth=fill_pct, relheight=1.0)

        customtkinter.CTkLabel(
            self, text=f"{time_sec:.1f} seconds",
            font=(FONT.P, 12, "bold"), text_color=CLR.TEXT, width=90,
        ).grid(row=0, column=2, padx=(6, 0))


class PatternResultRow(customtkinter.CTkFrame):
    """A results row with the rendered question pattern, status, and time."""

    def __init__(
        self,
        master,
        pattern: Pattern,
        status: str,
        time_seconds: float | None,
        **kwargs,
    ):
        super().__init__(
            master,
            fg_color=CLR.BG,
            corner_radius=RADIUS.DEFAULT,
            border_width=1,
            border_color=CLR.BORDER,
            **kwargs,
        )
        self.grid_columnconfigure(1, weight=1)
        self._pattern_image = customtkinter.CTkImage(
            light_image=render_pattern(pattern, size=96),
            size=(96, 96),
        )

        customtkinter.CTkLabel(
            self, text="", image=self._pattern_image,
        ).grid(row=0, column=0, rowspan=2, padx=10, pady=8)
        customtkinter.CTkLabel(
            self,
            text=f"Level {pattern.level} - {pattern.pattern_id}",
            font=(FONT.P, 13, "bold"),
            text_color=CLR.TEXT,
            anchor="w",
        ).grid(row=0, column=1, sticky="ew", padx=(0, 10), pady=(8, 2))

        if status == "completed" and time_seconds is not None:
            detail = f"Selesai - {time_seconds:.2f} detik"
            detail_color = CLR.SUCCESS
        elif status == "skipped":
            detail = "Dilewati - waktu tidak tercatat"
            detail_color = CLR.MUTED
        elif status == "lost":
            if time_seconds is not None:
                detail = f"Poin direbut lawan - selesai dalam {time_seconds:.2f} detik"
                detail_color = CLR.WARNING
            else:
                detail = "Poin direbut lawan - waktu tidak dicatat"
                detail_color = CLR.DANGER
        elif status == "in_progress":
            detail = "Sedang dikerjakan"
            detail_color = CLR.WARNING
        else:
            detail = "Belum dikerjakan"
            detail_color = CLR.MUTED

        customtkinter.CTkLabel(
            self,
            text=detail,
            font=(FONT.P, 11),
            text_color=detail_color,
            anchor="w",
        ).grid(row=1, column=1, sticky="ew", padx=(0, 10), pady=(0, 8))

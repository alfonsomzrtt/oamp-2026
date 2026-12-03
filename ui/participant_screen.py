"""Layar terpisah untuk memasukkan data peserta."""

from __future__ import annotations

import tkinter.messagebox as messagebox

import customtkinter

from state import STATE
from ui.theme import CLR, FONT, RADIUS
from ui.widgets import ParticipantTextboxFrame, ParticipantRadiobuttonFrame


class ParticipantScreen(customtkinter.CTk):
    def __init__(self):
        super().__init__()
        self.title("Data Peserta")
        self.geometry("560x430")
        self.resizable(False, False)
        self.configure(fg_color=CLR.BG)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._build_header()
        self._build_form()
        self._center()

    def _center(self):
        self.update_idletasks()
        width = 560
        height = 430
        x = (self.winfo_screenwidth() - width) // 2
        y = (self.winfo_screenheight() - height) // 2
        self.geometry(f"{width}x{height}+{x}+{y}")

    def _build_header(self):
        header = customtkinter.CTkFrame(
            self,
            fg_color=CLR.CARD,
            corner_radius=0,
            height=68,
            border_width=1,
            border_color=CLR.SUBTLE_BORDER,
        )
        header.grid(row=0, column=0, sticky="ew")
        header.grid_propagate(False)
        header.grid_columnconfigure(0, weight=1)

        customtkinter.CTkLabel(
            header,
            text="DATA PESERTA",
            font=(FONT.P, 20, "bold"),
            text_color=CLR.ACCENT,
        ).grid(row=0, column=0, padx=24, pady=(14, 0), sticky="w")

        customtkinter.CTkLabel(
            header,
            text="Isi identitas sebelum masuk lobby",
            font=(FONT.P, 11),
            text_color=CLR.MUTED,
        ).grid(row=1, column=0, padx=24, pady=(0, 12), sticky="w")

    def _build_form(self):
        card = customtkinter.CTkFrame(
            self,
            fg_color=CLR.CARD,
            corner_radius=RADIUS.DEFAULT,
            border_width=1,
            border_color=CLR.SUBTLE_BORDER,
        )
        card.grid(row=1, column=0, sticky="nsew", padx=24, pady=24)
        card.grid_columnconfigure(0, weight=1)

        self._name_entry = ParticipantTextboxFrame(
            card,
            title="Nama",
            placeholder="Masukkan nama peserta",
            width=450,
            height=44,
        )
        self._name_entry.grid(row=0, column=0, padx=18, pady=(18, 10), sticky="ew")
        self._name_entry.bind_return(self._submit)

        fields = customtkinter.CTkFrame(card, fg_color="transparent")
        fields.grid(row=1, column=0, padx=18, pady=(2, 18), sticky="ew")

        self._age_entry = ParticipantTextboxFrame(
            fields,
            title="Usia",
            placeholder="Tahun",
            width=120,
            height=44,
        )
        self._age_entry.grid(row=0, column=0, padx=(0, 24), sticky="w")
        self._age_entry.bind_return(self._submit)

        self._gender_entry = ParticipantRadiobuttonFrame(
            fields,
            title="Jenis Kelamin",
            values=["Laki-laki", "Perempuan"],
        )
        self._gender_entry.grid(row=0, column=1, sticky="w")

        submit = customtkinter.CTkButton(
            card,
            text="Lanjutkan",
            command=self._submit,
            font=(FONT.P, 16, "bold"),
            fg_color=CLR.ACCENT,
            hover_color=CLR.ACCENT2,
            text_color=CLR.TEXT,
            corner_radius=RADIUS.DEFAULT,
            height=48,
        )
        submit.grid(row=2, column=0, padx=18, pady=(0, 18), sticky="ew")

        self._name_entry.textbox.focus_set()

    def _submit(self):
        name = self._name_entry.get()
        age_text = self._age_entry.get()
        gender = self._gender_entry.get()

        if not name or not age_text or not gender:
            messagebox.showerror(
                "Data belum lengkap",
                "Nama, usia, dan jenis kelamin wajib diisi.",
                parent=self,
            )
            return

        try:
            age = int(age_text)
        except ValueError:
            messagebox.showerror(
                "Usia tidak valid",
                "Usia harus berupa angka.",
                parent=self,
            )
            return

        if not 3 <= age <= 120:
            messagebox.showerror(
                "Usia tidak valid",
                "Usia harus berada antara 3 dan 120 tahun.",
                parent=self,
            )
            return

        STATE.nick_name = name
        STATE.age_range_code = age
        STATE.gender_code = gender
        STATE.current_participant_uid = ""
        self.destroy()

    def _on_close(self):
        STATE.reset_participant()
        self.destroy()

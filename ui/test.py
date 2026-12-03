"""Contoh GUI input peserta berbasis CustomTkinter.

Jalankan dengan:
    python test.py

File ini sengaja berdiri sendiri agar mudah dipelajari sebelum
diintegrasikan ke ui/input_screen.py.
"""

from __future__ import annotations

import tkinter.messagebox as messagebox
import customtkinter


customtkinter.set_appearance_mode("dark")
customtkinter.set_default_color_theme("dark-blue")


class MyTextboxFrame(customtkinter.CTkFrame):
    """Frame reusable untuk satu input teks."""

    def __init__(
        self,
        master,
        title: str,
        placeholder: str = "",
    ):
        super().__init__(master)

        self.grid_columnconfigure(0, weight=1)

        customtkinter.CTkLabel(
            self,
            text=title,
            font=("Helvetica", 18, "bold"),
        ).grid(
            row=0,
            column=0,
            padx=12,
            pady=(12, 6),
            sticky="w",
        )

        self.textbox = customtkinter.CTkEntry(
            self,
            height=42,
            placeholder_text=placeholder,
            font=("Helvetica", 16),
        )
        self.textbox.grid(
            row=1,
            column=0,
            padx=12,
            pady=(0, 12),
            sticky="ew",
        )

    def get(self) -> str:
        return self.textbox.get().strip()


class MyRadiobuttonFrame(customtkinter.CTkFrame):
    """Frame reusable untuk pilihan tunggal."""

    def __init__(
        self,
        master,
        title: str,
        values: list[str],
    ):
        super().__init__(master)

        self.variable = customtkinter.StringVar(value="")

        customtkinter.CTkLabel(
            self,
            text=title,
            font=("Helvetica", 18, "bold"),
        ).pack(anchor="w", padx=12, pady=(12, 6))

        for value in values:
            customtkinter.CTkRadioButton(
                self,
                text=value,
                value=value,
                variable=self.variable,
                font=("Helvetica", 16),
            ).pack(anchor="w", padx=12, pady=5)

    def get(self) -> str:
        return self.variable.get().strip()


class App_Input(customtkinter.CTk):
    """Window input peserta seperti App_Input pada repo referensi."""

    def __init__(self):
        super().__init__()

        self.title("Data Peserta")
        self.geometry("560x560")
        self.resizable(False, False)

        self.grid_columnconfigure(0, weight=1)

        customtkinter.CTkLabel(
            self,
            text="DATA PESERTA",
            font=("Helvetica", 28, "bold"),
        ).grid(
            row=0,
            column=0,
            padx=24,
            pady=(24, 16),
        )

        self.name_frame = MyTextboxFrame(
            self,
            title="Nama",
            placeholder="Masukkan nama peserta",
        )
        self.name_frame.grid(
            row=1,
            column=0,
            padx=24,
            pady=8,
            sticky="ew",
        )

        self.age_frame = MyTextboxFrame(
            self,
            title="Usia",
            placeholder="Masukkan usia",
        )
        self.age_frame.grid(
            row=2,
            column=0,
            padx=24,
            pady=8,
            sticky="ew",
        )

        self.gender_frame = MyRadiobuttonFrame(
            self,
            title="Jenis Kelamin",
            values=["Laki-laki", "Perempuan"],
        )
        self.gender_frame.grid(
            row=3,
            column=0,
            padx=24,
            pady=8,
            sticky="ew",
        )

        customtkinter.CTkButton(
            self,
            text="SUBMIT",
            height=46,
            font=("Helvetica", 18, "bold"),
            command=self.submit,
        ).grid(
            row=4,
            column=0,
            padx=24,
            pady=(16, 24),
            sticky="ew",
        )

        self.name_frame.textbox.focus_set()

    def submit(self):
        name = self.name_frame.get()
        age_text = self.age_frame.get()
        gender = self.gender_frame.get()

        if not name or not age_text or not gender:
            messagebox.showerror(
                "Data belum lengkap",
                "Nama, usia, dan jenis kelamin wajib diisi.",
            )
            return

        try:
            age = int(age_text)
        except ValueError:
            messagebox.showerror(
                "Usia tidak valid",
                "Usia harus berupa angka.",
            )
            return

        if not 3 <= age <= 120:
            messagebox.showerror(
                "Usia tidak valid",
                "Usia harus berada antara 3 dan 120 tahun.",
            )
            return

        print(
            "\nData peserta:"
            f"\n  Nama: {name}"
            f"\n  Usia: {age}"
            f"\n  Jenis kelamin: {gender}"
        )
        messagebox.showinfo("Berhasil", "Data peserta berhasil disimpan.")


if __name__ == "__main__":
    app = App_Input()
    app.mainloop()
"""
core/face_id.py — RealSense ID F455 enrollment, authentication, and local mapping store.

Separates biometric mapping storage from game results/outbox and enforces
explicit consent + non-ambiguous matching before resolving a participant UID.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from config import CONSENT_VERSION, FACE_ID_STORE_PATH, RSID_CLI_PATH, RSID_PORT


@dataclass
class FaceEnrollResult:
    ok: bool
    status: str  # "enrolled" | "consent_required" | "unavailable" | "error"
    uid: str = ""
    face_id: str = ""
    message: str = ""


@dataclass
class FaceAuthResult:
    status: str  # "matched" | "unknown" | "ambiguous" | "low_confidence" | "unavailable" | "error"
    uid: str = ""
    face_id: str = ""
    confidence: float = 0.0
    message: str = ""


class LocalFaceStore:
    """Versioned local face_id <-> participant_uid mapping store."""

    VERSION = 1

    def __init__(self, path: Path | None = None):
        self.path = Path(path or FACE_ID_STORE_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _load_raw(self) -> dict:
        if not self.path.exists():
            return {"version": self.VERSION, "mappings": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("mappings"), dict):
                return {"version": self.VERSION, "mappings": {}}
            return data
        except Exception:
            return {"version": self.VERSION, "mappings": {}}

    def _save_raw(self, data: dict):
        data["version"] = self.VERSION
        self.path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    @staticmethod
    def make_face_id(uid: str) -> str:
        """Create a deterministic, device-safe face user_id (<= 30 chars for F455)."""
        cleaned = re.sub(r"[^A-Za-z0-9_-]", "", uid or "")
        if cleaned and len(cleaned) <= 24:
            return f"oamp_{cleaned}"
        digest = hashlib.sha256((uid or "").encode("utf-8")).hexdigest()[:16]
        return f"oamp_{digest}"

    def set_mapping(
        self,
        face_id: str,
        uid: str,
        name: str = "",
        consent_accepted: bool = False,
    ):
        if not consent_accepted:
            raise ValueError("Consent is required before storing face mapping")
        if not face_id or not uid:
            raise ValueError("face_id and uid are required")
        data = self._load_raw()
        # Remove any stale face_id previously bound to this uid
        for k in [k for k, v in data["mappings"].items() if isinstance(v, dict) and v.get("uid") == uid]:
            del data["mappings"][k]
        data["mappings"][face_id] = {
            "uid": uid,
            "name": name,
            "enrolled_at": int(time.time()),
            "consent_version": CONSENT_VERSION,
            "consent_accepted": True,
        }
        self._save_raw(data)

    def get_by_face_id(self, face_id: str) -> Optional[dict]:
        data = self._load_raw()
        entry = data["mappings"].get(face_id)
        return dict(entry) if isinstance(entry, dict) else None

    def get_by_uid(self, uid: str) -> Optional[tuple[str, dict]]:
        if not uid:
            return None
        data = self._load_raw()
        for fid, entry in data["mappings"].items():
            if isinstance(entry, dict) and entry.get("uid") == uid:
                return fid, dict(entry)
        return None

    def remove_by_uid(self, uid: str) -> Optional[str]:
        if not uid:
            return None
        data = self._load_raw()
        removed_fid = None
        for fid in list(data["mappings"].keys()):
            entry = data["mappings"].get(fid)
            if isinstance(entry, dict) and entry.get("uid") == uid:
                removed_fid = fid
                del data["mappings"][fid]
        if removed_fid is not None:
            self._save_raw(data)
        return removed_fid


class FaceIDProvider:
    """Abstract interface for Face ID enrollment and authentication."""

    def is_available(self) -> bool:
        return False

    def status_label(self) -> str:
        return "F455 tidak terdeteksi"

    def enroll(self, uid: str, name: str = "", consent_given: bool = False) -> FaceEnrollResult:
        raise NotImplementedError

    def authenticate(self) -> FaceAuthResult:
        raise NotImplementedError

    def unlink(self, uid: str) -> bool:
        raise NotImplementedError


class RealSenseIDProvider(FaceIDProvider):
    """
    RealSense ID F455 provider supporting:
    1. `rsid_py` Python bindings (SDK 0.25.0+)
    2. `rsid-cli` executable (SDK 0.25.0 CLI release) via subprocess
    """

    def __init__(
        self,
        store: LocalFaceStore | None = None,
        port: str = RSID_PORT,
        cli_path: str = RSID_CLI_PATH,
    ):
        self.store = store or LocalFaceStore()
        self.port = (port or "").strip()
        self.cli_path = self._resolve_cli(cli_path)
        self._rsid_py = self._try_import_rsid_py()
        self._active_proc: Optional[subprocess.Popen] = None

    def cleanup(self):
        proc = self._active_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
        self._active_proc = None

    @staticmethod
    def _try_import_rsid_py():
        try:
            import rsid_py  # type: ignore
            return rsid_py
        except Exception:
            return None

    @staticmethod
    def _resolve_cli(configured: str) -> Optional[str]:
        import os
        cleaned = (configured or "").strip().strip('"\'')
        if cleaned:
            p = Path(cleaned)
            if p.exists():
                return str(p)
        rsid025_default = Path(r"C:\dev\rsid025\build\bin\Release\rsid-cli.exe")
        if rsid025_default.exists():
            return str(rsid025_default)
        local_default = (
            Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
            / "Programs" / "RealSenseID Tools" / "rsid-cli.exe"
        )
        if local_default.exists():
            return str(local_default)
        for name in ("rsid-cli.exe", "rsid-cli", "rsid_cli.exe"):
            found = shutil.which(name)
            if found:
                return found
        return None

    def is_available(self) -> bool:
        return bool(self._rsid_py is not None or self.cli_path)

    def status_label(self) -> str:
        if self._rsid_py is not None:
            return "F455 SDK (rsid_py) siap"
        if self.cli_path:
            port_txt = self.port or "auto"
            return f"F455 CLI siap ({port_txt})"
        return "F455 SDK/CLI belum dikonfigurasi"

    def enroll(self, uid: str, name: str = "", consent_given: bool = False) -> FaceEnrollResult:
        if not consent_given:
            return FaceEnrollResult(
                ok=False, status="consent_required", uid=uid,
                message="Persetujuan peserta wajib dicentang sebelum mendaftarkan wajah.",
            )
        if not uid:
            return FaceEnrollResult(
                ok=False, status="error",
                message="Pilih peserta terlebih dahulu sebelum mendaftarkan wajah.",
            )
        if not self.is_available():
            return FaceEnrollResult(
                ok=False, status="unavailable", uid=uid,
                message="Perangkat/SDK RealSense ID F455 tidak ditemukan.",
            )

        face_id = self.store.make_face_id(uid)
        if self._rsid_py is not None:
            ok, msg = self._enroll_via_py(face_id)
        else:
            ok, msg = self._enroll_via_cli(face_id)

        if not ok:
            return FaceEnrollResult(ok=False, status="error", uid=uid, face_id=face_id, message=msg)

        self.store.set_mapping(face_id=face_id, uid=uid, name=name, consent_accepted=True)
        return FaceEnrollResult(
            ok=True, status="enrolled", uid=uid, face_id=face_id,
            message=f"Wajah berhasil didaftarkan untuk {name or uid}.",
        )

    def authenticate(self) -> FaceAuthResult:
        if not self.is_available():
            return FaceAuthResult(
                status="unavailable",
                message="Perangkat/SDK RealSense ID F455 tidak ditemukan.",
            )

        if self._rsid_py is not None:
            status, face_id, confidence, msg = self._auth_via_py()
        else:
            status, face_id, confidence, msg = self._auth_via_cli()

        if status != "matched":
            return FaceAuthResult(status=status, confidence=confidence, message=msg)

        mapping = self.store.get_by_face_id(face_id)
        if not mapping or not mapping.get("uid"):
            return FaceAuthResult(
                status="unknown",
                face_id=face_id,
                confidence=confidence,
                message="Wajah dikenali perangkat, namun belum terhubung ke peserta terdaftar.",
            )

        return FaceAuthResult(
            status="matched",
            uid=mapping["uid"],
            face_id=face_id,
            confidence=confidence,
            message=f"Wajah cocok ({mapping.get('name') or mapping['uid']}).",
        )

    def unlink(self, uid: str) -> bool:
        removed_fid = self.store.remove_by_uid(uid)
        if removed_fid and self.is_available():
            try:
                if self._rsid_py is not None:
                    self._remove_via_py(removed_fid)
                elif self.cli_path:
                    self._remove_via_cli(removed_fid)
            except Exception:
                pass
        return removed_fid is not None

    # ── rsid_py 0.25.0 transport ──────────────────────────────────────────────

    def _enroll_via_py(self, face_id: str) -> tuple[bool, str]:
        try:
            rsid = self._rsid_py
            with rsid.FaceAuthenticator(self.port or None) as auth:
                status = auth.enroll(user_id=face_id)
                ok = str(status).lower().endswith("ok") or status == getattr(rsid.Status, "Ok", None)
                return ok, f"Enroll status: {status}"
        except Exception as e:
            return False, f"Gagal enroll via rsid_py: {e}"

    def _auth_via_py(self) -> tuple[str, str, float, str]:
        try:
            rsid = self._rsid_py
            matched_id = ""
            with rsid.FaceAuthenticator(self.port or None) as auth:
                res = auth.authenticate()
                if isinstance(res, tuple):
                    status, matched_id = res[0], str(res[1] or "")
                else:
                    status = res
                st_str = str(status).lower()
                if "ok" in st_str and matched_id:
                    return "matched", matched_id, 1.0, "OK"
                if "forbidden" in st_str or "noface" in st_str:
                    return "unknown", "", 0.0, "Wajah tidak dikenali."
                return "error", "", 0.0, f"Status autentikasi F455: {status}"
        except Exception as e:
            return "error", "", 0.0, f"Gagal autentikasi via rsid_py: {e}"

    def _remove_via_py(self, face_id: str):
        rsid = self._rsid_py
        with rsid.FaceAuthenticator(self.port or None) as auth:
            auth.remove_user(face_id)

    # ── rsid-cli interactive transport ────────────────────────────────────────

    def _cli_base_args(self) -> list[str]:
        args = [self.cli_path]
        if self.port:
            args.append(self.port)
        return args

    def _run_cli_session(
        self,
        action_char: str,
        face_id: str = "",
        timeout: float = 25.0,
    ) -> tuple[int, str]:
        """Run CLI session with one automatic retry if Windows COM port is still releasing."""
        rc, out = self._run_cli_session_once(action_char, face_id=face_id, timeout=timeout)
        lower = out.lower()
        if "failed to open serial port" in lower or "failed connecting" in lower:
            time.sleep(1.0)
            rc, out = self._run_cli_session_once(action_char, face_id=face_id, timeout=timeout)
        return rc, out

    def _run_cli_session_once(
        self,
        action_char: str,
        face_id: str = "",
        timeout: float = 25.0,
    ) -> tuple[int, str]:
        """
        Drive rsid-cli.exe interactively via Popen without closing stdin early.
        Waits for '>' menu prompt, sends action, supplies user_id if enrolling,
        waits for completion prompt '>', then sends 'q' to exit cleanly.
        """
        import queue
        import threading

        proc = subprocess.Popen(
            self._cli_base_args(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=0,
            cwd=str(Path(self.cli_path).parent),
        )
        self._active_proc = proc

        char_q: queue.Queue[str | None] = queue.Queue()

        def _reader():
            try:
                while True:
                    ch = proc.stdout.read(1) if proc.stdout else ""
                    if not ch:
                        break
                    char_q.put(ch)
            finally:
                char_q.put(None)

        threading.Thread(target=_reader, daemon=True).start()

        buf: list[str] = []
        deadline = time.monotonic() + timeout

        eof_reached = False

        def _read_until(markers: tuple[str, ...], phase_timeout: float) -> bool:
            nonlocal eof_reached
            end_t = min(deadline, time.monotonic() + phase_timeout)
            while time.monotonic() < end_t:
                rem = max(0.05, end_t - time.monotonic())
                try:
                    ch = char_q.get(timeout=min(0.1, rem))
                except queue.Empty:
                    continue
                if ch is None:
                    eof_reached = True
                    return False
                buf.append(ch)
                tail = "".join(buf[-80:]).lower()
                if any(m in tail for m in markers):
                    return True
            return False

        try:
            # 1. Wait for initial menu prompt '>'
            if not _read_until(("> ", "\n>"), 10.0):
                if eof_reached:
                    try:
                        proc.wait(timeout=1.0)
                    except Exception:
                        pass
                    out = "".join(buf).strip()
                    print(f">>> [FaceID] CLI exited early rc={proc.returncode}\n{out}")
                    return proc.returncode or 1, out
                raise subprocess.TimeoutExpired(self.cli_path, timeout)

            # 2. Send action ('e' or 'a')
            assert proc.stdin is not None
            proc.stdin.write(f"{action_char}\n")
            proc.stdin.flush()

            # 3. If enrolling, wait for User ID prompt then send face_id
            if action_char == "e":
                if not _read_until(("user id", "userid", "enter user", ":"), 5.0):
                    raise subprocess.TimeoutExpired(self.cli_path, timeout)
                buf.clear()
                proc.stdin.write(f"{face_id}\n")
                proc.stdin.flush()
            else:
                buf.clear()

            # 4. Wait for operation to finish and return to '>' prompt
            finished = _read_until(
                ("> ", "\n>", "failed connecting", "failed to open serial port"),
                timeout,
            )
            if not finished:
                raise subprocess.TimeoutExpired(self.cli_path, timeout)

            # Drain a tiny bit more output if any
            time.sleep(0.15)
            while not char_q.empty():
                ch = char_q.get_nowait()
                if ch is None:
                    break
                buf.append(ch)

            # 5. Quit cleanly
            try:
                proc.stdin.write("q\n")
                proc.stdin.flush()
                proc.wait(timeout=3.0)
            except Exception:
                proc.kill()
                try:
                    proc.wait(timeout=1.0)
                except Exception:
                    pass

            out = "".join(buf).strip()
            print(f">>> [FaceID] CLI rc={proc.returncode}\n{out}")
            return proc.returncode or 0, out
        except subprocess.TimeoutExpired:
            proc.kill()
            out = "".join(buf).strip()
            print(f">>> [FaceID] CLI TIMEOUT\n{out}")
            raise
        finally:
            if proc.poll() is None:
                proc.kill()
            if self._active_proc is proc:
                self._active_proc = None

    @staticmethod
    def _last_meaningful_line(out: str, fallback: str) -> str:
        for line in reversed(out.splitlines()):
            s = line.strip()
            if s and s not in (">", "[?] for menu, [q] to quit"):
                return s
        return fallback

    def _enroll_via_cli(self, face_id: str) -> tuple[bool, str]:
        try:
            rc, out = self._run_cli_session("e", face_id=face_id, timeout=25.0)
            lower = out.lower()
            if "failed connecting" in lower or "failed to open serial port" in lower:
                detail = self._last_meaningful_line(out, "Gagal membuka port serial")
                return False, f"Gagal koneksi F455 ({self.port or 'auto'}): {detail}"
            if any(k in lower for k in ("success", "enrolled", "status: ok", "status:ok")):
                return True, "Enroll berhasil"
            if rc == 0 and "error" not in lower and "fail" not in lower and "forbidden" not in lower:
                return True, "Enroll selesai"
            return False, self._last_meaningful_line(out, f"CLI exit {rc}")
        except subprocess.TimeoutExpired:
            return False, "Waktu enroll habis (timeout). Pastikan wajah menghadap F455 lalu coba lagi."
        except Exception as e:
            return False, f"Gagal menjalankan rsid-cli enroll: {e}"

    def _auth_via_cli(self) -> tuple[str, str, float, str]:
        try:
            rc, out = self._run_cli_session("a", timeout=20.0)
            lower = out.lower()
            if "failed connecting" in lower or "failed to open serial port" in lower:
                detail = self._last_meaningful_line(out, "Gagal membuka port serial")
                return "error", "", 0.0, f"Gagal koneksi F455 ({self.port or 'auto'}): {detail}"
            m = re.search(r"(oamp_[A-Za-z0-9_-]+)", out)
            if m:
                return "matched", m.group(1), 1.0, "OK"
            if any(k in lower for k in ("forbidden", "unknown", "not found", "noface", "no face")):
                return "unknown", "", 0.0, "Wajah tidak dikenali."
            if rc != 0 or "status: error" in lower or "failed starting session" in lower:
                return "error", "", 0.0, self._last_meaningful_line(out, f"CLI exit {rc}")
            return "low_confidence", "", 0.0, "Hasil autentikasi tidak meyakinkan."
        except subprocess.TimeoutExpired:
            return "error", "", 0.0, "Waktu scan wajah habis (timeout). Coba arahkan wajah ke F455 lagi."
        except Exception as e:
            return "error", "", 0.0, f"Gagal menjalankan rsid-cli auth: {e}"

    def _remove_via_cli(self, face_id: str):
        # rsid-cli interactive menu only exposes 'd' (Delete all users),
        # so single-user unlink removes the local UID mapping in LocalFaceStore.
        return

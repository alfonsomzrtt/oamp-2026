"""
api/participants.py — participant verification dan result submission.
"""

from __future__ import annotations
import time
import threading
from typing import Callable
from urllib.parse import quote
from config import API_SERVER_URL
from api.client import get, post, save_backup, fire_async


def search_participants(
    query: str,
    limit: int = 10,
    callback: Callable[[bool, list[dict]], None] | None = None,
):
    """
    GET /api/v1/participants/search?q=<query>&limit=<limit> — non-blocking.
    callback(ok: bool, results: list[dict]) dipanggil dari daemon thread.
    """
    cleaned = (query or "").strip()
    if not cleaned or not API_SERVER_URL:
        if callback:
            callback(False if not API_SERVER_URL else True, [])
        return

    bounded_limit = max(1, min(int(limit), 20))
    url = f"{API_SERVER_URL}/api/v1/participants/search?q={quote(cleaned)}&limit={bounded_limit}"

    def _do():
        ok, payload = get(url)
        if not ok:
            if callback:
                callback(False, [])
            return
        if isinstance(payload, dict):
            rows = payload.get("data", [])
        elif isinstance(payload, list):
            rows = payload
        else:
            rows = []
        if not isinstance(rows, list):
            rows = []
        if callback:
            callback(True, [r for r in rows if isinstance(r, dict)])

    threading.Thread(target=_do, daemon=True).start()


def verify(uid: str, callback: Callable[[bool, dict], None]):
    """
    GET /api/v1/participants/uid/{uid} — non-blocking.
    callback(exists: bool, data: dict) dipanggil dari daemon thread.
    """
    if not API_SERVER_URL:
        callback(False, {})
        return

    def _do():
        ok, data = get(f"{API_SERVER_URL}/api/v1/participants/uid/{uid}")
        callback(ok, data)

    threading.Thread(target=_do, daemon=True).start()


def submit_results(uid: str, payload: dict) -> threading.Thread | None:
    """
    POST /api/v1/game/submit dengan retry + local backup.
    Return thread agar caller bisa join() jika perlu.
    Jika tidak ada API_SERVER_URL, simpan lokal dan return None.
    """
    if not API_SERVER_URL:
        save_backup(f"offline_{uid}_{int(time.time())}.json", payload)
        print(f">>> [API] No API_SERVER_URL — saved locally")
        return None

    def _do():
        ok = post(f"{API_SERVER_URL}/api/v1/game/submit", payload, timeout=10)
        if ok:
            print(f">>> [API] Results submitted for UID: {uid}")
        else:
            print(f">>> [API] Submit FAILED — saving locally")
            save_backup(f"failed_{uid}_{int(time.time())}.json", payload)

    t = threading.Thread(target=_do, daemon=True)
    t.start()
    return t


def save_session_locally(payload: dict) -> str:
    """Simpan salinan JSON hasil sesi ke folder results/ untuk semua mode."""
    mode = str(payload.get("mode") or "training").strip() or "training"
    uid = str(payload.get("uid") or "").strip()
    ts = int(time.time())
    filename = f"{mode}_{uid}_{ts}.json" if uid else f"{mode}_{ts}.json"
    save_backup(filename, payload)
    print(f">>> [LOCAL] Session result saved: {filename}")
    return filename


def save_training_locally(payload: dict):
    """Simpan hasil training tanpa UID (anonymous dataset)."""
    save_backup(f"training_{int(time.time())}.json", payload)
    print(">>> [LOCAL] Training result saved")
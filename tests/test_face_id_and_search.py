import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.face_id import LocalFaceStore, RealSenseIDProvider  # noqa: E402
from api import participants as api_participants  # noqa: E402


class TestLocalFaceStoreAndProvider(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store_path = Path(self._tmp.name) / "face_id_map.json"
        self.store = LocalFaceStore(path=self.store_path)

    def tearDown(self):
        self._tmp.cleanup()

    def test_requires_consent(self):
        with self.assertRaises(ValueError):
            self.store.set_mapping("oamp_U1", "U1", "Budi", consent_accepted=False)

    def test_set_get_and_remove_mapping(self):
        fid = self.store.make_face_id("UID-001")
        self.store.set_mapping(fid, "UID-001", "Budi Santoso", consent_accepted=True)

        by_fid = self.store.get_by_face_id(fid)
        self.assertIsNotNone(by_fid)
        self.assertEqual(by_fid["uid"], "UID-001")
        self.assertTrue(by_fid["consent_accepted"])

        by_uid = self.store.get_by_uid("UID-001")
        self.assertIsNotNone(by_uid)
        self.assertEqual(by_uid[0], fid)

        removed = self.store.remove_by_uid("UID-001")
        self.assertEqual(removed, fid)
        self.assertIsNone(self.store.get_by_uid("UID-001"))

    def test_provider_blocks_enroll_without_consent(self):
        provider = RealSenseIDProvider(store=self.store, cli_path="")
        res = provider.enroll(uid="UID-001", name="Budi", consent_given=False)
        self.assertFalse(res.ok)
        self.assertEqual(res.status, "consent_required")


class TestParticipantSearchAPI(unittest.TestCase):
    def test_search_participants_parses_data_and_bounds_limit(self):
        captured = {}
        done = threading.Event()
        result_holder = {}

        def fake_get(url, timeout=5):
            captured["url"] = url
            return True, {"data": [{"uid": "U1", "name": "Budi"}]}

        def cb(ok, rows):
            result_holder["ok"] = ok
            result_holder["rows"] = rows
            done.set()

        with patch.object(api_participants, "API_SERVER_URL", "http://127.0.0.1:8080"):
            with patch.object(api_participants, "get", side_effect=fake_get):
                api_participants.search_participants("budi santoso", limit=99, callback=cb)
                self.assertTrue(done.wait(timeout=2.0))

        self.assertIn("q=budi%20santoso", captured["url"])
        self.assertIn("limit=20", captured["url"])
        self.assertTrue(result_holder["ok"])
        self.assertEqual(result_holder["rows"], [{"uid": "U1", "name": "Budi"}])


if __name__ == "__main__":
    unittest.main()

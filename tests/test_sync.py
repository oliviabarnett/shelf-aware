import hashlib
import io
import json
import tempfile
import unittest
from contextlib import closing, redirect_stderr
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import cv2

from device.burst import write_capture
from fridge_memory.memory import connect, history
from fridge_memory.sync import Relay, RelayPause, sync_once
from tests.frame_fixtures import label_frames


def sample_capture():
    frames = []
    for frame in label_frames():
        ok, jpg = cv2.imencode(".jpg", frame)
        if not ok:
            raise ValueError("JPEG encode failed")
        frames.append(jpg.tobytes())
    out = io.BytesIO()
    write_capture(out, "2026-01-01T12:00:00Z", "right", frames)
    return out.getvalue()


class Inbox:
    def __init__(self, body):
        self.body = body
        self.ids = [hashlib.sha256(body).hexdigest()]
        self.interrupt_ack = True

    def request(self, method, suffix=""):
        if not suffix:
            return json.dumps({"ids": self.ids, "cursor": None}).encode()
        if method == "GET":
            return self.body
        if self.interrupt_ack:
            raise OSError("simulated disconnect during acknowledgement")
        self.ids.remove(suffix[1:])


class SyncTest(unittest.TestCase):
    def test_throttle_mid_batch_stops_requests_and_keeps_retry_time(self):
        relay = Relay("https://example.invalid", "test")
        ids = ["1" * 64, "2" * 64]
        page = io.BytesIO(json.dumps({"ids": ids, "cursor": None}).encode())
        limit = HTTPError(relay.base, 429, "Paused", {"Retry-After": "1200"}, io.BytesIO())
        with patch.object(relay.opener, "open", side_effect=[page, limit]) as opener:
            with tempfile.TemporaryDirectory() as tmp, closing(connect(":memory:")) as db:
                with self.assertRaises(RelayPause) as error:
                    sync_once(db, relay, Path(tmp))
                self.assertEqual(error.exception.seconds, 1200)
                self.assertEqual(opener.call_count, 2)
                self.assertEqual(history(db), [])

    def test_commit_before_ack_and_safe_retry(self):
        inbox = Inbox(sample_capture())
        with tempfile.TemporaryDirectory() as tmp, closing(connect(":memory:")) as db:
            root = Path(tmp)
            with redirect_stderr(io.StringIO()):
                self.assertEqual(sync_once(db, inbox, root), 1)
            row, = history(db)
            self.assertEqual((row["item"], row["result"]), ("milk", "in"))
            self.assertTrue(all((Path(row["source"]) / f).is_file() for f in row["frames"]))
            self.assertEqual(len(inbox.ids), 1)
            inbox.interrupt_ack = False
            self.assertEqual(sync_once(db, inbox, root), 0)
            self.assertEqual(inbox.ids, [])
            self.assertEqual(history(db), [row])

    def test_failed_analysis_and_corrupt_download_stay_queued(self):
        inbox = Inbox(sample_capture())
        inbox.interrupt_ack = False
        with tempfile.TemporaryDirectory() as tmp, closing(connect(":memory:")) as db, redirect_stderr(io.StringIO()):
            with patch("fridge_memory.vision.analyze", side_effect=ValueError("bad frame")):
                self.assertEqual(sync_once(db, inbox, Path(tmp)), 1)
            inbox.body += b"x"
            self.assertEqual(sync_once(db, inbox, Path(tmp)), 1)
            self.assertEqual(len(inbox.ids), 1)
            self.assertEqual(history(db), [])

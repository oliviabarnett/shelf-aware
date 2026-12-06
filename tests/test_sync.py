import hashlib
import io
import json
import tempfile
import unittest
from contextlib import closing, redirect_stderr
from pathlib import Path
from unittest.mock import patch

import cv2

from device.burst import write_capture
from fridge_memory.memory import connect, history
from fridge_memory.sync import sync_once


def sample_capture():
    source = Path(__file__).resolve().parents[1] / "examples" / "01-carton-in.mp4"
    video = cv2.VideoCapture(str(source))
    frames = []
    try:
        for i in range(27):
            ok, frame = video.read()
            if not ok:
                raise ValueError("Incomplete sample video")
            if i % 2 == 0:
                ok, jpg = cv2.imencode(".jpg", frame)
                if not ok:
                    raise ValueError("JPEG encode failed")
                frames.append(jpg.tobytes())
    finally:
        video.release()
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

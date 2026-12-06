import hashlib
import json
import tempfile
import unittest
from contextlib import closing
from itertools import count
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

import cv2
import numpy as np

from fridge_memory.__main__ import main
from fridge_memory.camera import camera_source, deliver_pending, encode_burst, enqueue, motion_bursts
from fridge_memory.memory import connect, inventory
from fridge_memory.sync import MAX_BYTES
from tests.frame_fixtures import label_frames


class CameraTest(unittest.TestCase):
    def test_sources(self):
        self.assertEqual(camera_source("2"), 2)
        for url in ("rtsp://kitchen.local/live", "http://kitchen.local/video.mjpg"):
            self.assertEqual(camera_source(url), url)
        for invalid in ("", "-1", "recording.mp4", "http://"):
            with self.assertRaises(ValueError):
                camera_source(invalid)

    def test_watch_cli_records_a_crossing(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "fridge.sqlite3"
            frames = list(label_frames())
            footage = str(Path(tmp) / "input.avi")
            writer = cv2.VideoWriter(footage, cv2.VideoWriter_fourcc(*"MJPG"), 8, (480, 140))
            self.assertTrue(writer.isOpened())
            try:
                for frame in [frames[0]] * 4 + frames + [frames[0]] * 5:
                    writer.write(frame)
            finally:
                writer.release()

            camera = cv2.VideoCapture(footage)
            with patch("fridge_memory.camera.cv2.VideoCapture", return_value=camera) as open_camera, \
                    patch("fridge_memory.camera.time") as clock:
                clock.monotonic.side_effect = count()
                clock.sleep.side_effect = KeyboardInterrupt
                result = main(["--db", str(db_path), "watch", "--source", "1", "--inside", "left"])

            self.assertEqual(result, 0)
            open_camera.assert_called_once_with(1)
            self.assertFalse(camera.isOpened())
            with closing(connect(db_path, read_only=True)) as db:
                row, = inventory(db)["last_seen_going_out"]
                self.assertEqual(row["item"], "milk")
                self.assertTrue(all((Path(row["source"]) / name).is_file() for name in row["frames"]))

    def test_continuous_motion_requires_quiet_to_rearm(self):
        quiet, left, _, right = label_frames()
        self.assertEqual(list(motion_bursts([quiet] * 40)), [])
        bursts = list(motion_bursts([quiet] + [left, right] * 20 + [quiet] * 5 + [left, right]))
        self.assertEqual([len(frames) for _, frames in bursts], [24, 3])
        for _, frames in bursts:
            self.assertIs(frames[0], quiet)

    def test_large_burst_fits_without_truncating(self):
        noisy = np.random.default_rng(42).integers(0, 256, (480, 640, 3), dtype=np.uint8)
        body = encode_burst("2026-01-01T12:00:00Z", "left", [noisy] * 24)
        self.assertLessEqual(len(body), MAX_BYTES)
        self.assertEqual(len(json.loads(body)["frames"]), 24)

    def test_failed_upload_can_be_retried_after_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            at, frames = next(motion_bursts(label_frames()))
            body = encode_burst(at, "right", frames)
            enqueue(folder, body)
            capture_id = hashlib.sha256(body).hexdigest()
            relay = Mock()
            relay.upload.side_effect = [OSError("offline"), None]
            stopped = Event()
            stopped.set()
            deliver_pending(folder, folder / "unused.db", relay, stopped)
            self.assertEqual((folder / (capture_id + ".json")).read_bytes(), body)
            deliver_pending(folder, folder / "unused.db", relay, stopped)
            self.assertEqual(list(folder.iterdir()), [])
            self.assertEqual(relay.upload.call_count, 2)
            relay.upload.assert_called_with(body, capture_id)

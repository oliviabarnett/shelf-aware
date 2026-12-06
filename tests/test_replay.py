import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import cv2

from fridge_memory.memory import connect, history, inventory, record
from fridge_memory.vision import analyze, source_files
from tests.frame_fixtures import label_frames


EARLY = "2026-01-01T12:00:00Z"
LATE = "2026-01-01T13:00:00Z"


def write_video(path, positions, label="MILK"):
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 6, (480, 140))
    if not writer.isOpened():
        raise RuntimeError("Could not open temporary test video")
    try:
        for frame in label_frames(positions, label):
            writer.write(frame)
    finally:
        writer.release()
    return path


class ReplayTest(unittest.TestCase):
    def test_retries_delayed_arrival_and_uncertain_passes(self):
        with tempfile.TemporaryDirectory() as tmp, closing(connect(":memory:")) as db:
            root = Path(tmp)
            entering = write_video(root / "in.avi", (80, 240, 400))
            leaving = write_video(root / "out.avi", (400, 240, 80))
            departure = record(db, leaving, "right", LATE)
            arrival = record(db, entering, "right", EARLY)
            self.assertEqual((arrival["item"], arrival["result"]), ("milk", "in"))
            self.assertEqual(departure["result"], "out")
            self.assertEqual(len(arrival["frames"]), 3)
            self.assertEqual(arrival, record(db, entering, "right", EARLY))
            with self.assertRaises(ValueError):
                record(db, entering, "left", EARLY)
            for name, label in (("blank", ""), ("unrecognized", "TEST")):
                clip = write_video(root / f"{name}.avi", (80, 240, 400), label)
                row = record(db, clip, "right", LATE)
                self.assertEqual((row["result"], row["item"]), ("uncertain", None))
            self.assertEqual(len(history(db)), 4)
            snapshot = inventory(db)
            self.assertEqual(snapshot["last_seen_going_in"], [])
            self.assertEqual(snapshot["last_seen_going_out"], [departure])
            self.assertEqual(len(snapshot["uncertain_observation_ids"]), 2)

    def test_numbered_frames_opposite_mount_and_reversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for index, frame in enumerate(label_frames()):
                self.assertTrue(cv2.imwrite(str(folder / f"{index:03}.png"), frame))
            result, item, _, frames = analyze(folder, source_files(folder), "left")
            self.assertEqual((result, item), ("out", "milk"))
            self.assertEqual(len(frames), 3)
            self.assertTrue(all((folder / ref).is_file() for ref in frames))
            (folder / "004.png").write_bytes((folder / frames[0]).read_bytes())
            self.assertEqual(analyze(folder, source_files(folder), "left")[0], "uncertain")


if __name__ == "__main__":
    unittest.main()

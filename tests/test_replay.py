import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import cv2

from fridge_memory.memory import connect, history, inventory, record
from fridge_memory.vision import analyze, source_files


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
EARLY = "2026-01-01T12:00:00Z"
LATE = "2026-01-01T13:00:00Z"


class ReplayTest(unittest.TestCase):
    def test_retries_delayed_arrival_and_uncertain_passes(self):
        with closing(connect(":memory:")) as db:
            departure = record(db, EXAMPLES / "03-carton-out.mp4", "right", LATE)
            arrival = record(db, EXAMPLES / "01-carton-in.mp4", "right", EARLY)
            self.assertEqual((arrival["item"], arrival["result"]), ("milk", "in"))
            self.assertEqual(departure["result"], "out")
            self.assertEqual(len(arrival["frames"]), 3)
            self.assertEqual(arrival, record(db, EXAMPLES / "01-carton-in.mp4", "right", EARLY))
            with self.assertRaises(ValueError):
                record(db, EXAMPLES / "01-carton-in.mp4", "left", EARLY)
            for name in ("02-empty-hand.mp4", "04-hidden-label.mp4"):
                row = record(db, EXAMPLES / name, "right", LATE)
                self.assertEqual((row["result"], row["item"]), ("uncertain", None))
            self.assertEqual(len(history(db)), 4)
            snapshot = inventory(db)
            self.assertEqual(snapshot["last_seen_going_in"], [])
            self.assertEqual(snapshot["last_seen_going_out"], [departure])
            self.assertEqual(len(snapshot["uncertain_observation_ids"]), 2)

    def test_numbered_frames_opposite_mount_and_reversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            video = cv2.VideoCapture(str(EXAMPLES / "01-carton-in.mp4"))
            self.addCleanup(video.release)
            for index in range(27):
                ok, frame = video.read()
                self.assertTrue(ok)
                if index % 2 == 0:
                    self.assertTrue(cv2.imwrite(str(folder / f"{index:03}.png"), frame))
            result, item, _, frames = analyze(folder, source_files(folder), "left")
            self.assertEqual((result, item), ("out", "milk"))
            self.assertEqual(len(frames), 3)
            self.assertTrue(all((folder / ref).is_file() for ref in frames))
            (folder / "028.png").write_bytes((folder / frames[0]).read_bytes())
            self.assertEqual(analyze(folder, source_files(folder), "left")[0], "uncertain")


if __name__ == "__main__":
    unittest.main()

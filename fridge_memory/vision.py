"""Read one short, fixed-camera pass. The inside of the fridge is a configured side."""

import csv
import hashlib
import io
import math
import re
import shutil
import subprocess
from collections import defaultdict

import cv2


FOOD_WORDS = set("butter cheese cream eggs hummus juice milk spinach tofu yogurt".split())
IMAGE_TYPES = {".jpg", ".jpeg", ".png"}


def source_files(source):
    if source.is_dir():
        files = sorted(p for p in source.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_TYPES)
        if len(files) < 3:
            raise ValueError("Provide at least three numbered JPEG or PNG frames.")
        return files
    if not source.is_file():
        raise ValueError(f"Capture does not exist: {source}")
    return [source]


def digest_files(files):
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.stat().st_size.to_bytes(8, "big"))
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(65536), b""):
                digest.update(chunk)
    return digest.hexdigest()


def read_frames(source, files):
    if source.is_dir():
        for path in files:
            image = cv2.imread(str(path))
            if image is None:
                raise ValueError(f"Unreadable image: {path.name}")
            yield path.name, image
        return

    video = cv2.VideoCapture(str(source))
    try:
        if not video.isOpened():
            raise ValueError(f"Could not open video: {source}")
        fps = video.get(cv2.CAP_PROP_FPS)
        if not math.isfinite(fps) or fps <= 0:
            raise ValueError("Video frame rate is unavailable. Use a numbered frame folder.")
        stride = max(1, round(fps / 6))
        frame = 0
        while video.grab():
            if frame % stride == 0:
                ok, image = video.retrieve()
                if not ok:
                    raise ValueError(f"Could not decode video frame {frame}.")
                yield f"frame {frame} ({frame / fps:.2f}s)", image
            frame += 1
    finally:
        video.release()


def moving_labels(image, mask, box):
    # Only read the active region. Check each word's pixels too, since a
    # stationary shelf label can sit between two moving fingers.
    x, y, w, h = box
    left, top = max(0, x - 12), max(0, y - 12)
    patch = image[top:y + h + 12, left:x + w + 12]
    ok, png = cv2.imencode(".png", patch)
    if not ok:
        raise ValueError("Could not encode the label crop.")
    result = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "11", "tsv"],
        input=png.tobytes(), capture_output=True, timeout=20,
    )
    if result.returncode:
        raise ValueError("Tesseract failed: " + result.stderr.decode(errors="replace").strip())
    for row in csv.DictReader(io.StringIO(result.stdout.decode()), delimiter="\t", quoting=csv.QUOTE_NONE):
        word = re.sub(r"^[^a-z]+|[^a-z]+$", "", row["text"].casefold())
        if word not in FOOD_WORDS or float(row["conf"]) < 70:
            continue
        x0, y0 = left + int(row["left"]), top + int(row["top"])
        w0, h0 = int(row["width"]), int(row["height"])
        pixels = mask[y0:y0 + h0, x0:x0 + w0]
        if pixels.size and cv2.countNonZero(pixels) / pixels.size >= 0.45:
            yield word, (x0 + w0 / 2) / image.shape[1]


def analyze(source, files, inside):
    if shutil.which("tesseract") is None:
        raise ValueError("Install Tesseract with English language data to analyze frames.")
    background = None
    tracks = defaultdict(list)
    movement = []
    moving_previous_frame = False
    motion_runs = 0
    wide_change = False
    ambiguous_labels = False
    frame_count = 0
    for ref, image in read_frames(source, files):
        frame_count += 1
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        if background is None:
            background = gray
            continue
        if gray.shape != background.shape:
            raise ValueError("All frames in one capture must have the same dimensions.")
        mask = cv2.inRange(cv2.absdiff(gray, background), 32, 255)
        mask = cv2.medianBlur(mask, 5)
        fraction = cv2.countNonZero(mask) / mask.size
        if fraction < 0.003:
            moving_previous_frame = False
            continue
        if not moving_previous_frame:
            motion_runs += 1
        moving_previous_frame = True
        movement.append(ref)
        if fraction > 0.55:
            wide_change = True
            continue
        seen = set()
        for word, position in moving_labels(image, mask, cv2.boundingRect(mask)):
            if word in seen:
                ambiguous_labels = True
            seen.add(word)
            side = "left" if position < 0.4 else "right" if position > 0.6 else "middle"
            tracks[word].append((side, ref))

    if frame_count < 3:
        raise ValueError("The capture needs at least three sampled frames.")
    if not movement:
        return "quiet", None, "No substantial movement detected.", []
    evidence = list(dict.fromkeys([movement[0], movement[-1]]))
    if wide_change:
        return "uncertain", None, "A broad scene change obscured the crossing.", evidence
    if motion_runs > 1:
        return "uncertain", None, "Separate movements appeared in the same capture.", evidence
    if len(tracks) == 1 and not ambiguous_labels:
        word, readings = next(iter(tracks.items()))
        side_changes = []
        for side, ref in readings:
            if side != "middle" and (not side_changes or side != side_changes[-1][0]):
                side_changes.append((side, ref))
        # Require a reading between the two edges. Two stationary cartons
        # revealed in succession on opposite shelves aren't a trajectory.
        if len(side_changes) == 2:
            start, end = side_changes
            between = readings[readings.index(start) + 1:readings.index(end)]
            middle = next((ref for side, ref in between if side == "middle"), None)
            if middle:
                direction = "in" if end[0] == inside else "out"
                return direction, word, f"Tracked the label '{word}' across the opening.", [start[1], middle, end[1]]
    return "uncertain", None, "Movement without one readable food label crossing once.", evidence

"""Watch a fixed OpenCV camera and deliver motion-triggered bursts."""

import hashlib
import io
import os
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from urllib.parse import urlsplit

import cv2

from device.burst import CaptureSizeError, write_capture
from .memory import connect, record
from .sync import Relay, RelayPause, SYNC_ERRORS, save_frames


def camera_source(value):
    if value.isascii() and value.isdecimal() and int(value) < 2**31:
        return int(value)
    url = urlsplit(value)
    if url.scheme in {"rtsp", "rtsps", "http", "https"} and url.hostname:
        return value
    raise ValueError("Use a camera index such as 0 or an RTSP/HTTP camera stream URL.")


def sampled_frames(camera):
    # Keep reading between samples so live stream buffers don't drift behind.
    next_sample = 0
    while True:
        if not camera.grab():
            return
        now = time.monotonic()
        if now < next_sample:
            continue
        ok, frame = camera.retrieve()
        if not ok or frame is None:
            return
        next_sample = now + 0.12
        scale = min(640 / frame.shape[1], 480 / frame.shape[0])
        if scale < 1:
            frame = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        yield frame


def motion_bursts(frames):
    previous = thumbnail = None
    burst = []
    quiet = 0
    armed = True
    for frame in frames:
        small = cv2.cvtColor(cv2.resize(frame, (96, 72), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        if previous is None or frame.shape != previous.shape:
            burst = []
            armed = True
            quiet = 0
        else:
            change = cv2.absdiff(small, thumbnail)
            moving = cv2.countNonZero(cv2.inRange(change, 18, 255)) >= 0.005 * small.size
            quiet = 0 if moving else quiet + 1
            if moving and armed:
                captured_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                burst = [previous]
                armed = False
            if burst:
                burst.append(frame)
                if quiet >= 3 or len(burst) >= 24:
                    yield captured_at, burst
                    burst = []
            if quiet >= 3:
                armed = True
        previous, thumbnail = frame, small
    if len(burst) >= 3:
        yield captured_at, burst


def jpeg_frames(frames, quality):
    for frame in frames:
        ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not ok:
            raise ValueError("Could not encode camera frame.")
        yield jpg.tobytes()


def encode_burst(captured_at, inside, frames):
    # Lower JPEG quality for noisy, high-resolution feeds if the relay's size
    # limit would otherwise cut off the end of the crossing.
    for quality in (80, 55, 30, 15):
        out = io.BytesIO()
        try:
            count = write_capture(out, captured_at, inside, jpeg_frames(frames, quality))
        except CaptureSizeError:
            continue
        if count == len(frames):
            return out.getvalue()
    raise ValueError("Camera burst exceeds relay size limits.")


def enqueue(folder, body):
    capture_id = hashlib.sha256(body).hexdigest()
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp) / "body"
        path.write_bytes(body)
        path.replace(folder / (capture_id + ".json"))


def deliver_pending(folder, db_path, relay, stopped):
    while True:
        finishing = stopped.is_set()
        delay = 1
        for path in sorted(folder.glob("*.json")):
            try:
                body = path.read_bytes()
                if relay is not None:
                    relay.upload(body, path.stem)
                else:
                    dest, inside, at = save_frames(body, path.stem, folder.parent)
                    with closing(connect(str(db_path))) as db:
                        row = record(db, dest, inside, at, capture_id=path.stem)
                    print(f"Recorded observation #{row['id']} ({row['result']}).", flush=True)
                path.unlink(missing_ok=True)
            except SYNC_ERRORS as exc:
                if isinstance(exc, FileNotFoundError) and not path.exists():
                    continue  # Another watcher delivered it first.
                print(f"Capture {path.stem[:12]} queued for retry: {exc}", file=sys.stderr)
                delay = exc.seconds if isinstance(exc, RelayPause) else 10
                if relay is not None and isinstance(exc, OSError):
                    break
        if finishing:
            return
        stopped.wait(delay)


def watch(source, inside, db_path, use_relay):
    source = camera_source(source)
    relay = None
    destination = str(db_path.resolve())
    if use_relay:
        relay = Relay(os.getenv("FRIDGE_RELAY_URL", ""), os.getenv("FRIDGE_UPLOAD_TOKEN", ""),
                      token_env="FRIDGE_UPLOAD_TOKEN")
        destination = relay.base

    # Keep pending uploads separate from local recordings and other destinations.
    key = hashlib.sha256(destination.encode()).hexdigest()[:16]
    folder = db_path.resolve().parent / "captures" / (".pending-" + key)
    folder.mkdir(parents=True, exist_ok=True)
    stopped = Event()
    connected_before = False
    with ThreadPoolExecutor(max_workers=1) as worker:
        delivery = worker.submit(deliver_pending, folder, db_path, relay, stopped)
        try:
            while True:
                camera = cv2.VideoCapture(source)
                try:
                    if camera.isOpened():
                        print("Watching camera. Press Ctrl-C to stop.", flush=True)
                        connected_before = True
                        for at, frames in motion_bursts(sampled_frames(camera)):
                            enqueue(folder, encode_burst(at, inside, frames))
                            if delivery.done():
                                delivery.result()
                    elif not connected_before:
                        raise ValueError("Could not open camera. Check the source and camera permissions.")
                finally:
                    camera.release()
                print("Camera disconnected. Reconnecting in 3 seconds.", file=sys.stderr)
                time.sleep(3)
        finally:
            stopped.set()
            delivery.result()

"""Pull complete captures, persist their evidence and observation, then acknowledge."""

import base64
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .memory import record, timestamp


MAX_BYTES = 2 * 1024 * 1024
CAPTURE_ID = re.compile(r"[0-9a-f]{64}")
SYNC_ERRORS = (OSError, ValueError, HTTPException, sqlite3.Error, subprocess.TimeoutExpired)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class RelayPause(OSError):
    def __init__(self, seconds):
        self.seconds = seconds
        super().__init__(f"Relay paused. Retry in {seconds} seconds.")


class Relay:
    def __init__(self, url, token, *, token_env="FRIDGE_SYNC_TOKEN"):
        parsed = urlsplit(url)
        local = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if not parsed.hostname or (parsed.scheme != "https" and not local):
            raise ValueError("Set FRIDGE_RELAY_URL to the HTTPS Worker URL (HTTP works on localhost).")
        if not token:
            raise ValueError(f"Set {token_env} to the corresponding relay secret.")
        self.base = url.rstrip("/") + "/v1/captures"
        self.token = token
        self.opener = build_opener(NoRedirect)
        self.opener.addheaders = [("User-Agent", "Shelf-Aware/1")]

    def open(self, req):
        try:
            return self.opener.open(req, timeout=30)
        except HTTPError as exc:
            if exc.code == 429 or (exc.code == 503 and exc.headers.get("Retry-After")):
                delay = exc.headers.get("Retry-After", "")
                exc.close()
                seconds = min(86400, max(1, int(delay))) if delay.isdecimal() else 60
                raise RelayPause(seconds) from exc
            raise

    def request(self, method, suffix=""):
        req = Request(self.base + suffix, method=method, headers={"Authorization": "Bearer " + self.token})
        with self.open(req) as response:
            body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise ValueError("Relay response exceeds the capture size limit.")
            return body

    def upload(self, body, capture_id):
        req = Request(self.base, data=body, headers={
            "Authorization": "Bearer " + self.token, "Content-Type": "application/json",
        })
        with self.open(req) as response:
            if response.status != 201 or json.loads(response.read(1024)) != {"id": capture_id}:
                raise ValueError("Relay did not acknowledge this capture.")


def save_frames(body, capture_id, root):
    if hashlib.sha256(body).hexdigest() != capture_id:
        raise ValueError("Downloaded capture did not match its ID.")
    data = json.loads(body)
    if not isinstance(data, dict) or data.get("version") != 1 or data.get("inside") not in ("left", "right"):
        raise ValueError("Invalid capture metadata.")
    if not isinstance(data.get("captured_at"), str):
        raise ValueError("Missing capture time.")
    at = timestamp(data["captured_at"])
    frames = data.get("frames")
    if not isinstance(frames, list) or not 3 <= len(frames) <= 30:
        raise ValueError("Expected 3 to 30 JPEG frames.")
    root.mkdir(parents=True, exist_ok=True)
    dest = root / capture_id
    with tempfile.TemporaryDirectory(dir=root) as temp:
        staging = Path(temp) / "frames"
        staging.mkdir()
        for i, encoded in enumerate(frames):
            if not isinstance(encoded, str):
                raise ValueError("Invalid frame encoding.")
            jpeg = base64.b64decode(encoded, validate=True)
            if not jpeg.startswith(b"\xff\xd8\xff") or not jpeg.endswith(b"\xff\xd9"):
                raise ValueError("Incomplete JPEG.")
            (staging / f"{i:03}.jpg").write_bytes(jpeg)
        try:
            staging.rename(dest)
        except OSError:
            # Another poller or an earlier attempt may have installed this immutable capture.
            if not dest.is_dir() or sorted(p.name for p in dest.iterdir()) != sorted(p.name for p in staging.iterdir()):
                raise
            if any((dest / p.name).read_bytes() != p.read_bytes() for p in staging.iterdir()):
                raise ValueError("Local evidence differs from the downloaded capture.")
    return dest, data["inside"], at


def sync_once(db, relay, root):
    cursor = None
    failures = 0
    while True:
        query = "?" + urlencode({"cursor": cursor}) if cursor else ""
        page = json.loads(relay.request("GET", query))
        if not isinstance(page, dict) or not isinstance(page.get("ids"), list):
            raise ValueError("Invalid relay listing.")
        for capture_id in page["ids"]:
            if not isinstance(capture_id, str) or not CAPTURE_ID.fullmatch(capture_id):
                raise ValueError("Invalid capture ID in relay listing.")
            path = "/" + capture_id
            try:
                try:
                    body = relay.request("GET", path)
                except HTTPError as exc:
                    if exc.code == 404:  # Already acknowledged by another poller.
                        continue
                    raise
                dest, inside, at = save_frames(body, capture_id, root)
                row = record(db, dest, inside, at, capture_id=capture_id)
                relay.request("DELETE", path)
                print(f"Synced {capture_id[:12]} as observation #{row['id']} ({row['result']}).", flush=True)
            except RelayPause:
                raise
            except SYNC_ERRORS as exc:
                print(f"Capture {capture_id[:12]}: {exc}", file=sys.stderr, flush=True)
                failures += 1
        cursor = page.get("cursor")
        if not cursor:
            return failures


def sync(db, db_path, interval):
    relay = Relay(os.getenv("FRIDGE_RELAY_URL", ""), os.getenv("FRIDGE_SYNC_TOKEN", ""))
    root = Path(db_path).resolve().parent / "captures"
    if interval is not None and interval < 1:
        raise ValueError("--every must be a positive number of seconds.")
    while True:
        delay = interval
        try:
            failures = sync_once(db, relay, root)
        except SYNC_ERRORS as exc:
            if interval is None:
                raise
            print(f"Sync: {exc}", file=sys.stderr, flush=True)
            if isinstance(exc, RelayPause):
                delay = max(interval, exc.seconds)
        else:
            if interval is None:
                return int(failures > 0)
        time.sleep(delay)

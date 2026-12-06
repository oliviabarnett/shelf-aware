import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def timestamp(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("Include the time zone in the capture time (for example 2026-01-01T12:00:00Z).")
    return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")


def connect(path, read_only=False):
    if read_only:
        target = Path(path).resolve()
        if not target.is_file():
            raise ValueError(f"No saved memory at {target}. Replay a capture into this database first.")
        db = sqlite3.connect(target.as_uri() + "?mode=ro", uri=True, timeout=10)
        db.row_factory = sqlite3.Row
        return db
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("""
        CREATE TABLE IF NOT EXISTS observations (
            id INTEGER PRIMARY KEY,
            digest TEXT NOT NULL UNIQUE,
            captured_at TEXT NOT NULL,
            source TEXT NOT NULL,
            inside TEXT NOT NULL,
            result TEXT NOT NULL,
            item TEXT,
            reason TEXT NOT NULL,
            frames TEXT NOT NULL
        )
    """)
    return db


def unpack(row):
    record = dict(row)
    record.pop("digest")
    record["frames"] = json.loads(record["frames"])
    return record


def record(db, source, inside, captured_at, *, capture_id=None):
    from .vision import analyze, digest_files, source_files

    captured_at = timestamp(captured_at)
    source = source.resolve()
    files = source_files(source)
    # The relay ID covers capture time and orientation as well as the images.
    digest = "relay:" + capture_id if capture_id is not None else digest_files(files)
    select = "SELECT * FROM observations WHERE digest = ?"
    row = db.execute(select, (digest,)).fetchone()
    if row is None:
        result, item, reason, frames = analyze(source, files, inside)
        with db:
            db.execute("""
                INSERT INTO observations (digest, captured_at, source, inside, result, item, reason, frames)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(digest) DO NOTHING
            """, (digest, captured_at, str(source), inside, result, item, reason, json.dumps(frames)))
            row = db.execute(select, (digest,)).fetchone()
    if row["inside"] != inside or row["captured_at"] != captured_at:
        raise ValueError("These frames already have a different capture time or inside direction in this database.")
    return unpack(row)


def history(db):
    return [unpack(row) for row in db.execute("SELECT * FROM observations ORDER BY captured_at, id")]


def inventory(db):
    latest = {}
    uncertain = []
    for row in history(db):
        if row["result"] in ("in", "out"):
            latest[row["item"]] = row
        elif row["result"] == "uncertain":
            uncertain.append(row["id"])
    return {
        "last_seen_going_in": [latest[item] for item in sorted(latest) if latest[item]["result"] == "in"],
        "last_seen_going_out": [latest[item] for item in sorted(latest) if latest[item]["result"] == "out"],
        "uncertain_observation_ids": uncertain,
    }

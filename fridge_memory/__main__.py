import argparse
import json
import sqlite3
import subprocess
import sys
from http.client import HTTPException
from contextlib import closing
from pathlib import Path

from .memory import connect, history, inventory, record


ROOT = Path(__file__).resolve().parent.parent


def show_record(row):
    subject = f"{row['item']} {row['result']}" if row["item"] else row["result"]
    print(f"#{row['id']}  {subject}  |  {row['reason']}")
    if row["frames"]:
        print(f"    {Path(row['source']).name} · " + " → ".join(row["frames"]))


def show_inventory(snapshot):
    for key, title in [("last_seen_going_in", "Last seen going in"), ("last_seen_going_out", "Last seen going out")]:
        items = ", ".join(f"{r['item']} (#{r['id']})" for r in snapshot[key])
        print(f"{title}: {items or 'nothing recorded'}")
    print(f"Uncertain observations: {len(snapshot['uncertain_observation_ids'])}")


def demo():
    samples = sorted((ROOT / "examples").glob("*.mp4"))
    if not samples:
        raise ValueError("The example videos are missing from the checkout.")
    print("Illustrated replay · inside is on the right · temporary memory\n")
    with closing(connect(":memory:")) as db:
        for index, source in enumerate(samples):
            row = record(db, source, "right", f"2026-01-01T12:{index:02d}:00Z")
            show_record(row)
            show_inventory(inventory(db))
            print()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Remember food seen crossing a fridge opening.")
    parser.add_argument("--db", default=".fridge/memory.sqlite3", help="local SQLite database path")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("demo", help="replay the included examples in a temporary database")
    run = sub.add_parser("replay", help="analyze a short video or a directory of numbered frames")
    run.add_argument("source", type=Path)
    run.add_argument("--inside", choices=["left", "right"], required=True, help="inside in camera coordinates")
    run.add_argument("--at", required=True, help="original capture time in ISO 8601 with time zone")
    pull = sub.add_parser("sync", help="import pending MEMENTO captures from the private relay")
    pull.add_argument("--every", type=int, metavar="SECONDS", help="keep polling at this interval")
    for command, help_text in [("inventory", "query the latest sightings"), ("history", "inspect the evidence")]:
        sub.add_parser(command, help=help_text).add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "demo":
            demo()
            return 0
        with closing(connect(args.db, read_only=args.command in ("inventory", "history"))) as db:
            if args.command == "replay":
                show_record(record(db, args.source, args.inside, args.at))
            elif args.command == "sync":
                from .sync import sync
                return sync(db, args.db, args.every)
            elif args.command == "history":
                rows = history(db)
                if args.json:
                    print(json.dumps(rows, indent=2))
                elif rows:
                    for row in rows:
                        print(row["captured_at"])
                        show_record(row)
                else:
                    print("No observations yet.")
            else:
                snapshot = inventory(db)
                if args.json:
                    print(json.dumps(snapshot, indent=2))
                else:
                    show_inventory(snapshot)
    except (ValueError, OSError, HTTPException, sqlite3.Error, subprocess.TimeoutExpired, ImportError) as exc:
        print(f"Shelf-Aware: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

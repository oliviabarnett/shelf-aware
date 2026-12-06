"""Exercise the real Worker and sync CLI against an isolated local R2 emulator."""

import hashlib
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_sync import sample_capture


def check():
    payload = sample_capture()
    upload, sync = secrets.token_hex(16), secrets.token_hex(16)
    with tempfile.TemporaryDirectory() as tmp:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        env = dict(os.environ, WRANGLER_SEND_METRICS="false", WRANGLER_LOG_PATH=tmp,
                   FRIDGE_RELAY_URL=url, FRIDGE_SYNC_TOKEN=sync)
        wrangler = ROOT / "relay/node_modules/.bin/wrangler"
        command = [str(wrangler), "dev", "--local", "--ip", "127.0.0.1", "--port", str(port),
                   "--inspector-port", "0", "--persist-to", tmp, "--var", "UPLOAD_TOKEN:" + upload,
                   "--var", "SYNC_TOKEN:" + sync, "--show-interactive-dev-session=false"]
        proc = subprocess.Popen(command, cwd=ROOT / "relay", env=env, start_new_session=True)

        def request(method, key, body=None, suffix=""):
            req = Request(url + "/v1/captures" + suffix, data=body, method=method,
                          headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
            try:
                with urlopen(req, timeout=5) as response:
                    return response.status, response.read()
            except HTTPError as exc:
                return exc.code, exc.read()

        try:
            for _ in range(100):
                if proc.poll() is not None:
                    raise RuntimeError("Local Worker exited during startup")
                try:
                    if request("GET", sync)[0] == 200:
                        break
                except URLError:
                    pass
                time.sleep(0.2)
            else:
                raise RuntimeError("Local Worker did not start")

            db = Path(tmp) / "memory.sqlite3"
            cli = [sys.executable, "-m", "fridge_memory", "--db", str(db)]
            assert request("GET", upload)[0] == 401
            assert request("POST", sync, payload)[0] == 401
            assert request("POST", upload, b"{}")[0] == 400
            capture_id = hashlib.sha256(payload).hexdigest()
            for _ in range(2):
                status, body = request("POST", upload, payload)
                assert status == 201 and json.loads(body)["id"] == capture_id
            assert request("DELETE", upload, suffix="/" + capture_id)[0] == 401
            assert json.loads(request("GET", sync)[1])["ids"] == [capture_id]
            subprocess.run(cli + ["sync"], env=env, cwd=ROOT, check=True)
            assert json.loads(request("GET", sync)[1])["ids"] == []
            assert request("POST", upload, payload)[0] == 201
            subprocess.run(cli + ["sync"], env=env, cwd=ROOT, check=True)
            rows = json.loads(subprocess.check_output(cli + ["history", "--json"], cwd=ROOT))
            inv = json.loads(subprocess.check_output(cli + ["inventory", "--json"], cwd=ROOT))
            assert len(rows) == 1 and rows == inv["last_seen_going_in"] and rows[0]["item"] == "milk"
            print("Verified camera payload → Worker → R2 → sync → SQLite → inventory, including retry.")
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=10)


if __name__ == "__main__":
    check()

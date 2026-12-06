"""Exercise the real Worker and sync CLI against an isolated local R2 emulator."""

import hashlib
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import cycle
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Thread
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_sync import sample_capture
from fridge_memory.camera import jpeg_frames
from tests.frame_fixtures import label_frames


def check_capacity(request, upload, sync, payload):
    capture = json.loads(payload)
    captures = []
    for i in range(252):
        at = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=i)
        capture["captured_at"] = at.strftime("%Y-%m-%dT%H:%M:%SZ")
        captures.append(json.dumps(capture).encode())

    def post(body):
        return request("POST", upload, body)[0]

    with ThreadPoolExecutor(max_workers=6) as clients:
        statuses = list(clients.map(post, captures))
    assert statuses.count(201) == 250 and statuses.count(429) == 2
    accepted = captures[statuses.index(201)]
    rejected = captures[statuses.index(429)]
    assert post(accepted) == 201
    assert request("DELETE", sync, suffix="/" + hashlib.sha256(accepted).hexdigest())[0] == 204
    assert post(rejected) == 201


def check_network_camera(cli, env, request, sync):
    """Serve live MJPEG to the watch CLI, then import its upload on the Mini."""
    blank, left, middle, right = jpeg_frames(label_frames(), 85)

    class CameraFeed(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.end_headers()
            try:
                for frame in cycle([blank] * 8 + [left, middle, right] + [blank] * 4):
                    header = f"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: {len(frame)}\r\n\r\n"
                    self.wfile.write(header.encode() + frame + b"\r\n")
                    time.sleep(0.16)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), CameraFeed) as camera:
        thread = Thread(target=camera.serve_forever)
        thread.start()
        try:
            stream = f"http://127.0.0.1:{camera.server_port}/stream"
            proc = subprocess.Popen(cli + ["watch", "--source", stream, "--inside", "left", "--relay"],
                                    cwd=ROOT, env=env)
            try:
                for _ in range(100):
                    if proc.poll() is not None:
                        raise RuntimeError("Network camera watcher exited")
                    if json.loads(request("GET", sync)[1])["ids"]:
                        break
                    time.sleep(0.2)
                else:
                    raise RuntimeError("Network camera did not upload a capture")
            finally:
                if proc.poll() is None:
                    proc.send_signal(signal.SIGINT)
                proc.wait(timeout=10)
        finally:
            camera.shutdown()
            thread.join()
    subprocess.run(cli + ["sync"], env=env, cwd=ROOT, check=True)
    inv = json.loads(subprocess.check_output(cli + ["inventory", "--json"], cwd=ROOT))
    assert inv["last_seen_going_out"][0]["item"] == "milk"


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
            check_network_camera(cli, dict(env, FRIDGE_UPLOAD_TOKEN=upload), request, sync)
            check_capacity(request, upload, sync, payload)
            print("Verified MEMENTO payload and live network stream through relay, sync and inventory.")
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=10)


if __name__ == "__main__":
    check()

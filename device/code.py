"""CircuitPython program for the Adafruit MEMENTO. Run from CIRCUITPY/code.py."""

import binascii
import gc
import io
import os
import time

import adafruit_ntp
import adafruit_pycamera
import adafruit_requests
import displayio
import espcamera
import jpegio
import rtc
import socketpool
import ssl
import storage
import wifi

from burst import write_capture


RELAY = os.getenv("FRIDGE_RELAY_URL", "").rstrip("/")
TOKEN = os.getenv("FRIDGE_UPLOAD_TOKEN", "")
INSIDE = os.getenv("FRIDGE_INSIDE", "right")
if not RELAY.startswith("https://") or not TOKEN or INSIDE not in ("left", "right"):
    raise ValueError("Set the HTTPS relay URL, upload token and inside direction in settings.toml")

camera = adafruit_pycamera.PyCamera()
queue = None
if camera.sdcard is not None:
    try:
        storage.getmount("/sd")
        if "fridge-queue" not in os.listdir("/sd"):
            os.mkdir("/sd/fridge-queue")
        queue = "/sd/fridge-queue"
    except (OSError, RuntimeError, ValueError) as exc:
        print("SD queue unavailable, using RAM:", exc)

camera.camera.reconfigure(
    pixel_format=espcamera.PixelFormat.JPEG,
    frame_size=espcamera.FrameSize.VGA if queue else espcamera.FrameSize.QVGA,
    grab_mode=espcamera.GrabMode.LATEST,
)
camera.effect = 0
camera.autofocus()
decoder = jpegio.JpegDecoder()
thumb = displayio.Bitmap(camera.camera.width // 8, camera.camera.height // 8, 65536)
pool = socketpool.SocketPool(wifi.radio)
session = adafruit_requests.Session(pool, ssl.create_default_context())
ntp = adafruit_ntp.NTP(pool, tz_offset=0)


def connect_wifi():
    if not wifi.radio.connected:
        wifi.radio.connect(os.getenv("CIRCUITPY_WIFI_SSID"), os.getenv("CIRCUITPY_WIFI_PASSWORD"), timeout=5)


def utc_now():
    t = time.localtime()
    return "%04d-%02d-%02dT%02d:%02d:%02dZ" % (t[0], t[1], t[2], t[3], t[4], t[5])


def picture():
    jpeg = camera.camera.take(1)
    if jpeg is None:
        raise RuntimeError("Camera timed out")
    return jpeg


def signature(jpeg):
    decoder.open(jpeg)
    decoder.decode(thumb, scale=3)
    samples = bytearray()
    for y in range(thumb.height // 24, thumb.height, thumb.height // 12):
        for x in range(thumb.width // 32, thumb.width, thumb.width // 16):
            p = thumb[x, y]  # Green channel in JPEG decoder's byte-swapped RGB565 output.
            samples.append(((p & 7) << 3) | (p >> 13))
    return samples


def take_burst(before, trigger):
    yield before
    yield trigger
    for _ in range(14):
        time.sleep(0.12)
        yield picture()


class RelayPause(RuntimeError):
    def __init__(self, seconds):
        self.seconds = seconds
        super().__init__("Relay paused for %s seconds" % seconds)


def upload(stream):
    connect_wifi()
    stream.seek(0)
    with session.post(
        RELAY + "/v1/captures", data=stream, timeout=15, allow_redirects=False,
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + TOKEN,
                 "User-Agent": "Shelf-Aware/1"},
    ) as response:
        if response.status_code in (429, 503):
            delay = response.headers.get("retry-after", "60")
            raise RelayPause(max(1, min(86400, int(delay))) if delay.isdigit() else 60)
        if response.status_code != 201:
            raise RuntimeError("Relay HTTP %s" % response.status_code)


def upload_oldest():
    names = sorted(name for name in os.listdir(queue) if name.endswith(".json"))
    if names:
        path = queue + "/" + names[0]
        with open(path, "rb") as saved:
            upload(saved)
        os.remove(path)
        return True
    return False


# After the first time sync, the running RTC keeps timestamps through network outages.
while True:
    try:
        connect_wifi()
        rtc.RTC().datetime = ntp.datetime
        break
    except (OSError, RuntimeError, ArithmeticError) as exc:
        print("Waiting for Wi-Fi and UTC clock:", exc)
        camera.display_message("Waiting for clock", scale=2)
        time.sleep(5)

pending = None
previous = None
previous_grid = None
settle_frames = 0
next_upload = 0
camera.display_message("Watching", color=0x66FF88, scale=2)
while True:
    try:
        now = time.monotonic()
        if now >= next_upload:
            retry_delay = 5
            try:
                if queue and upload_oldest():
                    previous = None
                elif pending is not None:
                    upload(pending)
                    pending.close()
                    pending = None
            except RelayPause as exc:
                retry_delay = exc.seconds
                print("Fridge capture:", exc)
            finally:
                # Leave time to capture on SD even if reconnecting used the whole timeout.
                next_upload = time.monotonic() + retry_delay
        if pending is not None:
            time.sleep(0.2)
            continue
        jpeg = picture()
        grid = signature(jpeg)
        changed = previous is not None and sum(abs(a - b) >= 6 for a, b in zip(previous_grid, grid)) >= 6
        if changed and settle_frames == 0:
            at = utc_now()
            frames = take_burst(previous, jpeg)
            if queue:
                partial = queue + "/writing.tmp"
                with open(partial, "wb") as out:
                    write_capture(out, at, INSIDE, frames)
                suffix = binascii.hexlify(os.urandom(6)).decode("ascii")
                os.rename(partial, queue + "/" + at.replace(":", "") + "-" + suffix + ".json")
            else:
                out = io.BytesIO()
                write_capture(out, at, INSIDE, frames, limit=192 * 1024)
                pending = out
            previous = None
            settle_frames = 3
            gc.collect()
        else:
            if settle_frames:
                settle_frames = 3 if changed else settle_frames - 1
            previous = bytes(jpeg)
            previous_grid = grid
        time.sleep(0.12)
    except (OSError, RuntimeError, ValueError, MemoryError, adafruit_requests.OutOfRetries) as exc:
        print("Fridge capture:", exc)
        previous = None
        gc.collect()
        time.sleep(0.5)

# Shelf-Aware

Shelf-Aware reads food labels as they cross a fixed camera’s view of your fridge. It saves sightings in SQLite so you can ask your bot “What’s in there?” or “What can I make?”

## Run locally

Use Python 3.9+ and Tesseract 5 with English support. On macOS, run these commands from the repo root.

```sh
brew install tesseract
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Use a webcam index like `0` or a stream URL like `rtsp://camera.local/live`. HTTP MJPEG streams also work. Set `--inside` to the direction food moves going in.

```sh
.venv/bin/python -m fridge_memory watch --source 0 --inside right
```

For a recording, start with a clear view and include one crossing. Use its capture time.

```sh
.venv/bin/python -m fridge_memory replay recording.mp4 --inside right --at 2026-01-01T12:00:00Z
.venv/bin/python -m fridge_memory inventory
```

## Use a remote camera

For a camera on another network, deploy the private Cloudflare R2 inbox from `relay/`. Use a different random secret for each token.

The relay stops at 10,000 R2 operations per UTC day and pauses new uploads at 250 pending captures (500 MiB maximum). Use Workers Free with R2 Standard. These limits cover traffic through this relay.

```sh
npm ci
npx wrangler login
npx wrangler r2 bucket create shelf-aware-inbox
npx wrangler deploy
npx wrangler secret put UPLOAD_TOKEN
npx wrangler secret put SYNC_TOKEN
```

**Webcam or network stream.** On the camera host, set `FRIDGE_RELAY_URL` and `FRIDGE_UPLOAD_TOKEN`, then add `--relay` to `watch`. Other senders can use the same [JPEG burst format](device/burst.py).

**MEMENTO.** Install CircuitPython 10+ and run `circup install adafruit_pycamera adafruit_requests adafruit_ntp`. Save the settings template as `CIRCUITPY/settings.toml` with your Wi-Fi, Worker URL, upload token, and inward direction. Copy `device/burst.py` and `device/code.py` to `CIRCUITPY/`. For optional FAT32 microSD storage, create `CIRCUITPY/sd/`. [Board setup](https://learn.adafruit.com/memento-camera-quick-start-guide/install-circuitpython) · [Settings template](device/settings.toml.example)

**Mac mini or laptop.** Set `FRIDGE_RELAY_URL` and `FRIDGE_SYNC_TOKEN` in the environment. Start sync from the repo root.

```sh
.venv/bin/python -m fridge_memory sync --every 15
```

**OpenClaw (optional).** Copy `skills/fridge-memory` into your bot workspace’s `skills/` folder. Set `FRIDGE_REPO` to the checkout’s absolute path in the bot’s environment. The bot can then read sightings and ask for confirmation when it matters. [OpenClaw skill](skills/fridge-memory/SKILL.md)

[MIT License](LICENSE)

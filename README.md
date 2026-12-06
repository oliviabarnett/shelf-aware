# Shelf-Aware

Shelf-Aware remembers food seen entering or leaving your fridge, so you can ask your bot “What’s in there?” or “What can I make?”

A motion-triggered Adafruit MEMENTO sends photos to a private Cloudflare inbox. A Mac mini or laptop reads the labels with Tesseract and stores sightings in SQLite. The devices can use different Wi-Fi networks.

The prototype recognizes a few English food labels. Unclear crossings, quantities, and expiry dates stay unknown. Kitchen performance is untested.

## Try it with a video

Use Python 3.9+ and Tesseract 5 with English support. On macOS, run these commands from the repo root.

```sh
brew install tesseract
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Record one crossing from a fixed camera, starting with a clear view of the opening. Set the inward direction and capture time.

```sh
.venv/bin/python -m fridge_memory replay recording.mp4 --inside right --at 2026-01-01T12:00:00Z
.venv/bin/python -m fridge_memory inventory
```

## Connect a camera

**Relay.** From `relay/`, deploy the Worker to a Cloudflare account with R2 enabled. Use a different random secret for each token.

```sh
npm ci
npx wrangler login
npx wrangler r2 bucket create shelf-aware-inbox
npx wrangler deploy
npx wrangler secret put UPLOAD_TOKEN
npx wrangler secret put SYNC_TOKEN
```

**MEMENTO.** Install CircuitPython 10+ and run `circup install adafruit_pycamera adafruit_requests adafruit_ntp`. Save the settings template as `CIRCUITPY/settings.toml` with your Wi-Fi, Worker URL, upload token, and inward direction. Copy `device/burst.py` and `device/code.py` to `CIRCUITPY/`. For optional FAT32 microSD storage, create `CIRCUITPY/sd/`. [Board setup](https://learn.adafruit.com/memento-camera-quick-start-guide/install-circuitpython) · [Settings template](device/settings.toml.example)

**Mac mini or laptop.** Set `FRIDGE_RELAY_URL` and `FRIDGE_SYNC_TOKEN` in the environment. Start sync from the repo root.

```sh
.venv/bin/python -m fridge_memory sync --every 15
```

**OpenClaw (optional).** Copy `skills/fridge-memory` into your bot workspace’s `skills/` folder. Set `FRIDGE_REPO` to the checkout’s absolute path in the bot’s environment. The bot can then read sightings and ask for confirmation when it matters. [OpenClaw skill](skills/fridge-memory/SKILL.md)

[MIT License](LICENSE)

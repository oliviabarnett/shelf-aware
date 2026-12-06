# Shelf-Aware

Shelf-Aware keeps a local history of food seen entering or leaving a fridge. A MEMENTO camera can send a burst of images to a private inbox. A Mac mini or laptop collects the images and records what it could identify, when it happened, and which frames support the observation. You can also try it with a local video.

## Run the replay

Use Python 3.9 or newer and Tesseract 5 with English language data. On a Mac with Homebrew, run these commands in the project directory.

```sh
brew install tesseract
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m fridge_memory demo
```

On Linux, install the distribution's Tesseract OCR package and English language data, then run the three Python commands above. The demo works offline after installation. It uses a temporary database.

The four illustrated clips in [examples](examples/) show a carton entering, an empty hand passing, the carton leaving, and a package with a hidden label. The recognizer processes their pixels. It should remember milk after the first two clips and report milk last seen leaving after the third and fourth. The two unlabeled movements stay in the history as uncertain. These illustrations exercise the software. Accuracy on actual kitchen footage is still an open question.

## How the pieces fit

1. **The reader** samples videos at about six frames per second or reads every image in a frame folder. It compares frames against the initial clear view, reads moving labels with Tesseract, and looks for the same food word moving from one side through the middle to the other side. The operator sets which side leads into the fridge. See [vision.py](fridge_memory/vision.py).
2. **The memory** saves each observation in SQLite with the original capture time, local source path and evidence frame references. Importing the same capture twice is idempotent. Captures can arrive out of order. The latest sighting of each food category drives the inventory. Quantities and expiry dates are unknown. See [memory.py](fridge_memory/memory.py).
3. **The query command** lets a person or bot ask for inventory or inspect the underlying history. A bot can use the JSON output and ask about an uncertain observation when it becomes relevant. See [the command-line interface](fridge_memory/__main__.py).

The [MEMENTO program](device/code.py) triggers on movement and uploads ordered JPEGs. The [Cloudflare Worker](relay/worker.js) stores a complete capture in a private R2 bucket. The [sync command](fridge_memory/sync.py) checks the downloaded bytes against the capture ID, saves the JPEGs, commits the observation, and then removes the remote copy. Retries reuse the same observation. Your bot can query the Mini locally with `inventory --json`. An optional [OpenClaw skill](skills/fridge-memory/SKILL.md) teaches the bot how to answer from those sightings.

## Connect a camera and a Mini

### 1. Private inbox

On a computer with Node.js and npm, use your Cloudflare account with R2 enabled. Run these commands from the project root to deploy your own Worker. The R2 bucket uses its default private access.

```sh
cd relay
npm ci
npx wrangler login
npx wrangler r2 bucket create shelf-aware-inbox
npx wrangler deploy
npx wrangler secret put UPLOAD_TOKEN
npx wrangler secret put SYNC_TOKEN
```

Use two different randomly generated secrets. The camera gets the upload secret. The Mini gets the sync secret. Save the deployed HTTPS Worker URL for both. The Worker refuses requests until both secrets are configured. [Cloudflare R2 bindings](https://developers.cloudflare.com/r2/api/workers/workers-api-reference/).

### 2. MEMENTO

Install CircuitPython 10 or newer for the Adafruit MEMENTO. Once `CIRCUITPY` is mounted, save any existing camera program you want to keep. Install current libraries from the matching bundle using `circup install adafruit_pycamera adafruit_requests adafruit_ntp`. Keep PyCamera's included autofocus binary in its library folder. [Adafruit board installation](https://learn.adafruit.com/memento-camera-quick-start-guide/install-circuitpython), [CircUp](https://github.com/adafruit/circup).

Copy the values from [settings.toml.example](device/settings.toml.example) into `CIRCUITPY/settings.toml` with your Wi-Fi credentials, Worker URL and upload secret. Set `FRIDGE_INSIDE` to the side an item moves toward when it goes into the fridge, as seen by the camera. Copy [burst.py](device/burst.py) and then [code.py](device/code.py) to the root of `CIRCUITPY`.

With a FAT32 microSD card, create the `sd` folder on `CIRCUITPY` for the mount point and insert the card with the board powered off. The camera writes 640×480 bursts to `/sd/fridge-queue`. A completed file survives a reboot and is removed after the relay accepts it. With no card it uses a smaller 320×240 burst and holds one pending capture in RAM, pausing until upload succeeds. Power loss clears RAM. [Adafruit SD setup](https://learn.adafruit.com/adafruit-memento-camera-board/circuitpython-memento-starter-projects).

On boot the device waits for Wi-Fi and a UTC clock from NTP. After that initial sync it can timestamp captures through an outage. Aim the camera at a fixed opening. It watches a small preview for motion, saves the preceding frame and trigger frame, then takes up to 14 more frames. Capture pauses during upload. Motion sensitivity, transfer time and recognition under kitchen lighting still need a physical trial.

### 3. Mini

Install the Python dependencies and Tesseract as for the replay. Set `FRIDGE_RELAY_URL` and `FRIDGE_SYNC_TOKEN` in the Mini's environment. From the project root, use a persistent database path.

```sh
.venv/bin/python -m fridge_memory --db .fridge/memory.sqlite3 sync --every 15
```

The command stays in the foreground. Use `sync` without `--every` to drain the inbox once. The Mini stores the evidence in a `captures/` folder beside the database. A failed capture stays in the inbox for retry. The camera and Mini can use different networks.

### Optional OpenClaw skill

On the Mini, add the checkout's absolute `skills` directory to OpenClaw's `skills.load.extraDirs`, or copy `skills/fridge-memory` into the bot workspace's `skills/` directory. Set `FRIDGE_REPO` to the absolute checkout path in the environment where the bot's `exec` tool runs. If sync uses a custom database, set `FRIDGE_DB` there to the same absolute database path. The tool needs access to the checkout, its Python environment and the database. The skill uses only the read-only inventory and history commands.

Run `openclaw skills list` to check discovery, then try “What can I make with what's in my fridge?” in the bot. [OpenClaw skill configuration](https://docs.openclaw.ai/tools/skills-config).

## Try a persistent inventory

```sh
.venv/bin/python -m fridge_memory replay examples/01-carton-in.mp4 --inside right --at 2026-01-01T12:00:00Z
.venv/bin/python -m fridge_memory inventory
.venv/bin/python -m fridge_memory replay examples/03-carton-out.mp4 --inside right --at 2026-01-01T13:00:00Z
.venv/bin/python -m fridge_memory inventory --json
.venv/bin/python -m fridge_memory history --json
```

The default database is `.fridge/memory.sqlite3` under the working directory. For a bot on the Mini, use the same absolute database path for imports and queries, e.g. `python -m fridge_memory --db /path/to/memory.sqlite3 inventory --json` from the checkout. Both query commands open the database read-only. Each result links back to a local file and specific frames. Keep the source clips available to inspect that evidence.

For your own recording, start with a clear, stationary view of the opening and include one pass. Replace the example path with your video or a directory of zero-padded JPEG or PNG frames in chronological order. Give the capture time with its time zone. Set `--inside left` for the opposite camera orientation. The replay currently recognizes large, readable English labels for butter, cheese, cream, eggs, hummus, juice, milk, spinach, tofu and yogurt. Brief or obscured crossings can be missed. A printed food word can also be an ingredient on a different product.

## Recognition tools

OpenCV handles video decoding and foreground detection. Tesseract supplies the text and its position in the frame. Both are available locally under Apache 2.0 for the versions used here. This gives us an inspectable first result and specific frames to compare when testing a different recognizer. [OpenCV foreground detection](https://docs.opencv.org/4.x/d1/dc5/tutorial_background_subtraction.html), [OpenCV license](https://opencv.org/license/), [Tesseract manual](https://tesseract-ocr.github.io/tessdoc/).

For loose produce and covered labels, the next candidate is Qwen3-VL-4B-Instruct. It supports image and video inputs and has Apache-2.0 weights. Ollama distributes a roughly 3.3 GB quantization and supports GPU acceleration on Apple Silicon. Model size on disk differs from runtime memory use. Before adopting it, compare item **and** direction on the same real clips, count empty-hand false additions, and measure processing time on the target Mini. A model should be able to return “unknown” for an opaque container. [Qwen model card](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct), [Ollama model](https://ollama.com/library/qwen3-vl:4b), [Ollama on macOS](https://docs.ollama.com/macos).

## Development

```sh
.venv/bin/python -m unittest discover -s tests
```

The included demo clips can be regenerated with `.venv/bin/python examples/generate.py`. Project code and original example illustrations are available under the [MIT License](LICENSE).

For a transport test, run `npm ci --prefix relay` and then `.venv/bin/python tests/relay_roundtrip.py` from the root. This starts a temporary local Cloudflare Worker and R2 emulator, submits a payload produced by the camera's encoder, and runs the Mini's sync and inventory commands. The test uses temporary credentials and stops the emulator when finished.

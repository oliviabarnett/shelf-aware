---
name: fridge-memory
description: Answer questions about what's in the user's fridge, when an item was last seen, and what meals they could make from recorded sightings.
---

# Shelf-Aware

For inventory or meal questions, use `exec` on the Mini to read the current sightings.

```sh
cd "${FRIDGE_REPO:?Set FRIDGE_REPO to the Shelf-Aware checkout}" && .venv/bin/python -m fridge_memory --db "${FRIDGE_DB:-.fridge/memory.sqlite3}" inventory --json
```

Use `last_seen_going_in` as likely ingredients. A food in `last_seen_going_out` was last seen leaving. Quantities and expiry dates are unknown. If both lists are empty, say there are no identified sightings yet. If the query fails, tell the user the fridge memory is unavailable.

For questions about timing, a previous sighting, or why you think an item is there, read the history.

```sh
cd "${FRIDGE_REPO:?Set FRIDGE_REPO to the Shelf-Aware checkout}" && .venv/bin/python -m fridge_memory --db "${FRIDGE_DB:-.fridge/memory.sqlite3}" history --json
```

Use `captured_at` for the time of the sighting. Match an observation by `id` when explaining its evidence. Unknown movements alone tell you nothing about a specific ingredient.

For meals, lead with a suggestion supported by the sightings. Ask one specific question only when the uncertainty changes the answer. If eggs and cheddar were seen going in, suggest an omelet. Ask whether there's spinach left only if the meal depends on it.

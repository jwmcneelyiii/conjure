---
name: playwright-check
description: Run the automated Playwright component sweep against the local Conjure dev server — both render paths (JS canvas/Live + Python-emitted built code), all style presets, full interaction gauntlet. Use when the user says "check that with playwright", "run the sweep", "playwright check", or wants renderer/preset/UI changes verified end-to-end. Handles token refresh by prompting the user for a fresh conjure_token.
---

# Playwright component sweep

End-to-end verification of the deterministic renderers using the tooling in
`~/Documents/envisiondata/conjure-pw-tools/` (venv + scripts + `.token`,
machine-local, NOT in this repo). What it covers per run:

- All component kinds on the design canvas AND the Live iframe (JS renderer),
  across every style preset (default + classic/professional/midnight/glass/
  brutalist/steampunk).
- The Python-emitted code path (build via `/conjure/generate`, persist code,
  force the legacy eval path).
- Interactions: inline row edit **actually saves** (network-asserted), row
  click + row button drive selection/Detail sync, tabs, modal open/close,
  filter narrowing, sticky table header.
- Console errors, uncaught page errors, and every HTTP ≥400 response.

## Preflight (in order)

1. **Server up**: `curl -s http://localhost:8000/health` → expect 200.
   If down, ask the user to start uvicorn — NEVER start it yourself.
2. **Token valid**: decode the JWT `sub` from
   `~/Documents/envisiondata/conjure-pw-tools/.token`, then
   `curl -s -o /dev/null -w "%{http_code}" -H "Cookie: conjure_token=$TOK" http://localhost:8000/conjure/users/<sub>/pages`.
   Anything but 200 (or a body saying "Token expired" on a POST) → **prompt
   the user to paste a fresh conjure_token JWT** (they copy it from the
   browser's cookie), then write it VERBATIM with `printf '%s'` to the
   `.token` file (no trailing newline). Tokens live 24h.
   Do NOT proceed with a stale token — GETs can pass caches and mask expiry;
   the failure then surfaces mid-run as confusing mutation errors.
3. **Fresh emitter code loaded**: if `src/conjure/wireframe_render.py`,
   `src/data/router.py`, or other server-side files changed since uvicorn
   started, remind the user to restart (uvicorn runs `--reload`, but confirm
   rather than assume). `wireframe_render.js` / `index.html` / `public.html`
   changes need no restart — but built pages need a rebuild, which the py
   sweep does automatically.

## Run

```bash
# 1. Regenerate the mega-wireframe (validates through the real Pydantic models).
#    Discover the uploads connection id via
#    GET /conjure/available-connections/<sub>  (name "Uploads").
poetry run python scripts/build_sweep_wireframe.py \
  --conn <uploads-conn-id> --table uploads.jim_volcanic_eruptions \
  --out <scratchpad>/sweep_wireframe.json

# 2. JS-renderer sweep (7 presets × canvas + Live + interactions on glass):
cd ~/Documents/envisiondata/conjure-pw-tools
venv/bin/python scripts/component_sweep.py .token <scratchpad>/sweep_wireframe.json

# 3. Python-emitter sweep (build → persist code → legacy path + same checks):
venv/bin/python scripts/component_sweep.py .token <scratchpad>/sweep_wireframe.json py
```

Run both in the background; they take a few minutes. Screenshots and
`sweep_report.json` land in `conjure-pw-tools/shots/`.

## Triage rules (learned the hard way)

- **Canvas "MISSING" for table/cards/kanban/detail/tabs/filterBar is probe
  noise** — canvas ComponentCard mocks carry no cj id attributes; canvas
  presence is asserted via screenshots only. The sweep script already skips
  these; don't re-add the check.
- `[BABEL]` console messages in the designer are known noise.
- Any ≥400 response from `/data/*` is a REAL bug until proven otherwise —
  emitted fetches never check `.ok`, so the sweep's network listener is the
  only thing that sees them. The historical bug class here: wrong verb
  (PATCH vs PUT) and write URLs built from a cell's empty inherited source
  instead of the parent's binding.
- The sweep pages (`component-sweep`, `component-sweep-py`) are disposable
  fixtures; they may be deleted and will be recreated.
- Fix real findings, re-run until clean, then report: findings fixed,
  what's verified green, screenshots worth eyeballing.

## Scope adaptation

If the user asked to check something SPECIFIC (a component kind, a preset, a
page of theirs), do the general sweep AND extend coverage: add the case to
`scripts/build_sweep_wireframe.py` (keep it — coverage compounds) or write a
one-off probe script in `conjure-pw-tools/scripts/` following the house
conventions (token file arg, localhost:8000, `pg.frames[-1]` after clicking
Live).

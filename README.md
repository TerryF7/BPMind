# DraftMind

[简体中文](README.zh-CN.md)

A draft simulator for Honor of Kings (mainland China) using the 2026 KPL rules. Supports BO1, BO3, BO5 and BO7, global BP, side swaps and game recaps.

## Run locally

Requires Node.js 22.13 or later and `uv`. Run from the repository root on macOS, Linux or WSL.

```sh
uv run --no-project --python 3.12 scripts/sync_heroes.py
cd web
npm ci
npm run dev
```

Once the dev server is running, open [http://127.0.0.1:5173/](http://127.0.0.1:5173/). Local use requires no API key.

## Test and build

Run the following commands from `web/`.

```sh
npm test
npm run build
```

The build output is written to `web/dist/`.

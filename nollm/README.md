# No-LLM token-safe review

Side-by-side verification of a token-safe Docling extraction against its immutable source PDF.

The default run is the 50-page infertility-services coverage policy. Override it with the absolute
path to another canonical run:

```bash
export NOLLM_RUN_ROOT=/absolute/path/to/batch-20261009-token-safe
```

## Development

In terminal one:

```bash
cd /Users/dc/geha/nollm
/Users/dc/geha/.venv/bin/python -m uvicorn server:app --host 127.0.0.1 --port 4191
```

In terminal two:

```bash
cd /Users/dc/geha/nollm
npm run dev
```

Open <http://127.0.0.1:4173/>.

## Production-style local server

```bash
cd /Users/dc/geha/nollm
npm run build
/Users/dc/geha/.venv/bin/python -m uvicorn server:app --host 127.0.0.1 --port 4191
```

Open <http://127.0.0.1:4191/>.

The browser receives only files from the selected run. The server validates page ranges and does
not modify the source run.

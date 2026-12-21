| Layer  | Directory   | Notes                                                              |
| ------ | ----------- | ------------------------------------------------------------------ |
| Bronze | `raw/`      | Immutable source PDFs, checked by SHA-256.                         |
| Silver | `runs/`     | Append-only working output, one isolated directory per run.        |
| Gold   | `reviewed/` | Production layer. Only `src/promote_run.py` writes here.           |

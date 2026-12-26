# LLM ReAct HTML→PNG Loop

The **ReAct** (Reason + Act) loop used in the `argon-graph-self-correction` runs. An LLM reasons about a figure from its PNG, acts by producing an HTML spec, the output is validated against native PDF evidence, and the cycle repeats.

---

## The Loop at a Glance

```
┌──────────────────────────────────────────────────────────────────────────┐
│                     LLM REACT HTML→PNG LOOP                              │
│                                                                          │
│  ITERATION 0                          ITERATION 1          ITERATION N   │
│  ─────────────                         ────────────          ──────────   │
│                                                                          │
│  ┌─────────────────────────┐                                                  │
│  │ 1. RE (Reason)          │                                                  │
│  │    LLM: gemini-4-argon  │                                                  │
│  │                         │                                                  │
│  │  Input:                 │                                                  │
│  │  • figure-01-fig1.png   │                                                  │
│  │    (the figure crop)    │                                                  │
│  │  • native-evidence.json │                                                  │
│  │    (ground-truth text   │                                                  │
│  │     from PDF in box)    │                                                  │
│  │  • page context         │                                                  │
│  │                         │                                                  │
│  │  Output: spec JSON      │                                                  │
│  │  • figure_id, label     │                                                  │
│  │  • title, question      │                                                  │
│  │  • box_px (bounding box)│                                                  │
│  │  • chart_type           │                                                  │
│  │  • series (colors)      │                                                  │
│  │  • categories + values  │                                                  │
│  │  • annotations          │                                                  │
│  │                         │                                                  │
│  │  Saved as:              │                                                  │
│  │  spec-iteration-00.json │                                          │
│  │  (author: gemini-4-argon)                                         │
│  └───────────┬─────────────┘                                                  │
│              │                                                                │
│              ▼                                                                │
│  ┌─────────────────────────┐                                                  │
│  │ 2. ACT (Act)            │                                                  │
│  │    Render spec → HTML   │                                                  │
│  │                         │                                                  │
│  │  spec-iteration-00.json│                                                  │
│  │       │                 │                                                  │
│  │       ▼                 │                                                  │
│  │  [renderer]             │                                                  │
│  │       │                 │                                                  │
│  │       ▼                 │                                                  │
│  │  iteration-00.html      │                                                  │
│  │  (8,086 bytes)          │                                                  │
│  │                         │                                                  │
│  │       │                 │                                                  │
│  │       ▼                 │                                                  │
│  │  [page render]          │                                                  │
│  │  (PyMuPDF: source.pdf   │                                                  │
│  │   page 4 → PNG, or      │                                                  │
│  │   spec box crop → PNG)  │                                                  │
│  │       │                 │                                                  │
│  │       ▼                 │                                                  │
│  │  iteration-00.png       │                                                  │
│  │  (85,159 bytes)         │                                                  │
│  │                         │                                                  │
│  │  NOTE: byte-identical   │                                                  │
│  │  across all 4 iterations│                                                  │
│  │  (MD5: e583e7eae8... for│                                                  │
│  │   PNG; 3de8352d... for  │                                                  │
│  │   HTML). Renderer either                                      │
│  │  ignores box_pt or      │                                                  │
│  │  wasn't re-run per iter.                                     │
│  └───────────┬─────────────┘                                                  │
│              │                                                                │
│              ▼                                                                │
│  ┌─────────────────────────┐                                                  │
│  │ 3. VALIDATE             │                                                  │
│  │    Compare HTML vs      │                                                  │
│  │    native evidence      │                                                  │
│  │                         │                                                  │
│  │  native-evidence-00.json│                                                  │
│  │  (pymupdf_native_words_ │                                                  │
│  │   centred_in_box)       │                                                  │
│  │       │                 │                                                  │
│  │       ▼                 │                                                  │
│  │  verify_figure()        │                                                  │
│  │  (in figure_specs.py)   │                                                  │
│  │       │                 │                                                  │
│  │       ▼                 │                                                  │
│  │  review-history.json    │                                                  │
│  │  (errors per iteration) │                                                  │
│  │                         │                                                  │
│  │  Iteration 0 verdict:   │                                                  │
│  │  "mismatch"             │                                                  │
│  │  12 missing_text errors │                                                  │
│  │  1 chart_data error     │                                                  │
│  │  (43 native words in    │                                                  │
│  │   box; many not in HTML)                                        │
│  │                         │                                                  │
│  │  Iteration 1 verdict:   │                                                  │
│  │  "mismatch"             │                                                  │
│  │  2 missing_text errors  │                                                  │
│  │  (box moved; 53 native  │                                                  │
│  │   words; fewer missing) │                                                  │
│  │                         │                                                  │
│  │  Iteration 2 verdict:   │                                                  │
│  │  "mismatch"             │                                                  │
│  │  12 missing_text again  │                                                  │
│  │  (box moved back; 21    │                                                  │
│  │   native words)         │                                                  │
│  └───────────┬─────────────┘                                                  │
│              │                                                                │
│              ▼                                                                │
│  ┌─────────────────────────┐                                                  │
│  │ 4. FEEDBACK → LOOP      │                                                  │
│  │    If verdict != pass,  │                                                  │
│  │    feed errors to LLM   │                                                  │
│  │    for next iteration   │                                                  │
│  │                         │                                                  │
│  │  review-history.json    │                                                  │
│  │  errors → LLM prompt    │                                                  │
│  │       │                 │                                                  │
│  │       ▼                 │                                                  │
│  │  ← back to step 1       │                                                  │
│  │  (next iteration)       │                                                  │
│  │                         │                                                  │
│  │  spec-iteration-01.json │                                                  │
│  │  spec-iteration-02.json │                                                  │
│  │  spec-iteration-03.json │                                                  │
│  │  (box_pt changes each   │                                                  │
│  │   iteration as LLM      │                                                  │
│  │   tries to fix box)     │                                                  │
│  └─────────────────────────┘                                                  │
│                                                                          │
│  KEY FINDINGS:                                                           │
│  • Specs ARE different across iterations (box_pt moves)                │
│  • HTML/PNG are byte-IDENTICAL (renderer ignores box_pt or            │
│    wasn't re-run)                                                       │
│  • Native evidence IS different (box changes → different words         │
│    extracted)                                                           │
│  • Validation catches the mismatch every time                          │
│  • LLM moves the box but the rendered output never reflects it         │
└──────────────────────────────────────────────────────────────────────────┘
```

---

## The ReAct Interaction (spec-generation-raw.json)

The LLM interaction is logged in `spec-generation-raw.json`:

```
{
  "model": "gemini-4-argon",
  "status": "completed",
  "usage": {
    "total_tokens": 2894,
    "input_tokens_by_modality": [
      {"modality": "text",  "tokens": 1015},   ← context + prompt
      {"modality": "image", "tokens": 1102}    ← figure PNG
    ],
    "output_tokens_by_modality": [
      {"modality": "text", "tokens": 777}      ← spec JSON output
    ]
  },
  "steps": [
    {"type": "thought"},                          ← LLM reasons
    {"type": "model_output",                       ← LLM outputs spec
     "content": [{"text": "{\n  \"figure_id\": ...}", "type": "text"}]
    }
  ]
}
```

The LLM receives:
- **Image**: the figure PNG (`figure-01-fig1.png`, 692×820px)
- **Text**: context (page number, native evidence, instructions)

The LLM outputs a full spec JSON with figure structure, box, series, categories, values, and annotations — all in one turn.

---

## The Validation (review-history.json)

Each iteration produces a validation entry:

```
Iteration 0:
  verdict: "mismatch"
  errors:
    - category: "missing_text"
      source_evidence: "Native PDF words in box: 43 distinct"
      html_evidence: "Companies plan to offer more benefits in five years."
      correction: "Words not printed inside the figure box:
                   ['plan', 'offer', 'years']"
    - category: "chart_data"
      source_evidence: "Printed percentages: ['57%']"
      html_evidence: "Spec percentages: ['1%', '3%', ..., '67%', '7%']"
      correction: "not printed in PDF: {'7%': 1, '6%': 1, ...}"

Iteration 1:
  verdict: "mismatch"
  errors:
    - category: "missing_text"
      source_evidence: "Native PDF words in box: 53 distinct"
      html_evidence: "Figure 1"
      correction: "Words not printed: ['figure', '1']"
    - category: "missing_text"
      source_evidence: "Native PDF words in box: 53 distinct"
      html_evidence: "Companies plan to offer more benefits in five years."
      correction: "Words not printed: ['companies', 'plan', 'to', 'offer']"

Iteration 2:
  verdict: "mismatch"
  errors: (12 missing_text again — box regressed)
```

The validation checks:
1. **missing_text**: words in the HTML that aren't in the native PDF words inside the box (the HTML claims text that isn't actually printed there)
2. **chart_data**: percentages in the spec that don't match what's printed in the PDF

---

## Where the Code Lives

| Component | Location |
|---|---|
| LLM spec generation (Re) | `spec-generation-raw.json` — logged LLM interaction; model: `gemini-4-argon` |
| Spec iterations | `spec-iteration-00.json` through `spec-iteration-03.json` |
| Native evidence (ground truth) | `native-evidence-00.json` through `native-evidence-03.json` — `pymupdf_native_words_centred_in_box` |
| HTML render (Act) | `iteration-00.html` through `iteration-03.html` — **byte-identical** (MD5 `3de8352ddada6cb17c3cecc4c6b3a7a9`) |
| PNG render (Act) | `iteration-00.png` through `iteration-03.png` — **byte-identical** (MD5 `e583e7eae840bbdddef11e4111f88e86`) |
| Validation | `review-history.json` — `verify_figure()` in `figure_specs.py` |
| Figure renderer | `/Users/dc/geha/crawl_dir/src/pipeline/figure_specs.py` — `render_figure()`, `_render_vbar()`, etc. |
| Native evidence function | `/Users/dc/geha/crawl_dir/src/pipeline/figure_specs.py` — `native_box_evidence()` |

---

## The Broken Link

The critical finding: **the rendered HTML and PNG never change across iterations**, even though the specs (and native evidence) do.

```
spec-iteration-00.json box_pt: [17.2, 198, 202, 364.8]   ← left side
spec-iteration-03.json box_pt: [198, 18, 366, 202]        ← top-right
HTML/PNG: IDENTICAL across all 4 iterations
```

This means either:
1. The renderer uses a **fixed crop** (not the spec's `box_pt`) — so moving the box in the spec doesn't move it in the output
2. The renderer **wasn't re-run** for each iteration — the HTML/PNG from iteration 0 was reused

The native evidence **does** change (different box → different words extracted), so the validation correctly reports mismatches. But the LLM's box corrections never show up in the rendered output — the loop is reasoning correctly but the "Act" step isn't reflecting the changes.

---

## Full File Inventory (page-004/)

```
argon-graph-self-correction-20261020T184014Z/page-004/
├── spec-generation-raw.json          ← LLM interaction log (Re)
├── source.pdf                         ← page 4 of the PDF
├── source.png                         ← rendered page 4
├── figure-specs/                     ← (empty — no figure-specs.json)
├── segments/
│   └── figure-01/
│       ├── native-evidence-00.json   ← PyMuPDF extraction, iter 0
│       ├── native-evidence-01.json   ← PyMuPDF extraction, iter 1
│       ├── native-evidence-02.json   ← PyMuPDF extraction, iter 2
│       ├── native-evidence-03.json   ← PyMuPDF extraction, iter 3
│       ├── spec-iteration-00.json    ← LLM spec, iter 0
│       ├── spec-iteration-01.json    ← LLM spec, iter 1
│       ├── spec-iteration-02.json    ← LLM spec, iter 2
│       ├── spec-iteration-03.json    ← LLM spec, iter 3
│       ├── iteration-00.html         ← rendered HTML (8,086 bytes)
│       ├── iteration-01.html         ← rendered HTML (identical!)
│       ├── iteration-02.html         ← rendered HTML (identical!)
│       ├── iteration-03.html         ← rendered HTML (identical!)
│       ├── iteration-00.png          ← rendered PNG (85,159 bytes)
│       ├── iteration-01.png          ← rendered PNG (identical!)
│       ├── iteration-02.png          ← rendered PNG (identical!)
│       └── iteration-03.png          ← rendered PNG (identical!)
├── review-raw-00.json                ← raw review data, iter 0
├── review-raw-01.json                ← raw review data, iter 1
├── review-raw-02.json                ← raw review data, iter 2
├── correction-raw-00.json            ← correction data, iter 0
├── correction-raw-01.json            ← correction data, iter 1
├── correction-raw-02.json            ← correction data, iter 2
└── review-history.json               ← validation across all iterations
```

---

## Summary

The ReAct loop works like this:

1. **Re**: LLM (`gemini-4-argon`) sees the figure PNG + native evidence, reasons about the figure structure, outputs a spec JSON (777 output tokens, 1,102 image tokens, 1,015 text tokens)

2. **Act**: The spec is rendered to HTML and PNG for visual review

3. **Validate**: `verify_figure()` compares the rendered HTML against the native PDF evidence; produces `review-history.json` with errors

4. **Loop**: If `verdict != pass`, the errors feed back to the LLM for the next iteration

**The bug**: the rendered HTML/PNG are byte-identical across all 4 iterations. The LLM correctly moves the box in the spec (and the native evidence reflects the new box), but the rendered output never changes. The loop reasons correctly but the "Act" step doesn't reflect the corrections — so the validation always reports a mismatch.

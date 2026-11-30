# PDF / HTML human review

Run with Node.js 20.19+ or 22.12+:

```sh
cd /Users/dc/geha/temporal_crawler/approval_ui
npm ci
npm run dev
```

Open http://127.0.0.1:5186. The left iframe shows the entire source PDF. When
the center of the left viewport crosses onto a different page, the right pane
loads the matching artifact. Previous and Next on either pane navigate both
panes. Each pane has its own scroll area and zoom. Click its zoom percentage to
reset to fit width. The right toolbar switches between the extracted one-page
PDF and generated HTML.

Click **Add error box**, then drag over a mismatch on either pane. A page with
open boxes cannot be approved. Remove a box with its × button. Adding a box to
an approved page revokes the approval. Each page is reviewed independently.

The local server saves responses in `reviews/page-001-approval.json` and
`reviews/page-001-error.json` (page 1 shown). Error files contain a `boxes`
array with normalized upper-left coordinates, a view identifier, and a stable
ID per box. Set `QC_REVIEW_DIR` to choose another review directory, and
`QC_RUN_DIR` to choose a compatible run folder. The default run is the
Microsoft output under `tmp/microsoft-pdf-html-qc/output/microsoft`.
The app records the gate as JSON for a downstream consumer.

Use `npm run build` and `npm run preview` to run the compiled frontend with the
same local artifact and review endpoints.

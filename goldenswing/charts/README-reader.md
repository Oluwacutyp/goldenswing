# Reader chart — compile

The reader chart is TypeScript (`reader_chart.ts`, the source of
truth) compiled to `reader_chart.js`, checked in beside it.  The
page builder (`reader_page.py`) inlines the vendored Lightweight
Charts bundle + the compiled JS + the JSON model, so the page is
self-contained and works offline.

Compile (from the repo root, TypeScript 5.6+):

```sh
tsc goldenswing/charts/reader_chart.ts \
  --outDir goldenswing/charts \
  --target es2020 --module none --strict false --skipLibCheck
node --check goldenswing/charts/reader_chart.js
```

The LWC surface is typed `any` on purpose: the bundle is vendored
without @types, and the page is what proves the chart (Playwright
renders it in the Paul reader's prove.py) — the types would be a
second, drifting copy of the bundle's own API.

Recompile after any change to `reader_chart.ts` and commit both
files together; a stale `reader_chart.js` is a silent regression
(the page renders the old chart).

# D · Canvas: design reference

The approved clickable prototype for the OpenMind web app. The real app in `docs/` was built
from it. Keep this folder as the reference for how the UI should look and behave.

- Open `prototype-d.html` in a browser. It is one self-contained file.
- `src/` holds what it was built from: `base.css` + `d.css` (styles), `app-d.js` (behaviour),
  `sample.js` and `methodology.sample.json` (data).
- The original artifact (private to the owner): https://claude.ai/artifact/LAJK4zm4ZSznzb325P2zor
- **Sample data only.** Every idea, score, source count and link in this folder is made up.
  Never put real crawled data here.

## What the design is

The flow is the page: **Sources -> Raw signals (dataset) -> Inputs -> Hypotheses -> Boards**,
drawn as a node canvas. Constants sit in a strip on top, a narrow icon rail on the left, and a
detail pane opens on the right for whatever is clicked. Board results and Statistics are full
pages. "Boards" are the scoring presets, "Hypotheses" are the 8 criteria.

## Implemented in `docs/` (against `worker/FLOW_API.md`)

| Prototype feature | In the app |
|---|---|
| Google sign-in first, nothing shown before it | Yes (real Google sign-in, allowlist checked by the Worker) |
| Node canvas, five columns, draggable nodes, Tidy layout | Yes. Positions are remembered in the browser |
| Constants strip with a detail pane | Yes, read-only, from `GET /api/flow` |
| Icon rail with small labels | Yes, plus a "Hypotheses" page |
| Right detail pane for source, dataset, input, hypothesis, board, constant, idea | Yes |
| Source active / not active switch on the node | Yes (`PATCH /api/sources/:id`) |
| Connect by dragging from a node's port | Yes (`POST /api/connections`) |
| Click a line, then Delete (button or Delete key) | Yes (`DELETE /api/connections`). A dashed line offers Connect instead |
| Selecting an input lights up only the sources that provide it | Yes (`sources[].provides`) |
| Sources: list, add, pause, remove, crawl status | Yes. Per-source status of the last run is shown when recorded |
| Board pane: rebalance weights, bars, live ranking, reset | Yes. Changes are a preview until saved |
| "Save as custom copy" | Yes (`POST /api/boards` with `copy_of`). Custom boards: Save changes, Delete |
| Board results: chart on top, boards as pills, tiles, ranked table with heat cells | Yes, plus crawl-run and verdict filters |
| Idea pane with the per-hypothesis breakdown | Yes, plus recorded input values, evidence posts, score on every board |
| Statistics: chart, signals by source, hypothesis averages, ideas across boards | Yes, plus inputs collected and the crawl-run log |
| "Proposed" inputs | Shown by their real state: `not collected`, `no values yet`, `context only` |

## Differences from the prototype, and why

- **Inputs are the API's nine**, not the prototype's eight (`upvotes`, `money_mentioned`,
  `revenue`, `capital`, `reviews`... see `worker/FLOW_API.md`). Reviews is not collected by any
  source. Revenue and Capital come from for-sale listings and are market context only.
- **An input can only be connected to a hypothesis whose formula has a term for it.** The
  prototype let any input feed any hypothesis. The API answers with the list of inputs the
  formula can read, and the app shows that message.
- **Hypothesis -> board lines** change the board's weights, so they follow the board rules:
  built-in boards are read-only and the change is kept as an unsaved preview until it is saved
  as a custom copy.
- **Source, input and input -> hypothesis changes take effect at the next crawl** (scores are
  computed at crawl time). Board changes apply at once.
- The node subtitle of an input shows real counts ("in 21 of 30 signals") instead of a sample.

## Not possible with the current API (not faked in the app)

- **View-only accounts.** Everyone on the allowlist can edit; there is no viewer role. The app
  keeps the view-only code paths, but nobody reaches them today.
- **Formula terms for Revenue, Capital and Reviews.** No hypothesis reads them yet.
- **Editing constants** (crawl query, keyword lists, schedule) from the page.
- **Saving the canvas layout to the account.** Node positions stay in the browser.
- **A source added on the page has no crawler** until one is written in code, so it collects
  nothing. The app says so on the node and in the pane.

## Trying the app locally with sample data

`node scripts/dev-site.mjs` serves `docs/` against the real Worker code and an in-memory
database of made-up data, then open `http://localhost:8788/?dev_token=1`.
`SEED=bare` gives runs and ideas without input values (the state before the first Canvas-era crawl).

# Canvas flow: data model and API

Backend for the "D · Canvas" design: **Sources -> Raw signals -> Inputs -> Hypotheses -> Boards**.
The UI can be built against this file alone.

Base URL: the Worker (`window.OPENMIND_API_URL`). Every endpoint below needs
`Authorization: Bearer <Google ID token>` from an email on the allowlist, otherwise `401`.
Writes also need the `Origin` header of the site (`403` otherwise). Errors are always
`{"error": "<sentence a person can read>"}`. Responses are `Cache-Control: private, no-store`.

## 1. Data model

| Flow node | Where it lives | Who can change it |
|---|---|---|
| Constants | `settings.crawl_query` (D1); keyword lists, missing-score rule, schedule in code | read-only in this API |
| Sources | `sources` table. Switch = `enabled` | `POST/PATCH/DELETE /api/sources`, or the source -> dataset connection |
| Raw signals (dataset) | `signals` table, saved before anything is scored | crawler only |
| Inputs | defined in `src/openmind/flow.py` (need code to compute). Values per signal in `signal_inputs`, per idea in `idea_inputs` | on/off via the dataset -> input connection |
| Hypotheses | the 8 criteria in `src/openmind/criteria.py`; formulas in `analyzer.py` | which inputs a formula reads: input -> hypothesis connections |
| Boards | 5 built-in presets (code, read-only) + custom rows in `presets` | custom boards: full edit. Built-in: copy first |

New tables (migration `migrations/0002_flow_canvas.sql`, additive, idempotent):

- `flow_edges(from_type, from_id, to_type, to_id, active, origin, updated_at, updated_by)`:
  the editable lines. Two kinds are stored: `dataset:signals -> input:<id>` (input switch) and
  `input:<id> -> hypothesis:<id>`. Removing a line sets `active = 0` (rows are never deleted, so
  re-seeding cannot bring it back).
- `signal_inputs(signal_id, run_id, source, input_id, value_num, value_text)`: every input a
  signal carries. A missing row means "this source does not provide it", not zero.
- `idea_inputs(idea_id, run_id, input_id, value_num, value_text)`: the values the formulas saw
  for an idea (its pain point plus linked posts).
- `run_sources(run_id, source_id, status, signal_count, error)`: how each source did in a run.
  `status`: `ok`, `partial`, `empty`, `failed` (error text such as `HTTP 403`).
- `run_flow(run_id, scoring_mode, connections_json)`: the wiring a run was scored with.

The other two line kinds are not duplicated: `source -> dataset` is `sources.enabled`, and
`hypothesis -> board` is a weight above 0 in the board.

Scores per board are **computed on read** from each idea's 8 stored hypothesis scores, so a
board change shows everywhere at once and nothing can go stale.

### Inputs

| id | Label | Status | Provided by |
|---|---|---|---|
| `pain_words` | Pain words | collected | hackernews, reddit, web, rss |
| `budget_words` | Budget words | collected | hackernews, reddit, web, rss |
| `upvotes` | Upvotes | collected | hackernews, reddit |
| `comments` | Comments | collected | hackernews, reddit |
| `community` | Community | collected | hackernews, reddit, web, rss |
| `money_mentioned` | $ mentioned | collected; its two formula terms are off by default | hackernews, reddit, web, rss, podcast |
| `revenue` | Revenue (USD/month) | collected, market context only | empireflippers, microns, buymicrostartups, trustmrr |
| `capital` | Capital (asking price) | collected, market context only | empireflippers, microns, buymicrostartups, trustmrr |
| `reviews` | Reviews | **not_collected** (no source has ratings) | none |

`revenue` and `capital` come from for-sale listings. Listings are not linked to ideas, so no
hypothesis formula reads them yet (`per_idea: false`).

### When a change takes effect

- Board weights, minimums, bars: **now** (scores are computed on read).
- Source switch, input switch, input -> hypothesis line: **next crawl** (hypothesis scores are
  computed at crawl time and stored). They only affect heuristic scoring; with an LLM
  configured the rubric is used and input lines do not change scores.

### Scoring rule

Weights are normalised to sum to 1. `score = sum(hypothesis score x weight) x 10` (0-100, one
decimal). A missing hypothesis score counts as 5 for the score. A minimum on a hypothesis with
no score is not checked: it is listed in `unscored` (`[{ id, min }]`), not in `failed`, and the
idea cannot be `selected` while any minimum is unscored. (Before 2026-12-10 a missing score
counted as 0 against a minimum, which failed every idea scored before a hypothesis existed.)

Verdicts, in this order:
- `not_assessable`: the board lists a hypothesis in `requires_measured` that is still in
  `unmeasured_criteria` (presets.json; today competition, distribution, build). The score is
  still returned. Today only Venture-Scale (competition). Every response that carries a verdict
  also carries `not_assessable: [hypothesis ids]`, and verdict counts carry a `not_assessable`
  number next to `selected`, `validate_first`, `rejected`.
- `selected`: score >= `min_selected_score`, no failed minimum and no unscored minimum.
- `validate_first`: score >= `min_validate_score` and at most one failed minimum.
- otherwise `rejected`.

Boards carry `requires_measured` and `not_assessable` (the subset that is unmeasured now).
Custom boards are stored without `requires_measured`, so a custom copy of Venture-Scale gives
ordinary verdicts.

Not built yet: a minimum on the custom hypothesis "Real user voice" (waits for custom
hypotheses; see the TODO in `src/openmind/presets.py`).

## 2. Read endpoints

### `GET /api/flow`: the whole canvas

```jsonc
{
  "constants": [{ "id": "crawl_query", "label": "Crawl query", "value": "small business pain points", "note": "..." },
                { "id": "pain_keywords", "label": "Pain keywords", "value": "25 words", "list": ["alternative", "..."], "note": "..." },
                // also: budget_keywords, missing_score, scoring_mode ("Heuristic" | "LLM (gemini)"), schedule
               ],
  "sources": [{ "id": "hackernews", "name": "Hacker News", "description": "...", "url": "...",
                "enabled": true, "has_crawler": true, "provides": ["pain_words", "upvotes", "..."],
                "signals": 30, "last_crawled_at": "2026-12-10T09:46:31Z",
                "last_run": { "status": "ok", "signal_count": 15, "error": "" } }],   // last_run null until a crawl records it
  "dataset": { "id": "signals", "label": "Raw signals", "signals": 30, "active_sources": 6, "runs": 2,
               "last_run": { "run_id": "run_x", "created_at": "...", "status": "completed", "signals": 15, "scoring_mode": "heuristic", "error": "" } },
  "inputs": [{ "id": "pain_words", "label": "Pain words", "description": "...", "read_from": "post title and text",
               "unit": "distinct keywords", "status": "collected", "per_idea": true, "note": "",
               "enabled": true,                       // dataset -> input switch
               "provided_by": ["hackernews", "reddit", "web", "rss"],
               "signals_with_value": 30, "signals_above_zero": 21,
               "by_source": [{ "source_id": "hackernews", "signals": 30, "average": 1.4 }],
               "feeds": ["pain_urgency", "competition_moat", "retention_potential"] }],
  "hypotheses": [{ "id": "willingness_to_pay", "name": "Willingness to Pay & Budget", "category": "economics",
                   "description": "...", "is_killer_risk": true, "scoring_anchors": { "1-3": "..." },
                   "formula": "4.8 + 0.75 × budget words (max +4.2)", "formula_detail": "...",
                   "terms": [{ "input": "budget_words", "effect": "+0.75 per budget word, max +4.2", "default": true, "connected": true, "in_effect": true },
                             { "input": "money_mentioned", "effect": "+0.5 if any dollar amount is mentioned", "default": false, "connected": false, "in_effect": false }],
                   "inputs": ["budget_words"],        // connected and switched on
                   "avg_score": 6.5 }],               // latest run
  "boards": [{ "id": "bootstrapped_micro_saas", "name": "Bootstrapped Micro-SaaS", "description": "...", "target_builder": "...",
               "is_builtin": true,
               "weights": { "pain_urgency": 0.16, "...": 0 }, "weights_pct": { "pain_urgency": 16, "...": 0 },   // pct always sums to 100
               "min_criterion_scores": { "pain_urgency": 6 }, "min_selected_score": 70, "min_validate_score": 55,
               "latest": { "run_id": "run_x", "ideas": 5, "selected": 1, "validate_first": 3, "rejected": 1,
                           "top": { "idea_id": "idea_x", "title": "...", "score": 78.2 } } }],
  "edges": [{ "id": "source:hackernews>dataset:signals", "kind": "source_dataset", "from": { "type": "source", "id": "hackernews" }, "to": { "type": "dataset", "id": "signals" }, "active": true },
            { "id": "dataset:signals>input:pain_words", "kind": "dataset_input", "active": true, "...": "" },
            { "id": "input:pain_words>hypothesis:pain_urgency", "kind": "input_hypothesis", "active": true, "connected": true, "effect": "..." },
            { "id": "hypothesis:pain_urgency>board:balanced_default", "kind": "hypothesis_board", "active": true, "weight_pct": 16, "editable": false }],
  "default_board": "bootstrapped_micro_saas",
  "generated_at": "..."
}
```

Notes for the canvas: draw `active: false` lines dashed. An `input_hypothesis` edge exists for
every term a formula has, so an unconnected optional term shows as a dashed line that can be
switched on. "Which sources provide this input" = `inputs[].provided_by` (or `sources[].provides`).

### `GET /api/boards`

`{ "boards": [<board as above, without "latest">], "criteria": ["pain_urgency", ...], "default_board": "..." }`

### `GET /api/results?board=<id>&run=<run id | latest | all>`

Defaults: `board` = default board, `run` = `all`.

```jsonc
{
  "board": { /* board */ }, "boards": [{ "id": "...", "name": "...", "is_builtin": true }], "run": "all",
  "score_by_run": [{ "run_id": "run_x", "created_at": "...", "query": "...", "status": "completed", "scoring_mode": "heuristic",
                     "signals": 15, "ideas": 5, "best": 78.2, "avg": 66.4, "selected": 1, "validate_first": 3, "rejected": 1 }],  // oldest first, for the chart
  "summary": { "ideas": 10, "selected": 2, "validate_first": 6, "rejected": 2, "top": { "idea_id": "...", "title": "...", "score": 78.2 } },
  "ideas": [{ "rank": 1, "idea_id": "...", "run_id": "...", "run_created_at": "...", "title": "...", "one_liner": "...",
              "target_icp": "...", "problem": "...", "solution": "...", "monetization": "...", "distribution_wedge": "...", "mvp_scope": "...",
              "tags": ["b2b"], "source_urls": ["https://..."],
              "scores": { "pain_urgency": 8.5, "...": 7 },
              "score": 78.2, "verdict": "selected",
              "failed": [{ "id": "pain_urgency", "actual": 5.5, "min": 6 }],
              "breakdown": [{ "id": "pain_urgency", "score": 8.5, "weight": 0.16, "weight_pct": 16, "points": 13.6 }] }]   // points sum to score
}
```

### `GET /api/ideas/:id?board=<id>`

Board defaults to the one the idea's run used.

```jsonc
{
  "idea": { /* idea fields as in results, with score, verdict, failed */ },
  "board": { /* board */ },
  "breakdown": [{ "id": "pain_urgency", "name": "Pain Urgency & Frequency", "score": 8.5, "weight": 0.16, "weight_pct": 16, "points": 13.6,
                  "formula": "max(pain severity, 5.0 + 0.5 × pain words)", "rationale": "...", "confidence": 0.65,
                  "inputs_used": ["pain_words", "upvotes", "comments"] }],   // null for runs saved before wiring was recorded
  "scoring_mode": "heuristic",
  "inputs": [{ "id": "pain_words", "label": "Pain words", "unit": "distinct keywords", "value": 3, "detail": "frustrated, manual, hours" }],
  "inputs_recorded": true,
  "evidence": [{ "signal_id": "sig_x", "source": "hackernews", "title": "...", "url": "...", "community": "ask_hn", "upvotes": 110, "comments": 34, "published_at": "2026-12-01T10:00:00+00:00",
                "inputs": { "pain_words": { "value": 3, "detail": "frustrated, manual, hours" }, "upvotes": { "value": 110, "detail": "" } } }],  // up to 50 linked posts; inputs = that post's own values from signal_inputs ({} if not recorded)
  "on_boards": [{ "id": "balanced_default", "name": "Balanced Analytical Default", "score": 71.3, "verdict": "selected" }]
}
```

### `GET /api/stats?run=<run id | latest | all>`

`run` (default `latest`) scopes `hypothesis_scores` and `ideas_across_boards`.

```jsonc
{
  "run": "run_x",
  "runs": [{ "run_id": "...", "created_at": "...", "completed_at": "...", "query": "...", "status": "completed", "error": "",
             "scoring_mode": "heuristic", "signals": 15, "pain_points": 5, "ideas": 5,
             "sources": [{ "source_id": "reddit", "status": "failed", "signals": 0, "error": "HTTP 403" }] }],
  "score_by_run": { "<board id>": [{ "run_id": "...", "created_at": "...", "best": 78.2, "avg": 66.4, "ideas": 5 }] },
  "signals_by_source": [{ "id": "hackernews", "name": "Hacker News", "enabled": true, "signals": 30 }],
  "hypothesis_scores": [{ "id": "pain_urgency", "name": "...", "ideas": 5, "avg": 7.9, "min": 6.5, "max": 9.8 }],
  "inputs": [{ "id": "pain_words", "label": "Pain words", "status": "collected", "unit": "...", "signals_with_value": 30, "signals_above_zero": 21, "avg": 1.4, "min": 0, "max": 5 }],
  "boards": [{ "id": "...", "name": "...", "is_builtin": true }],
  "ideas_across_boards": [{ "idea_id": "...", "run_id": "...", "title": "...", "boards": { "<board id>": { "score": 71.3, "verdict": "selected" } } }]
}
```

### `GET /api/signals?run=&source=&input=&limit=50&offset=0`

The dataset. `input=<id>` keeps signals where that input is above zero. `limit` max 200.

```jsonc
{ "total": 30, "limit": 50, "offset": 0,
  "signals": [{ "signal_id": "sig_x", "run_id": "...", "source": "hackernews", "kind": "pain",   // pain | listing | interview
                "title": "...", "snippet": "first 300 characters", "url": "...", "community": "ask_hn",
                "upvotes": 110, "comments": 34, "published_at": "...", "crawled_at": "...",
                "inputs": { "pain_words": { "value": 3, "detail": "frustrated, manual, hours" } } }] }
```

Unchanged: `GET /api/ideas`, `/api/sources`, `/api/methodology`, `/api/me`, `/api/health`.

## 3. Write endpoints

### Connections (any canvas line)

- `POST /api/connections` with `{ "from": "<type>:<id>", "to": "<type>:<id>", "weight"?: number }`: connect.
- `DELETE /api/connections?from=<type>:<id>&to=<type>:<id>`: disconnect.

Both answer `{ "ok": true, "id": "<from>><to>", "kind": "...", "active": true|false, "applies": "now" | "next_crawl" }`
(`hypothesis_board` also returns the updated `"board"`).

| from -> to | Effect | Refusals |
|---|---|---|
| `source:<id>` -> `dataset:signals` | sets `sources.enabled` | `404` unknown source |
| `dataset:signals` -> `input:<id>` | input switch; off = no hypothesis reads it | `422` switching on an input that is not collected |
| `input:<id>` -> `hypothesis:<id>` | the formula reads / stops reading the input | `422` when the formula has no term for that input (the message lists the ones it has) |
| `hypothesis:<id>` -> `board:<id>` | connect: weight = `weight` or 0.1; disconnect: weight 0, the rest rebalance | `409` built-in board; `422` removing the last hypothesis |

Anything else: `400`.

### Boards

- `POST /api/boards` `{ "name", "copy_of"?, "id"?, "description"?, "target_builder"?, "weights"?, "min_criterion_scores"?, "min_selected_score"?, "min_validate_score"? }`
  -> `201 { "ok": true, "board": {...} }`. With `copy_of` everything not given is taken from that
  board ("Save as custom copy"). Without it `name` and `weights` are required. `id` is made from the name when omitted.
- `PATCH /api/boards/:id` with any of the same fields -> `{ "ok": true, "board": {...} }`. `409` for a built-in board.
- `DELETE /api/boards/:id` -> `{ "ok": true }`. `409` for a built-in board.

Rules: `weights` keys must be among the 8 criteria (`400` otherwise), numbers 0-100 in any
scale (they are normalised), at least one above 0. `min_criterion_scores` 1-10. Bars 0-100 with
`min_validate_score <= min_selected_score`.

"Reset weights" on a built-in board and live re-ranking while dragging sliders are client-side:
re-apply the scoring rule above to `ideas[].scores`. Persist with `POST /api/boards` (copy) or
`PATCH` (custom board).


## 6. Custom hypotheses (extra 1-10 scores, separate from the 8 built-in ones)

AGENTS.md: the 8 criteria stay read-only; custom hypotheses are extra, always `is_custom: true`, and only custom
boards can weight them. Built-in board results never change.

Stored in D1 `custom_hypotheses` (`migrations/0003_custom_hypotheses.sql`, additive; seeds `custom_real_user_voice`,
`custom_fresh_demand`, `custom_repeat_pain`). Ids always start with `custom_`. Deleting is a soft delete.

Formula model (data only, validated server-side, never evaluated as text): `score = clamp(start + sum(terms), 1, 10)`.

```jsonc
{ "base": 2, "terms": [
  { "inputs": ["upvotes", "comments"], "fn": "log", "coef": 2 },                         // coef x log10(1 + sum + offset)
  { "inputs": ["threads"], "fn": "linear", "coef": 1.5, "offset": -1, "input_min": 0 },  // coef x (sum + offset)
  { "inputs": ["post_age_years"], "fn": "tiers", "tiers": [{ "lt": 1, "add": 3 }, { "lt": 3, "add": 1.5 }], "otherwise": 0 }
  // optional per term: input_min, input_max (clamp the input), floor, cap (clamp the points)
] }
```

Up to 6 terms, 1-3 inputs per term, up to 20 custom hypotheses. Allowed inputs: per-idea, collected ones
(`flow.custom_inputs`): not `money_mentioned` (kept out until amounts are tied to what someone pays), not
revenue/capital/reviews. Scores are computed on read from `idea_inputs`, so they also apply to past runs. An idea
with no value for any input of the formula is **unscored** (not 0). On a board an unscored hypothesis counts as 5
in the weighted score, and a minimum on it is "unscored": not failed, but the idea cannot be `selected` until it is
scored (the verdict rule from the audit, same as for the 8).

| Call | What |
|---|---|
| `GET /api/flow` | `hypotheses[]` now also lists custom ones (`is_custom`, `spec`, `scored_ideas`), `custom_inputs[]` |
| `POST /api/hypotheses` | `{name, description?, spec, anchors?}` -> `201 {id}` |
| `PATCH /api/hypotheses/:id` | any of `name`, `description`, `spec`, `anchors` (custom only; built-in id -> 409) |
| `DELETE /api/hypotheses/:id` | soft delete; boards that weighted it keep working without it |
| `POST /api/hypotheses/preview` | `{spec, id?}` -> latest-run effect before saving: scored/unscored, average (before/after when `id`), score buckets, sample ideas, custom boards' verdict changes. Saves nothing. |

Boards: `weights` / `min_criterion_scores` of a **custom** board may use custom ids (`GET /api/boards` lists them in
`criteria`). Built-in boards never include them.

New inputs these three need (computed at crawl, see `src/openmind/flow.py`): `post_type` (+1 user question or
complaint, 0 unclear, -1 promo, from the title only), `post_age_years` (Hacker News and Reddit only; newest linked
post), `threads` (distinct post links behind an idea). `community` (already stored per idea as a count) is
the number of distinct communities. `backfill-inputs` fills them for past runs at the next crawl.

## Linked real apps (`GET /api/ideas/:id`)

Added fields: `linked_apps[]` (`kind` existing_app | for_sale_listing, `name`, `url`, `source`, `method` launch_post | listing_keywords, `confidence` 0-1, `reason`, `matched_terms`, `details` with listing price/revenue/profit when known), `linked_apps_checked` (false = not checked yet, true with empty list = checked, none found) and `listings_considered`.
Stored in D1 tables `idea_matches` and `idea_match_checks` (migrations/0004_idea_matches.sql). Matching rules: `src/openmind/matching.py`. Context only: never feeds hypothesis scores or boards.

## Saved ideas and likes

Per-user rows in D1 (`migrations/0005_saved_ideas.sql`, idempotent, additive): `idea_bookmarks` (idea_id + user_email, note, labels, links), `idea_likes` (idea_id + user_email) and `user_profiles` (display name). No foreign key to `ideas`: removing a bookmark or like only ever deletes the caller's own row, so another person's bookmark stays and the idea itself is never deleted. The API never returns an email; people are `{ id, name, initials }` (`id` is a short hash).

| Method and path | What it does |
| --- | --- |
| `GET /api/social` | `{ me, users, ideas: { idea_id: { saved: [{ user, created_at, updated_at, note, labels, links }], liked: [{ user, created_at }] } } }` for everyone on the allowlist |
| `GET /api/social/version` | `{ version }`: a short fingerprint of all bookmarks, likes and display names. The site polls it every 15 seconds while the tab is visible and fetches `/api/social` only when it changed. |
| `PUT /api/saved/:idea_id` | Save, or update my `note` (text, 2000), `labels` (up to 8, 30 chars) and `links` (up to 10, `{ title, url }`, http(s) only). Fields left out are kept. Keeps the first save date |
| `DELETE /api/saved/:idea_id` | Remove my bookmark only |
| `PUT` / `DELETE /api/likes/:idea_id` | Like or un-like as me |
| `PUT /api/profile` | `{ display_name }` for me (1-30 chars, not an email). Default is the part of the email before the @ |

## Why a source is not collecting

`GET /api/flow` -> `sources[].inactive_reason`: a short stored label (D1 column `sources.inactive_reason`,
`migrations/0015_source_inactive_reason.sql`), `""` when there is none. The site shows it on the Flow chip, the
source pane and the sources list only while the source is off, or on with a failed last run or nothing collected.
Edit the column to change a label. The Worker also runs on a database without the column (returns `""`).

## Backfill progress (per source)

`GET /api/flow` -> `sources[].backfill`: `{ applies, percent, state, covered_back_to, days }`. Only date-searchable
sources (Hacker News) backfill; others return `applies: false`, `state: "not_applicable"`. The crawl goes newest slice
first, so `percent` is how much of the last 6 months (183 days), counted back from today, is collected;
`state` is `not_started | running | done`. Read from the `settings` keys `backfill_to:<id>` (oldest moment covered)
and `last_crawl:<id>` (set = done).

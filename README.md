# Part B - LLM Complaint Triage Prototype

This repo implements Part B of the take-home assignment: a batch pipeline that turns raw CFPB complaint narratives into structured triage records.

The prototype deliberately avoids a UI and production infrastructure. The focus is on repeatable batch processing, structured output validation, failure handling, and a small evaluation workflow.

## Dataset Slice

Source: CFPB Consumer Complaint Database export.

Filters used:

- Product: `Money transfer, virtual currency, or money service`
- Sub-product: `Mobile or digital wallet`
- Date received: `2025-01-01` through `2025-12-31`
- Narrative: has consumer complaint narrative
- Sort: oldest to newest
- Requested sample: 500 complaints

Local file: `data/complaints-2026-08-23_13_21.csv`

Actual rows in file: 516.

Issue distribution:

| Issue | Count |
| --- | ---: |
| Unauthorized transactions or other transaction problem | 209 |
| Fraud or scam | 167 |
| Trouble accessing funds in your mobile or digital wallet | 67 |
| Managing, opening, or closing your mobile wallet account | 37 |
| Unexpected or other fees | 12 |
| Confusing or misleading advertising or marketing | 9 |
| Problem adding money | 7 |
| Confusing or missing disclosures | 7 |
| Overdraft, savings, or rewards features | 1 |

Average narrative length is about 2,092 characters.

## Architecture

```mermaid
flowchart TD
    A[CFPB complaints CSV] --> B[load_complaints]
    B --> C[ComplaintRecord]
    C --> D[run_triage.py batch loop]
    D --> E[Build messages: system + taxonomy,<br/>urgency guide, untrusted narrative]
    E --> F[pace / backoff]
    F --> G[Groq hosted model]

    G --> TR{Transport OK?}
    TR -->|"429 / timeout / 5xx"| BO[Backoff, honour Retry-After]
    BO -->|retry| F
    BO -->|attempts exhausted| TF["transport_failed<br/>category = null"]

    TR -->|response| TH[Strip think block]
    TH --> K{Valid against<br/>Pydantic schema?}
    K -->|yes| N["ok<br/>category from Literal enum"]
    K -->|no| L[Repair turn appended to<br/>the SAME conversation]
    L --> M{Valid now?}
    M -->|yes| R["repaired"]
    M -->|no| FA["failed<br/>category = null"]

    N --> O[outputs/triage_results.jsonl]
    R --> O
    FA --> O
    TF --> O
    O --> P[outputs/triage_results.csv]

    A --> Q[make_label_sample.py]
    Q --> S1[eval/..._eval_sample.csv]
    S1 --> S2[Manual gold labels]
    S2 --> T[eval/labeled_sample.csv]
    T -->|"--ids-from"| D
    P --> U[run_evaluation.py]
    T --> U
    U --> V[outputs/evaluation_report.json]
```

The upper path is the triage pipeline; the lower path is the evaluation workflow.
Two edges are worth reading carefully:

- **`--ids-from` feeds the labelled set back into the triage loop.** Without that
  edge the two halves operate on different complaints and the evaluation is
  meaningless.
- **Transport failures and validation failures leave by different exits.** A rate
  limit is retried with backoff and, if it never succeeds, recorded as
  `transport_failed` — never mixed in with output the model actually got wrong.

All four terminal states are persisted. Nothing is silently dropped, and both
failure states carry `category = null` so a crash cannot be mistaken for a
classification.

## Triage Schema

Each complaint produces:

```json
{
  "category": "unauthorized_transaction",
  "urgency": "high",
  "summary": "1-2 sentence summary",
  "requires_human": true,
  "confidence_note": "why this triage may be wrong"
}
```

Operational metadata is saved alongside each record: `parse_status`, `source`,
`retry_count`, `latency_seconds`, exact `prompt_tokens` / `completion_tokens` from
the API, `rate_limit_waits`, `rate_limit_wait_seconds`, `pacing_wait_seconds`,
`error` and `first_attempt_error`. Note `category` is nullable: a record the
pipeline could not triage carries `null` rather than a real routing destination.

## Routing Taxonomy

The model must choose one of seven categories:

- `unauthorized_transaction`
- `scam_or_fraud`
- `account_access_or_closure`
- `funds_availability`
- `fees_or_charges`
- `funding_or_payment_setup`
- `marketing_or_disclosure`

The fixed taxonomy prevents hallucinated routing destinations.

## Setup

Use Python 3.11+.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
```

For quick local runs without installing the package, set:

```powershell
$env:PYTHONPATH='src'
```

Create a `.env` file in the project root (it is gitignored):

```text
GROQ_API_KEY=your-key
TRIAGE_MODEL=qwen/qwen3.6-27b
```

`GROQ_API_KEY` is required and the client fails fast without it. Every setting in
`config.py` also has a `TRIAGE_*` environment override — `TRIAGE_INPUT_CSV`,
`TRIAGE_MIN_INTERVAL_SECONDS`, `TRIAGE_MAX_TRANSPORT_ATTEMPTS` and so on.

Note that `qwen/qwen3.6-27b` is a **reasoning** model, which drives two decisions
in the code: `max_tokens` is 3000 because the `<think>` block alone runs to ~1,300
completion tokens, and the parser strips that block before looking for JSON. Point
`TRIAGE_MODEL` at a non-reasoning model and both become unnecessary — see the cost
section for why that is also the largest available saving.

## Run The Pipeline

Smoke test first — three records is enough to confirm the key and the model are
working before committing to a long run:

```powershell
$env:PYTHONPATH='src'
python scripts/run_triage.py --limit 3 --overwrite
```

Full slice. `--min-interval-seconds` matters on the free tier: pacing calls
proactively finishes a batch sooner than firing flat out and being refused, and
without it a long run accumulates `transport_failed` records.

```powershell
$env:PYTHONPATH='src'
python scripts/run_triage.py --overwrite --min-interval-seconds 30
```

At ~2.4 complaints/minute the full 516 takes roughly 3.5 hours, so run it
detached rather than in a foreground shell.

Useful flags beyond `--limit` / `--start` / `--overwrite`:

| Flag | Purpose |
|---|---|
| `--ids-from FILE` | Triage exactly the complaint IDs in a CSV's `Complaint ID` column. **Required for the evaluation flow** — see below. |
| `--min-interval-seconds N` | Floor on the gap between API calls. Use 30 on the free tier. |
| `--max-transport-attempts N` | Backoff attempts before a record is marked `transport_failed` (default 5). |
| `--max-retries N` | Repair attempts after a validation failure (default 1). |
| `--model`, `--timeout-seconds`, `--max-narrative-chars` | Override the corresponding settings. |

Outputs, both committed to the repository so the pipeline can be assessed without
a Groq key:

- `outputs/triage_results.jsonl` — appended per record, so an interrupted run keeps its work
- `outputs/triage_results.csv` — written once at the end, from the JSONL

Re-running without `--overwrite` skips complaint IDs already present in the JSONL,
which makes a rate-limited batch resumable.

## Evaluation

**Order matters here.** `make_label_sample.py` draws a sample spread across the
whole file, while `--limit N` triages the *first* N rows — so running them
independently produces two near-disjoint sets and an evaluation that scores a
handful of records. Step 3 exists to prevent that.

**1. Create the stratified labelling sample.**

```powershell
$env:PYTHONPATH='src'
python scripts/make_label_sample.py --n 30
```

Writes `eval/complaint_triage_human_eval_sample.csv`. Fill in `gold_category`,
`gold_urgency` and `gold_requires_human` by hand, reading the narrative only —
labelling before predictions exist is deliberate, so the model's answer cannot
anchor the human. Save the completed file as `eval/labeled_sample.csv`.

**2. Triage exactly those complaints.**

```powershell
$env:PYTHONPATH='src'
python scripts/run_triage.py --ids-from eval/labeled_sample.csv --min-interval-seconds 30
```

**3. Score it.**

```powershell
$env:PYTHONPATH='src'
python scripts/run_evaluation.py --predictions outputs/triage_results.csv --labels eval/labeled_sample.csv
```

Metrics reported:

- `labeled_count` — how many records were actually scored
- `category_accuracy`, `urgency_accuracy`, `requires_human_accuracy`
- `requires_human_precision`, `requires_human_recall`
- `high_risk_false_negative_count` and the offending complaint IDs
- `usable_rate`, `failed_count`, `invalid_or_failed_rate`

Coverage is reported separately from quality on purpose. "90% accurate" means
something very different at 100% coverage than at 60%, so blending them into one
headline hides which system you have. Records that failed triage are counted as
**incorrect** on all three fields rather than excluded — they still carry
`urgency="high"` and `requires_human=true` as fail-safes, and those are the most
common gold values, so letting them compare freely would hand the pipeline credit
for crashing.

The most important metric is high-risk false negatives: complaints that should require a human but were marked safe for automation.

## LLM Robustness

The Groq client:

- instructs the model to treat complaint narratives as untrusted text, and passes
  the narrative inside a delimited block as data rather than instruction
- validates output with Pydantic; `category` is a `Literal`, so a hallucinated
  routing destination is a validation failure by construction rather than
  something to detect after the fact
- strips the model's `<think>` reasoning block before parsing. This matters more
  than it sounds: the reasoning discusses the required JSON schema and therefore
  contains braces of its own, so scanning for the first `{` and last `}` across
  the whole response splices reasoning text into the payload
- raises a self-describing error if a response is truncated mid-reasoning, so an
  insufficient token budget is visible as its own cause rather than surfacing as a
  generic JSON decode failure

Failure handling distinguishes two kinds of problem, because conflating them
writes off work that a short wait would have completed:

- **transport** (rate limit, timeout, connection, 5xx) is retried with
  exponential backoff, honouring the API's own `Retry-After` when present, and
  recorded as `transport_failed` only after attempts are exhausted. It is kept as
  a distinct status because it says nothing about model quality, and is reported
  through `usable_rate` rather than being silently mixed into accuracy.
- **validation** (unparseable or schema-violating output) triggers one repair
  attempt, sent as a **continuation of the same conversation** so the narrative,
  metadata and taxonomy remain in context. A standalone repair prompt would ask
  the model to classify with no complaint text and only the bare enum names.

A record that fails either way is stored with **`category = null`**, never a real
routing destination. A crashed record has not classified anything, and naming a
category would both route the complaint to a team on the strength of a failure and
inflate that category's share of the distribution. `urgency` and `requires_human`
are set to `high` / `true` on failure, which are deliberate fail-safes rather than
placeholders: if the pipeline could not triage it, a person looks at it, sooner.

Two error fields are recorded rather than one: `error` is set only when the record
failed, so it is a valid failure predicate; `first_attempt_error` is diagnostic and
appears on records that succeeded on repair.

## Cost And Latency Awareness

Token counts are the **exact values reported by the API** (`response.usage`), not
estimates, and they are recorded per complaint. Measured over the current batch:

| | mean | median | max |
|---|---:|---:|---:|
| prompt tokens | 1,126 | 1,088 | 2,044 |
| completion tokens | 2,143 | 2,045 | 2,753 |
| **total per complaint** | **3,269** | | |

Measured over the 20 successfully triaged records in the current batch.

Two findings from that, neither of which was visible before the counts were real:

**Completion is 63% of spend, and all of it is discarded.** `qwen/qwen3.6-27b` is a
reasoning model: it emits a `<think>` block that is billed as completion and then
thrown away after the JSON is parsed. A non-reasoning model of comparable
capability would cut token cost roughly 2.5x with no change to the pipeline. That
is the single largest cost lever here, and it is a model-selection decision rather
than a prompt-engineering one.

**Throughput is rate-limit bound, not latency bound.** The free tier caps
tokens-per-minute at 8,000:

```
8,000 TPM / 3,269 tokens  =  ~2.4 complaints per minute
516-complaint slice       =  ~3.5 hours
50,000 complaints/month   =  ~163M tokens = ~48% duty cycle, ~14 days wall-clock
```

So 50,000/month is technically achievable on this tier but with essentially no
burst headroom: a Monday-morning backlog would queue for hours. The practical
recommendation is a paid tier for the throughput ceiling rather than for the token
price, plus batching, and the observation that **the token bill is not the binding
constraint at this volume in any case**. If ~20% of complaints require human review
at ~10 minutes each, that is ~1,667 analyst-hours per month, which dominates any
plausible inference cost by orders of magnitude. The economic lever is therefore
the `requires_human` rate, not the price per call.

To convert to currency, multiply the measured token counts above by the current
Groq per-million-token rate for the selected model; the pipeline records the
per-complaint numbers needed to do this exactly rather than by estimate.

**On reading `latency_seconds`.** It is wall-clock for the whole record and
includes three different things: model inference, backoff after a rate-limit
refusal, and deliberate pacing (`--min-interval-seconds`). In the current batch it
averages ~115s, which says nothing about how fast the model is — most of it is
waiting we asked for. `rate_limit_wait_seconds` and `pacing_wait_seconds` are
recorded per record precisely so the three can be separated:

```
inference time = latency_seconds - rate_limit_wait_seconds - pacing_wait_seconds
```

Quote that difference, never `latency_seconds`, when the question is model speed.

## What Was Cut, And Why

Out of scope by design for this prototype:

- fine-tuning (explicitly out of scope in the brief)
- chatbot or UI (the brief asks for a batch script, which is what this is)
- async job queues, database persistence
- advanced prompt optimization
- production monitoring

Those belong in the production design memo, not here.

### Cut for time: two of the five output fields are not measured

The evaluation covers `category`, `urgency` and `requires_human` by exact match
against hand labels. The other two fields are **not scored**, and that is a time
constraint rather than a judgement that they don't matter. Both would be first on
the list with another few hours.

**1. `summary` — would have used LLM-as-a-judge.**

A summary cannot be graded by comparison against a reference. Writing 30 gold
summaries by hand takes about an hour and yields a *worse* metric, because
scoring against them means ROUGE/BLEU-style overlap, which measures wording
similarity rather than correctness: an accurate summary phrased differently
scores badly, while a fluent summary containing a fabricated dollar amount scores
well. Since the failure we care about is hallucination, overlap metrics measure
close to the opposite of the thing that matters.

The approach I would take instead defines "correct" as two binary properties:

- **faithful** — makes no claim absent from the narrative
- **sufficient** — an agent could route and act on it without opening the full narrative

Those get judged, not written, which is what makes them cheap. At prototype scale
a human answers two yes/no questions per complaint; at batch scale a *different*
model (never the generator, to avoid self-preference bias) answers the same two,
having first been validated against the human labels with the agreement rate
reported. If judge and human disagree, the judge is worthless and that gets said
out loud rather than quietly reported as accuracy.

There is also a **workflow ordering problem** that made this more than a
drop-in addition, and it is worth recording because it is easy to get wrong.
`make_label_sample.py` runs *before* `run_triage.py`, so the CSV a human fills
has no summary in it yet. That ordering is correct for the other three fields and
for a specific reason:

| field | needs | when to label |
|---|---|---|
| `category`, `urgency`, `requires_human` | an independent ground truth | **before** predictions exist, so the model's answer cannot anchor the human |
| `summary`, `confidence_note` | a judgement about the artefact | **after**, because there is nothing to compare against |

So summary review needs a **second labelling pass** over the same complaint IDs,
run after triage. Reference-based fields are labelled blind; judgement-based
fields are reviewed afterwards. Two definitions of "correct" require two
protocols, and collapsing them into one CSV is what produces a metric nobody can
defend.

**2. `confidence_note` — would have measured calibration.**

Scoring this field on prose quality would be close to meaningless. The question
worth asking is whether the model's expressed uncertainty **tracks its actual
errors**: on the records it got wrong, did it flag doubt? On the records it got
right, did it stay quiet?

Concretely, over the labelled sample, cross-tabulate "note expresses low
confidence" against "prediction disagreed with the human label". A model that
flags uncertainty precisely where it is wrong is operationally valuable even at
mediocre accuracy, because the flag becomes a routing signal — it can drive
`requires_human` directly. A model whose confidence notes are uncorrelated with
correctness is producing decorative text, and the field should either be dropped
or stop being trusted. Which of those two is true here is currently unknown.

### Other measurement caveats worth stating plainly

- **Small sample, and smaller than it looks.** 30 complaints are hand-labelled.
  Of the 34 triage attempts in the current batch, 20 succeeded and 14 hit
  `transport_failed` on free-tier rate limits, so the scored set is smaller than
  the labelled set until those are re-run. At this size a reported accuracy of 90%
  carries a 95% interval of roughly ±11 points, so the *character* of the failures
  is more informative than the percentage — individual misses are listed, not just
  counted.
- **The label sample is stratified by CFPB `Issue`, not drawn to match production
  frequencies.** Production is heavily skewed (`Unauthorized transactions` 40.5%,
  `Fraud or scam` 32.4%, `Overdraft/rewards` 0.2%), so stratification is the right
  choice for surfacing failure modes across categories but means unweighted
  accuracy is **not** a production estimate. Reweighting would be needed for that
  claim, and it is not made here.
- **Summary review would be done by the prompt author**, which is marking one's
  own homework and biases toward leniency. In production this should be a
  different reviewer, and the disagreement rate between two reviewers is itself a
  metric worth tracking.
- **The repair path is verified structurally but has not been exercised on a live
  malformed response**, because after fixing the token budget every record in the
  current batch parsed on the first attempt.
- **No multi-model comparison.** Measured token usage shows completion tokens are
  63% of spend and are pure reasoning discarded after parsing, so a non-reasoning
  model is the obvious next comparison and was cut for time.
- **No non-LLM baseline, which is the largest evaluation gap here.** Nothing
  establishes that an LLM is required for the routing decision. The CFPB `Issue`
  column is a free weak label over all 516 rows, so a TF-IDF plus logistic
  regression classifier is roughly twenty minutes of work. If that lands within a
  few points on `category`, routing belongs in a classifier costing almost nothing
  with no data-residency problem at all, and the LLM's remaining value narrows to
  `summary` and `requires_human` — a materially cheaper design. This should be
  settled before any decision to run LLM inference on dedicated hardware.
- **No test suite.** There are no automated tests. The parser bug that caused a
  100% first-attempt failure rate (brace-scavenging across a reasoning block that
  itself contains braces) would have been caught by a single unit test on
  `extract_json_object`, and that is the first test to write.

# AI Usage — Part B (LLM Complaint Triage)

Repository-level disclosure and the overall share estimate are in
[`../AI_USAGE.md`](../AI_USAGE.md). This file covers Part B specifically.

AI involvement in Part B is higher than in Part A: essentially the whole Python
package was AI-authored.

## Tools and what each did

### ChatGPT — research and comprehension

- Reading the brief and the CFPB Consumer Complaint Database schema.
- Background on treating an LLM as a pipeline component: structured-output
  enforcement, retry patterns, and prompt-injection considerations.

### Codex — planning, scaffolding, packaging, documentation

- Decomposed Part B into components and produced the implementation plan.
- Generated the first version of the entire package: the module split across
  `config.py`, `taxonomy.py`, `schema.py`, `prompts.py`, `triage.py`,
  `loader.py`, `utils.py`, `evaluation.py`, and the three `scripts/` entry
  points.
- `pyproject.toml` and `requirements.txt`.
- README structure, tone, and the Mermaid architecture diagram.

### Claude — diagnosis and repair

Wrote a CFPB API fetcher with a reproducibility manifest, later superseded by a
direct CSV export from the CFPB web UI, which is what ships.

Then diagnosed why the pipeline was failing on **100% of first attempts** —
44 records across three runs, with zero `ok` results — and traced it to two
stacked causes:

1. `max_tokens=500` against a reasoning model whose `<think>` block alone
   consumes ~1,300 completion tokens, so every response was truncated with
   `finish_reason="length"` before any JSON was emitted.
2. A JSON extractor that scanned for the first `{` and last `}` across the whole
   response — but the reasoning block *discusses the JSON schema* and therefore
   contains braces of its own, so the scan spliced reasoning text into the
   payload and failed with a misleading `Extra data` error.

Fixed and verified against the live API:

| Fix | What changed |
|---|---|
| Token budget | 500 → 3000, sized from the measured reasoning length |
| Reasoning blocks | `<think>` stripped before parsing; an unclosed tag now raises a self-describing truncation error instead of a generic decode failure |
| Failure taxonomy | transport failures (rate limit, timeout, 5xx) separated from validation failures, so a 429 is retried rather than written off as malformed output |
| Backoff | exponential, honouring the API's `Retry-After`; per-complaint wait counts recorded |
| Failed records | `category = null` instead of a real routing destination, so crashes stop masquerading as `account_access_or_closure` classifications |
| Token accounting | exact counts from `response.usage`, replacing a `len/4` estimate measured to be 11% low on prompts and 13% high on completions |
| Error semantics | `error` (failures only) split from `first_attempt_error` (diagnostic on successes) |
| Repair retry | rebuilt as a continuation of the original conversation, so the narrative, metadata and taxonomy stay in context |
| Evaluation | failed records masked to incorrect, so fail-safe placeholders cannot match a gold label by luck; `usable_rate` reported separately from accuracy |
| Sample alignment | added `--ids-from`, because the stratified label sample and `--limit N` selected near-disjoint sets and left the evaluation scoring 2 of 30 records |

Also wrote both `.gitignore` files and the README sections on cost/latency, LLM
robustness, and what was cut.

One AI-written module, `summary_checks.py`, was **judged out of scope** for a
prototype and is not wired into the pipeline. It is retained only as a sketch of
the automated faithfulness checking described in the README's cut-scope section.

## What I did

- Chose the provider and model (Groq, `qwen/qwen3.6-27b`) and supplied the API
  access.
- Downloaded the CFPB slice and documented its filters.
- Defined the seven-category routing taxonomy and the urgency and
  human-review policy that the prompt encodes.
- **Hand-labelled the 30-complaint evaluation set.** This is the only artefact in
  Part B that no model produced, and every accuracy number depends on it.
- Chose the evaluation approach: exact match on `category`, `urgency` and
  `requires_human`, with failed records counted as incorrect.
- Decided what to cut. Several AI proposals were rejected as disproportionate to
  a prototype, including a three-tier summary-evaluation framework with
  LLM-as-judge and stability sampling, and an automated summary property-checking
  module. What remains cut, and why, is documented in the README.
- Ran the pipeline and produced every number reported.

## Approximate share

| Area | AI-authored |
|---|---|
| `src/llm_triage/` package | ~95% |
| `scripts/` entry points | ~95% |
| `pyproject.toml`, `requirements.txt`, `.gitignore` | ~95% |
| README | ~90% |
| Taxonomy and prompt policy | ~50% — AI-drafted, category definitions mine |
| Hand-labelled evaluation set | **0%** |

## Points I expect to be asked about, and can defend

- Why transport failures and validation failures need separate handling, and what
  breaks when a single `except Exception` covers both.
- Why a failed record carries `category = null` but still carries
  `urgency = "high"` and `requires_human = true` — the first is a missing value,
  the second two are deliberate fail-safes.
- Why the repair retry has to continue the original conversation rather than
  start a fresh prompt, and why the previous version appeared to work.
- Why `TriageRecord` keeps a strict `Literal` category while `TriageResult` allows
  null, and why that split is the point rather than an inconsistency.
- Why a summary cannot be graded against a reference summary, and what I would
  measure instead.
- Why, in a payments-fraud corpus, a keyword safety net cannot trigger on the
  word "fraud": it appears in roughly 46% of narratives, so escalating on it
  would send half the queue to humans and remove the reason for automating.

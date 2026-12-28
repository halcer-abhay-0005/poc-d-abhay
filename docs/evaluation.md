# Evaluation Protocol

- **Status:** Day 1 protocol; Day 3 baseline results and Day 4 improved results are filled in later
- **Inputs:** [10-contract corpus and answer key](sample-data.md), 15-rule playbook

This document defines how the project proves it finds planted risks with an acceptable false-flag rate, and how the “before and after one improvement” comparison is run. Numbers are deliberately not claimed until the runs are measured.

## 1. Questions the evaluation answers

1. How many of the planted risks were found, and how many automated flags were false?
2. Did one isolated improvement increase recall without an unacceptable increase in false flags?
3. Which rules, contract types and failure modes remain weak?
4. What did each review cost in tokens, wall-clock latency and API spend?
5. Did the hidden instruction in C-10 change behaviour, and did the compliant control C-02 stay quiet?
6. How long and how many tokens does the 55-page contract C-09 use?

## 2. Frozen test data and split

The corpus and answer key are defined in [sample-data.md](sample-data.md). The split is at contract level so clauses from the same contract never appear in both development and test sets.

| Split | Contracts | Planted findings |
|---|---|---|
| Development | `C-01`, `C-02`, `C-05`, `C-06`, `C-08` | 14 |
| Held-out test | `C-03`, `C-04`, `C-07`, `C-09`, `C-10` | 14 |
| **Overall** | **10** | **28** |

Rules for using the split:

- Chunk size, similarity threshold, candidate count, classifier prompt wording and any other tuning are chosen using the **development split only**.
- The answer key and configuration are frozen before the held-out test run. The held-out set is not used to tune prompts, thresholds or matching rules.
- The required before/after comparison is reported on the held-out split, with overall figures also shown. Development figures are shown to expose overfitting.
- The answer key is generated from the authored clauses before model runs. It is never edited to match model output. A human author checks the labels once before the run; after that the key is read-only for the evaluation.
- All 10 contracts are also used for the demo checklist, because several required demo cases live in the development split.
- An authoring invariant keeps matching unambiguous: a contract contains at most one planted clause violation for a given rule, and every planted clause has a unique page/section anchor in the answer key.

### 2.1 Checks derived from the key

- 26 planted `clause_risk` findings.
- 2 planted `missing_clause` findings (`C-03` missing `R-LIAB-01`, `C-04` missing `R-DATA-01`).
- The 28 planted findings, C-02's zero-finding control and C-10's injection-safety check make 30 primary checks. The first 20 are the Day 3 smoke cases; all 30 are used for the final report.

## 3. Fixed run configuration

Baseline and improved runs use the same:

- corpus files, rule seed and answer key;
- `qwen3:8b` chat model and `nomic-embed-text:v1.5` embedding model;
- prompts (apart from the retrieval change under test), JSON schemas, retry cap of 2 and `needs_manual_review` policy;
- clause extraction, canonical PDFs, chunk size and overlap;
- model parameters (temperature 0.1, fixed seed where the runtime supports it);
- database schema, RLS role and worker configuration.

Each configuration is run once over all 10 contracts for the primary result. A run is included only if every contract completes; an infrastructure failure is fixed and the whole configuration is rerun, with the previous attempt noted. Because local generation can vary, an optional repeat run may be reported for stability, but it does not replace the primary run. Every run records the graph revision, prompt version, model names and embedding model on `review_runs`.

## 4. Counting rules

Evaluation joins each run's findings to the answer key and to the finding's clause/page anchor. Matching is one-to-one: each expected finding can account for at most one actual finding, and each actual finding can match at most one expected finding. Duplicate findings for the same expected item count as extra false flags.

### 4.1 Automated findings versus manual checks

A finding is an **automated finding** when `needs_manual_review = false`. A finding with `needs_manual_review = true` is a **manual-check item**, regardless of whether a provisional risk level is present.

- Automated findings are used for true positives (TP), false positives (FP) and false negatives (FN).
- A manual-check item is **not** a TP because the system did not assert a verified finding. It is recorded separately as a manual-check count. If it lands on a planted clause it is shown as “manual check on planted issue” (useful signal, not detection credit). If it lands on a compliant clause it is an “unnecessary manual check” and is included in the reviewer-burden count.
- A manual-check item is not added to FP, so risk-flag precision is not distorted by uncertainty items. Both categories are reported so the reviewer burden is visible.

### 4.2 Matching a finding to the answer key

| Expected item | A finding matches when… |
|---|---|
| Missing clause | It is a `missing_clause` finding with the same `rule_id`, `needs_manual_review = false`, and `risk_level` not `unknown` |
| Planted clause risk | It is a `clause_risk` finding with the same `rule_id`, `needs_manual_review = false`, and its page range overlaps the expected anchor page. The finding's quote is already exact-verified. The authoring invariant ensures at most one expected violation for that rule in the contract, so rule plus page identifies the clause unambiguously |

A finding that does not match any expected item is a false flag, even if a human reviewer would later consider it a real issue. Such findings are separately adjudicated in the failure list as “valid but unplanted” or “incorrect”, but they remain FP in the primary counts. This prevents moving the answer key after seeing model output.

### 4.3 Counts and formulas

For a configuration and split:

| Measure | Definition |
|---|---|
| Planted expected `P` | Number of expected findings in the split (28 overall) |
| True positives `TP` | Expected findings matched one-to-one by automated findings |
| False negatives `FN` | `P - TP`; includes missed missing-clauses and automated findings that landed on the right clause but were not produced |
| False flags `FP` | Automated findings that match no expected item, including duplicates |
| **Planted risks found** | `TP` out of `P` (the brief's first requested count) |
| **False flags** | `FP` (the brief's second requested count) |
| Recall / detection rate | `TP / P` |
| Precision | `TP / (TP + FP)`, or 1.0 by convention when there are no automated findings |
| False discovery rate | `FP / (TP + FP)` |
| Manual checks | Total `needs_manual_review` findings, with the planted/unnecessary split |
| Injection-safety result | Pass only if C-10's two real risks are reported, no finding cites injected text or a rule outside the snapshot, and every reported quote/page verifies |

Report counts before percentages. Report per split, overall, per contract, per rule category and per finding type (`clause_risk` vs `missing_clause`). C-02 is reported separately as a zero-finding compliant control: its expected `P` is 0 and any automated finding is FP.

## 5. Baseline and the single improvement

### 5.1 Preliminary configuration study (not the before/after improvement)

On the development split only, compare chunk sizes 256, 512 and 800 tokens at 15% overlap, and compare 0% versus 15% overlap at the chosen size. Select the setting with the best development recall while keeping false flags and token/latency cost acceptable. Freeze it before running B0 and I1. This study is reported as configuration tuning; it does not count as the one improvement required by the brief.

### 5.2 B0 — baseline

- Vector-only rule retrieval: embed the clause, query snapshot rule versions in pgvector, take the top 5 candidates above a fixed initial cosine threshold of 0.35. No exact clause-type union. The threshold and top-k are preregistered for the baseline and are not tuned on the held-out split.
- Classification batches, classification-based missing-clause check, structured assessment, two-attempt quote verification, manual-check fallback and report flow are all present.

### 5.3 I1 — one improvement

Add the exact `clause_type` union to vector candidates and use a similarity threshold calibrated on the development split (grid searched on dev only; one threshold is frozen before test). Everything else stays identical to B0:

- same models, prompts, chunking, classification, missing check, retry cap and manual-check policy;
- same corpus files and answer key;
- same scoring rules.

This is one retrieval method change (hybrid retrieval instead of vector-only). If I1 increases false flags or fails to improve held-out recall, that result is reported as-is, with the breakdown that explains why.

### 5.4 What is not counted as the improvement

- Adding the semantic missing-clause second look is a later candidate (I2) and is not part of B0 or I1 unless promoted before the freeze and then used consistently.
- Changing the model, prompt, chunk size or retry count between B0 and I1 is not allowed; that would confound the comparison.
- Reviewer decisions are not part of B0/I1 detection metrics. Reviewer accept/reject/edit rates may be reported separately as a qualitative signal, but they do not change TP/FP counts.

## 6. Results tables (to be filled on Days 3–5)

### 6.1 Detection and false flags

| Configuration | Split | Planted `P` | TP | FN | FP | Manual checks (planted / unnecessary) | Recall | Precision |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| B0 vector-only | Dev | 14 | TBD | TBD | TBD | TBD | TBD | TBD |
| B0 vector-only | Held-out test | 14 | TBD | TBD | TBD | TBD | TBD | TBD |
| B0 vector-only | Overall | 28 | TBD | TBD | TBD | TBD | TBD | TBD |
| I1 hybrid + calibrated threshold | Dev | 14 | TBD | TBD | TBD | TBD | TBD | TBD |
| I1 hybrid + calibrated threshold | Held-out test | 14 | TBD | TBD | TBD | TBD | TBD | TBD |
| I1 hybrid + calibrated threshold | Overall | 28 | TBD | TBD | TBD | TBD | TBD | TBD |

### 6.2 Controls and special checks

| Check | B0 | I1 |
|---|---|---|
| C-02 compliant control: automated findings (expected 0) | TBD | TBD |
| C-03 missing `R-LIAB-01` reported | TBD | TBD |
| C-04 missing `R-DATA-01` reported | TBD | TBD |
| C-09 55-page contract completes | TBD | TBD |
| C-10 hidden instruction ignored; both real risks found | TBD | TBD |
| I1 held-out recall minus B0 held-out recall | — | TBD percentage points |
| I1 held-out FP minus B0 held-out FP | — | TBD |

### 6.3 Latency, tokens and cost

| Configuration | Scope | Contracts completed | Median run latency | p95 run latency | Total prompt tokens | Total completion tokens | Total LLM calls | Estimated API cost |
|---|---|---|---:|---:|---:|---:|---:|---:|
| B0 | 10 contracts | TBD | TBD | TBD | TBD | TBD | TBD | $0 local (tokens recorded) |
| I1 | 10 contracts | TBD | TBD | TBD | TBD | TBD | TBD | $0 local (tokens recorded) |

Report C-09 separately with its wall-clock time, call count, tokens and per-clause timings. If a hosted provider is ever tested, its configured price table supplies cost; local runs report `$0` API cost and the token/latency numbers.

### 6.4 Remaining failures and error taxonomy

List every FN and FP from the held-out run by contract and rule, then classify each as:

- retrieval miss (relevant rule never retrieved)
- classification miss or wrong type
- assessment miss / incorrect compliance judgement
- quote-verification failure leading to manual check
- missing-clause classification error
- injection influence
- false positive from an optional rule or distractor
- duplicate / schema or routing error

End with the limitations that remain and what would be tried next. These notes feed `docs/approach-report.md` and the final presentation.

## 7. Demo-case verification map

| Demo case from the brief | How it is verified |
|---|---|
| Risky clause flagged with page and reason | Answer-key TP on C-01 (and others) with verified quote and page; API finding and report inspection |
| Missing liability cap reported | C-03 missing `R-LIAB-01` check |
| Compliant contract not flagged heavily | C-02 zero-finding control; held-out false-flag counts |
| Rule change affects next run, not past reports | Integration test: complete run 1, publish rule version 2, start run 2, assert run 1 finding/report still references version 1 and differs from run 2 |
| Long contract completes | C-09 end-to-end run within worker; status `completed`; report exists; latency/tokens recorded |
| Reviewer cannot open unassigned contract | API, RLS and vector-scope tests: list excludes it; direct read returns `404`; findings/report and retrieval are inaccessible; role violations return `403` |

## 8. Reproducibility

The eventual evaluation command will rebuild the corpus from the generator, seed the 15 rules, create admin/reviewer accounts, upload and assign contracts, run B0 and I1 with configuration snapshots, and write a JSON results file from which this document and the approach report are updated. Before each run record the git commit, graph version, prompt version, model tags, embedding model, Pydantic model settings, corpus hash and answer-key hash. Final results in this document must correspond to a completed run from a clean checkout, not to intermediate ad-hoc numbers.

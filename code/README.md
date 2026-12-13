# Marketing Campaign Optimization Agent — Solution Guide

## Architecture

This solution (`code/`) implements an evidence-driven, deterministic-verification marketing campaign optimization agent and an independent automated evaluator for the HackerRank Orchestrate December 2026 challenge (*Are the Campaigns Working?*).

```text
code/
├── main.py                      # End-to-end CLI runner (generates output.csv, traces, usage_report.md)
├── requirements.txt             # Python package dependencies
├── README.md                    # Solution architecture, setup, and reproduction instructions
├── agent/
│   ├── __init__.py
│   ├── models.py                # Typed domain dataclasses (Request, Scope, Ad, Delivery, Reports, Candidate)
│   ├── data_loader.py           # Indexed SQLite + CSV + campaign brief loader (case_id/campaign_id isolated)
│   ├── evidence_engine.py       # Strict as_of cutoff filter, report precedence, constraint extraction
│   ├── llm_client.py            # Optional Gemini client with TokenUsageTracker, retries, and logging
│   ├── metrics.py               # Funnel, outcome, secondary-rate, projected block, and worst-case cohort math
│   ├── creative_analyzer.py     # Copy, CTA, language, placement clearance, image crop, and video segment analysis
│   ├── comparison_engine.py     # Completed A/B test reconstruction & future test design with cost/deadline checks
│   ├── optimizer.py             # Divisible, full-block, and multi-market fixed-bundle constraint optimizer
│   ├── planner.py               # Orchestrates retrieval -> evidence -> creative -> optimization -> citations -> rationale
│   └── validator.py             # Schema, JSON, budget reconciliation, and cap validator
├── prompts/
│   ├── agent_system_prompt.md   # Structured analytical prompt specification
│   └── media_catalog.json       # Grounded visual & video-segment inspection catalog for dataset/media/
├── evaluation/
│   ├── main.py                  # Automated evaluator for 37 samples + all 500 scored cases
│   ├── evaluation.md            # Generated per-case verdicts for all 500 scored requests
│   ├── usage_report.md          # Token usage and cost accounting from the final full-dataset run
│   └── traces/
│       └── scored_traces.jsonl  # Per-case execution traces from the scored run
└── tests/
    ├── test_samples.py          # Regression suite against all 37 worked samples
    └── test_edge_cases.py       # Regression suite for special scored edge cases
```

## Agent Workflow & Key Modules

1. **Data Retrieval (`agent/data_loader.py`)**:
   - Loads all 8 SQLite databases (`ads.sqlite`, `case_scopes.sqlite`, `delivery_report.sqlite`, `outcome_reports.sqlite`, `secondary_reports.sqlite`, `ad_limits.sqlite`, `ab_tests.sqlite`, `video_segment_metrics.sqlite`) and all 30 markdown briefs in `dataset/campaign_briefs/`.
   - Strictly isolates each request by `case_id` and `campaign_id` so evidence from unrelated campaigns or cases is never mixed.
   - Separates campaign ads (`ad_source == 'campaign'`) from peer creatives (`ad_source != 'campaign'`).

2. **Evidence Engine & Cutoff Enforcement (`agent/evidence_engine.py`)**:
   - Filters every delivery, outcome report, secondary report, ad limit (`reported_on` and `effective_on`), A/B comparison, and video segment report against `req.as_of`.
   - Distinguishes `confirmed`, `pending` (`count/numerator is None` or `settles_on > as_of`), `partial_window`, `projected`, and `unavailable` states. Never treats `null`/pending as `0` and never treats a pending secondary metric as a confirmed pass.
   - Excludes operational dashboard exports / placeholders when signed reconciled reports are available by the cutoff.
   - Parses explicit request constraints (minimum confirmed outcomes, indivisible full-block quotes, rounding-down projections, signed contribution terms and effective dates, zero live-mode misroute audits, unresolved-cohort worst-case bounds, conditional settled-zero follow-up rules, and multi-market fixed booking bundles).

3. **Metric Reconciliation (`agent/metrics.py`)**:
   - Joins deliveries to outcome and secondary metric reports by `delivery_id`, computing rates strictly from summed `numerator / denominator` counts.
   - Supports `cost_per_outcome`, `max_confirmed_outcomes` (including projected whole outcomes `floor(block_price * outcomes / spend)`), and `net_value` (including signed per-order contribution minus `incentive_cost_usd` minus spend/block price).
   - Evaluates unresolved-cohort worst-case bounds when an audit specifies fixed denominators with pending adjudications.

4. **Creative Intelligence (`agent/creative_analyzer.py`)**:
   - Checks ad copy language (e.g., Telugu vs. English), CTA labels (`Book Now` vs. `Learn More` vs. `Request a demo`), caption-only rules, single-image vs. carousel constraints, storefront crop rules (e.g., top 76% crop), and video playback segment bounds (`video_segment_metrics.sqlite`) against `prompts/media_catalog.json` (verified against `dataset/media/`).
   - Recommends video opening cuts using segment-level `cta_clicks / playbacks_at_start` when opening scenes are not locked by placement rules.

5. **A/B Comparison & Test Design (`agent/comparison_engine.py`)**:
   - **Completed comparisons**: Reconstructs `ab_tests.sqlite` arms visible by `as_of`, aggregates pooled deliveries when disjoint cohorts are assigned, verifies primary and secondary metrics per arm, and attributes lift to a single element **only** when the comparison isolates that single element (otherwise explicitly noting multiple varied elements).
   - **Proposed tests**: Designs controlled single-variable follow-up tests with `arms`, `varied`, `held_fixed`, `decision_rule`, and exact `estimated_cost_usd`, `available_for_test_usd`, `fits_budget`, and `fits_deadline` (including Standard vs. Accelerated slot delivery & review-day arithmetic) without treating proposed tests as completed evidence.

6. **Budget Optimization (`agent/optimizer.py`)**:
   - **Mode 0 (Fixed multi-market bundles)**: Evaluates feasible non-overlapping combinations of fixed booking options subject to budget, SQLite scope/ad caps, combined secondary rate limits, and per-market rate limits.
   - **Mode 1 (Full-block / indivisible bookings)**: Selects at most one complete block maximizing projected net value or projected whole outcomes (or lowest CPO) while rejecting non-positive net-value blocks.
   - **Mode 2 (Divisible rollout)**: Ranks compliant, confirmed candidates by objective efficiency (`spend / outcomes` for `cost_per_outcome`, outcomes per dollar for `max_confirmed_outcomes`, positive net contribution per dollar for `net_value`) and allocates greedily up to scope `max_spend_usd` and active ad `max_spend_usd` caps, leaving unsupported budget in `unallocated_budget_usd`.

7. **Evaluator Methodology (`evaluation/main.py`)**:
   - Independently re-queries the dataset without using `planner.py`'s decision output, verifying all 37 sample regression cases and all 500 scored cases across four dimensions:
     - **Evidence**: `case_id`/`campaign_id` isolation, strict `as_of` cutoff compliance (no post-cutoff citations), valid joins, pending vs. confirmed integrity.
     - **Reasoning**: Independent metric recalculation parity, A/B test reconstruction completeness, proposed-test constraint validity, and creative grounding.
     - **Decisions**: Scope eligibility, creative and secondary compliance, budget reconciliation, scope/ad cap adherence, and positive-value rules.
     - **Output**: CSV header, 500 unique scored `case_id`s, valid single-line JSON arrays, non-empty rationales.
   - Outputs genuine per-case verdicts (`PASS` / `FAIL`) to `evaluation/evaluation.md`.

## Setup & Reproduction

### Prerequisites
- Python 3.11+
- Install dependencies from the repository root:

```bash
pip install -r code/requirements.txt
```

### Exact Commands to Reproduce

Run from the repository root (`hackerrank-orchestrate-december26/`):

1. **Run unit and sample regression tests**:
   ```bash
   python -m pytest code/tests -v
   ```

2. **Generate `output.csv`, scored traces (`code/evaluation/traces/scored_traces.jsonl`), and `code/evaluation/usage_report.md`**:
   ```bash
   python code/main.py
   ```

3. **Run the full evaluator and generate `code/evaluation/evaluation.md`**:
   ```bash
   python code/evaluation/main.py
   ```

## Model Usage & Reproducibility

- All pipeline calculations, SQLite joins, `as_of` cutoff filters, constraint checks, and budget optimizations are **100% deterministic** in Python (`agent/`), resulting in zero nondeterminism across runs.
- In the runtime environment used to produce the submitted `output.csv`, no external LLM API key was configured (`GEMINI_API_KEY` unset), so **0 external API calls and 0 API tokens ($0.00 cost)** were incurred, as documented in `evaluation/usage_report.md`.

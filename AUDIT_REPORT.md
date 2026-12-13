# Output-Quality Audit Report — Marketing Campaign Optimization Project

**Repository:** `hackerrank-orchestrate-december26`  
**Audit Date:** 2026-12-13  
**Scope:** Complete read-only output-quality audit of `output.csv` (500 scored requests), `code/agent/*`, `code/evaluation/*`, `code/prompts/*`, `code/tests/*`, and submission artifacts against `README.md`, `problem_statement.md`, `SUBMISSION.md`, `AGENTS.md`, `dataset/output_json.md`, and `dataset/sample_output.csv`.  
**Constraint Verification:** No existing code, dataset, or generated output files were modified or deleted during this audit.

---

## 1. Overall Assessment

**Verdict: Quantitative & Hard-Constraint Engine is Strong (500/500 valid), but Creative, Comparison, Evidence-Labeling, and Narrative Quality Has Material Gaps (Not Ready for Top-Score Submission Without Fixes).**

The deterministic pipeline (`code/agent/`) is rock-solid on SQLite data retrieval, strict `as_of` cutoff filtering, budget reconciliation, scope/ad cap enforcement, secondary metric limit checks, A/B pooling contamination detection, and CSV/JSON formatting. An independent raw-SQLite verification script run across all 500 cases in `output.csv` found **0 hard-constraint errors** (0 budget mismatches, 0 ineligible scope allocations, 0 cap violations, 0 post-cutoff citations, and 0 metric arithmetic errors), and all **11 existing `pytest` tests pass** (`0.72s`).

However, the project relies 100% on deterministic Python rules (`0` LLM calls; `GEMINI_API_KEY` unset) and a template-driven `CreativeAnalyzer` / `ComparisonEngine` / `CampaignPlanner` narrative layer. While `code/evaluation/evaluation.md` reports **500/500 PASS**, the evaluator imports `agent.metrics` and `agent.creative_analyzer` directly (making it partially circular) and does not inspect creative/copy quality, unanswered sub-questions, string truncation, false-positive test proposals, or mislabeled secondary metric details in `evidence_refs_json`.

### Key Audit Metrics at a Glance
| Check | Result |
| --- | --- |
| Existing `pytest` suite (`code/tests`) | **11/11 passed** in `0.72s` |
| `output.csv` row count & unique `case_id` coverage | **500/500** (`2,230,156` bytes, UTF-8 without BOM, LF line endings) |
| Independent SQLite check (budget, eligibility, caps, `as_of` cutoff) | **0 errors** across 500 cases (351 full, 145 partial, 4 zero-alloc) |
| `decision_metrics_json` arithmetic & pending/confirmed parity | **0 errors** across 1,107 candidate entries |
| `prompts/media_catalog.json` coverage vs `ads.sqlite` & `dataset/media/` | **88/88** assets mapped (0 missing, 0 orphaned) |
| Empty `creative_recommendations_json` (`[]`) | **326/500** (174 non-empty) |
| Empty `comparisons_json` (`[]`) | **299/500** (201 non-empty; 298 cases have both empty) |
| Generic boilerplate `creative_recommendations_json` | **64** cases (`primary copy / opening cue` canned template) |
| Mid-word truncated strings | **47** creative `reference` fields (120 chars); **82** proposed `arms` (70 chars) |
| False-positive creative rec + proposed test on `"Review the A/B report"` | **18** cases |
| Missing explicit creative/wording/visual deliverables | **10** cases (`creative_recommendations_json == []`) + **1** missing `comparisons_json` (`case_570`) |
| Factually wrong metric labels in `evidence_refs_json` | **4** refs across **2** cases (`case_382`, `case_429`) |
| Duplicate `source_id` entries in `evidence_refs_json` | **96** cases |
| Unanswered sub-questions in `rationale` | **12/12** funnel-vs-final cases; **44/44** breakdown cases; **15+** clean A/B claim/repeat cases; **207** `..` typos |

---

## 2. Requirements Coverage

### Covered Well
- **CSV Contract & Formatting (`README.md`, `SUBMISSION.md`, `dataset/output_json.md`)**: Exact 8 columns in exact order, 500 unique scored `case_id`s, UTF-8 without BOM, LF (`\n`) line endings, compact single-line JSON arrays, `[]` for empty lists, JSON `null` for pending/unavailable metrics, numeric `0` for confirmed zero counts.
- **Cutoff Enforcement (`as_of`)**: `evidence_engine.py` filters deliveries, outcome reports, secondary reports, ad limits (`reported_on` and `effective_on`), A/B tests, and video segment metrics against `as_of`. Independent SQLite audit confirmed **0 post-cutoff citations** in `evidence_refs_json`.
- **Report Precedence & Special Constraints**: Correctly handles operational dashboard placeholders vs signed reconciliations (`case_164`, `case_323`), indivisible full-block quotes and rounding down (`case_54`, `case_145`, `case_282`, `case_308`, `case_470`), multi-market fixed bundles (`case_293`, `case_442`), unresolved cohort worst-case bounds (`case_642`, `case_643`), shared caps (`case_82`), conditional settled-zero follow-up rules (`case_55` vs `case_83`), conditional return-risk proposals (`case_161` vs `case_449`), and `ad_limits` creative compliance checks (`case_52`, `case_638`, `case_639`, `case_75`, `case_101`, `case_162`, `case_188`, `case_237`, `case_513`, `case_570`, `case_625`).
- **A/B Test Pooling & Test Feasibility**: Correctly detects contaminated/unlinked refill cohorts in `ab_tests.sqlite` (`case_52`, `case_219`, `case_541`, `case_596`), avoids false pooling, and computes exact test costs and delivery/review-day deadlines (`case_50`, `case_88`, `case_138`, `case_426`, `case_433`, `case_459`).
- **Submission Artifacts (`SUBMISSION.md`, `AGENTS.md`)**: `code.zip` (22 files including `evaluation/evaluation.md` and `evaluation/usage_report.md`), `chat_transcript.zip` (`log.txt` and `agent-trace.zip` at root), and `output.csv` are present and untracked from Git.

### Partially Covered or Missing
- **Creative Deliverables (`problem_statement.md#how-to-use-creatives-and-peer-ads`, `dataset/output_json.md`)**: Fails to produce concrete new creative briefs (scene + headline/copy + CTA), concrete copy edits (instead of canned placeholders), and retention/preservation recommendations for placement-constrained ads.
- **Independent Evaluation (`problem_statement.md#evaluationmd-inside-codezip`)**: `code/evaluation/main.py` reuses `agent/` modules (`compute_all_candidates`, `CreativeAnalyzer`) rather than verifying independently, and does not check narrative completeness or creative deliverable quality.
- **Full Question Answering (`rationale` & `comparisons_json`)**: Multiple recurring question sub-prompts (funnel-vs-final discrepancies, which breakdown matters, where an A/B result can be repeated, Spanish language tagging, and what visual/copy cues to retain) are omitted from `rationale` and/or `creative_recommendations_json`.

---

## 3. Output Quality Issues

### 3.1 Empty `creative_recommendations_json` (326/500) and `comparisons_json` (299/500) — Validity Analysis
In the 37 worked samples (`dataset/sample_output.csv`), **30/37** cases legitimately have `creative_recommendations_json == []` and **30/37** have `comparisons_json == []` because pure budget-allocation, cap-reconciliation, metric-audit, or benchmark-rejection requests do not ask for creative changes or tests. Applying that same specification to the 500 scored requests:

- **`comparisons_json == []` (299 cases):**
  - **Valid (298 cases):** 288 pure allocation/metric/cap/full-block/bundle cases with no `ab_tests.sqlite` entries and no test proposal requested, plus **10 conditional settled-zero cases** (`case_83`, `case_210`, `case_232`, `case_235`, `case_260`, `case_263`, `case_366`, `case_406`, `case_432`, `case_525`) where the request explicitly says *"Recommend a follow-up creative test for ad_X only if the current cohort has a settled count of zero"* and the cohort is still pending (so `[]` is required).
  - **Invalid (1 case):** `case_570` explicitly asks *"Suggest one wording change if we test this placement later."* Both `creative_recommendations_json` and `comparisons_json` are `[]`.
- **`creative_recommendations_json == []` (326 cases):**
  - **Valid (~316 cases):** Pure budget/cap/block/bundle/metric/benchmark/conditional-pending cases, plus 15 clean single-variable `"credits a single creative edit"` A/B cases where the completed test is already analyzed in `comparisons_json` and no new creative edit is requested.
  - **Invalid (10 cases):** Requests explicitly ask what visual cue, copy, button, on-screen wording, or shorter-cut element to retain, preserve, or test, yet `creative_recommendations_json` is `[]` (detailed in Section 4).

### 3.2 Generic Boilerplate in `creative_recommendations_json` (64 Cases) & Weak New-Creative Brief (`case_275`)
- `code/agent/creative_analyzer.py` (lines 722–731) emits an identical generic fallback across **64 cases**:
  - `"element": "primary copy / opening cue"`
  - `"proposed_change": "Test a single-variable edit on <ad_id> surfacing the key eligibility/fulfillment cue earlier in the copy or opening visual, holding audience, placement, offer, and CTA fixed."`
- Unlike `dataset/sample_output.csv` (where `case_30`, `case_636`, and `case_637` write actual concrete copy such as *"Replace the second sentence with 'In your practice organization, compare the generated release notes with the expected output.'"*), `output.csv` outputs the canned boilerplate even when the question asks to draft a specific sentence (`case_636`, `case_637` in `sample_run_output.csv`) or when the ad copy is already a single short sentence (`case_78` on `ad_219`).
- In **`case_275`** (the sole scored `new_creative_brief` request), `problem_statement.md` specifies: *"When a request asks for a new creative, give the client a brief they could use to make it. Describe the image or video scene, the headline or copy, and the call to action as applicable."* Instead, `creative_recommendations_json` dumps the raw `media_catalog.json` descriptions of **both** Ford Pro UK peer ads (`ad_77` Ranger truck and `ad_78` E-Transit Custom van) into `proposed_change` without writing a Renault headline/body copy, choosing one visual scene, or explaining in `rationale` which peer detail is worth borrowing and why.

### 3.3 Mid-Word String Truncation & Placeholder Arms (47 + 82 + 1 Cases)
- **`creative_recommendations_json.reference` (47 cases):** `creative_analyzer.py` slices `ad_copy[:120]`, cutting words mid-token (e.g., `case_55`: `"...choices you’ll need "`; `case_161`: `"...See available sizes for t"`).
- **`comparisons_json.arms` (82 cases):** `comparison_engine.py:588` slices `chg[:70]`, truncating treatment arm names mid-word or mid-parenthesis (e.g., `case_50`: `"Treatment (ad_01: Test a single-variable edit on ad_01 surfacing the key eligibility/ful)"`; `case_71`: `"Treatment (ad_200: Open with the segment from 00:03.2–00:04.4 within 53.9s source video ()"`).
- **Generic placeholder arms (1 case):** `case_103` emits `["Control (current rollout-ready creative)", "Treatment (single-element creative edit)"]` with `varied: ["single creative element"]`.

### 3.4 False-Positive Creative Recommendations & Proposed Tests (18 Cases)
- In **18 cases** asking *"Review the A/B report for <metric>. Can the team apply the proposed creative edit in <Market> before the next flight?"* (`case_85`, `case_89`, `case_128`, `case_196`, `case_200`, `case_222`, `case_251`, `case_302`, `case_399`, `case_415`, `case_437`, `case_458`, `case_471`, `case_474`, `case_479`, `case_528`, `case_550`, `case_561`), `creative_analyzer.py:670` triggers on `"creative edit" in ql`.
- Consequently, `output.csv` emits a spurious canned `creative_recommendations_json` entry AND a spurious `proposed` A/B test in `comparisons_json`—even when the question is solely asking whether the **already-tested** challenger ad from the completed `ab_tests.sqlite` experiment can be applied (e.g., `case_528` already funds challenger `ad_174`, yet tells the team to test editing `ad_174`!).

### 3.5 `evidence_refs_json` Mislabeled Metrics (2 Cases) & Duplicate `source_id`s (96 Cases)
- **Factually wrong secondary metric labels (`case_382`, `case_429`):** In `metrics.py:134-142`, `live_mode_misrouting_rate` reports are appended to `sec_reports_used`. Then `metrics.py:249-260` formats every report ID in `sec_reports_used` using `req.secondary_metric` (`first_attempt_assigned_test_link_share`), `sec_num_sum`, `sec_den_sum`, and `secondary_value`. This causes `evidence_refs_json` to falsely report `live_mode_misrouting_rate` records (`secondary-report_1182`, `secondary-report_1183`, `secondary-report_1217`, `secondary-report_1218`) as `"first_attempt_assigned_test_link_share was 95 of 100 (95.0%)."` (or `91/100`, `93/100`, `92/100`) when their actual values are `0/100`.
- **Duplicate `source_id` entries (96 cases):** `metrics.py` and `comparison_engine.py` generate different `detail` strings for the same `outcome-report_*` / `secondary-report_*` IDs (e.g., `case_41`, `case_47`, `case_48`, `case_52`, `case_58`), bypassing `(source_id, detail)` deduplication in `planner.py:199`.

### 3.6 `rationale` Completeness & Formatting Issues
- **Double-period artifacts (207 cases):** Rejection strings ending in `.` are joined with another `.` (`"...fails <= 10.0%.."`).
- **Unanswered sub-questions in `rationale`:**
  - **12/12** `funnel_vs_final_disagree` cases (`case_65`, `case_67`, `case_135`, `case_155`, `case_199`, `case_202`, `case_272`, `case_329`, `case_339`, `case_548`, `case_554`, `case_604`) do not explain why the funnel metric and final confirmed outcome disagree.
  - **44/44** *"Explain which breakdown matters"* cases (`case_49`, `case_90`, `case_94`, `case_117`, `case_169`, `case_255`, `case_538`, etc.) do not explain why scope/ad-level confirmed outcome efficiency and secondary-limit compliance matter over aggregate impressions/clicks/funnel counts.
  - **15+** clean `"credits a single creative edit"` cases (`case_41`, `case_47`, `case_48`, `case_166`, `case_317`, `case_318`, `case_337`, `case_378`, etc.) omit *"what can we claim and where could we repeat it"* in plain terms, pasting raw arm strings instead.
  - **96/96** cases with completed `ab_tests`: `rationale` pastes the entire raw `finding` string verbatim (which can be 600+ characters) instead of a concise executive synthesis.

---

## 4. Missing Deliverables

| Category | Count | Affected `case_id`s | What the Specification / Question Requires vs. What Was Produced |
| --- | --- | --- | --- |
| Placement visual/copy/CTA retention rules | 9 | `case_75`, `case_101`, `case_103`, `case_162`, `case_188`, `case_237`, `case_513`, `case_570`, `case_625` | Questions explicitly ask what visual cue, caption, button, on-screen wording, or render detail must stay/carry over/be preserved (or changed in `case_570`). `creative_recommendations_json` is `[]` in all 9, `comparisons_json` is `[]` in `case_570`, and `rationale` fails to state the required cues for the funded/blocked ads. |
| Shorter video cut & kept elements | 1 | `case_614` | Asks *"Explain what you would keep in a shorter version"* using live production sign-off and footage. `creative_recommendations_json` is `[]`, and `rationale` omits keeping the physical Postal Service sign and presenter's purple gift message board (`ad-limit_680`) and segment CTA performance (`video-segment_465`). |
| Concrete new creative brief (scene + copy/headline + CTA) | 1 | `case_275` | `creative_recommendations_json` exists (`ad_variant_id: null`), but lacks concrete Renault ad copy/headline, chooses no single scene (dumps both Ford `ad_77` and `ad_78`), and `rationale` omits why the peer idea helps test-drive conversion. |
| Concrete copy/headline rewrites (instead of canned placeholder) | 64 | e.g. `case_50`, `case_78`, `case_86`, `case_109`, `case_119`, `case_124`, `case_131`, `case_132`, `case_157`, `case_160` | Questions ask for a follow-up test / copy edit / opening edit; `creative_recommendations_json` emits a generic `"surfacing the key eligibility/fulfillment cue earlier"` template rather than actual ad-specific copy, headline, or scene edits. |
| Audience/channel/market repeat explanation | 15+ | `case_41`, `case_47`, `case_48`, `case_166`, `case_317`, `case_318`, `case_337`, `case_378`, etc. | Asks *"where could we repeat it?"* — `rationale` does not identify eligible peer/sibling markets/channels or scope transferability constraints. |
| Funnel vs. confirmed outcome discrepancy explanation | 12 | `case_65`, `case_67`, `case_135`, `case_155`, `case_199`, `case_202`, `case_272`, `case_329`, `case_339`, `case_548`, `case_554`, `case_604` | Asks *"why [funnel stage] and the final result disagree"* — completely omitted from `rationale` despite `funnel_counts` already being collected in `metrics.py`. |

---

## 5. Invalid or Inconsistent Decisions

1. **Logical contradiction in `comparisons_json` (`held_fixed` vs `varied`)**: In video-opening proposed tests (e.g., **`case_71`**, **`case_86`**, **`case_126`**, **`case_246`**), `comparison_engine.py:601-602` appends `"media asset"` to `held_fixed` because `"video"`/`"copy"` triggered or `held_fixed` logic misfired, even when `varied` is `["video opening"]` (cutting the video asset to a different opening timestamp alters the media asset).
2. **Nonsensical creative edit on single-sentence ads (`case_78` and similar)**: `ad_219` copy is a single sentence (`"See available sizes for the Nike Air Monarch IV before ordering."`), yet `creative_recommendations_json` recommends `"surfacing the key eligibility/fulfillment cue earlier in the copy or opening visual"` when the question asked to preserve the approved SKU presentation and propose a valid next edit.
3. **Contradictory `creative_recommendations_json` + `proposed` test on completed A/B check (`case_528`, `case_550`, etc. — 18 cases)**: After selecting and funding the winning variant from the completed A/B test (`ab-test_528`, `ab-test_550`), the planner proposes modifying and re-testing that exact winning ad without any request for a new test.
4. **Missing Spanish language detection (`case_642`, `case_643`)**: `comparison_engine.py:_detect_copy_language` checks only Telugu (`\u0c00-\u0c7f`) and Devanagari (`\u0900-\u097f`). In `case_642` and `case_643` (where the prompt explicitly states *"Both English and Spanish arms used the same video"*), `comparisons_json` reports `varied: ["ad copy"]` instead of identifying the copy language variation (`English` vs `Spanish`). Additionally, `case_642`'s `rationale` omits *"what evidence would change your decision"*.
5. **Misattributed `secondary_report` evidence (`case_382`, `case_429`)**: `evidence_refs_json` cites `live_mode_misrouting_rate` report IDs (`secondary-report_1182`, `secondary-report_1183`, `secondary-report_1217`, `secondary-report_1218`) with `first_attempt_assigned_test_link_share` percentages (`95%`, `91%`, `93%`, `92%`).
6. **Note on `allocations_json` & `unallocated_budget_usd`**: No invalid budget, eligibility, cap, or secondary-limit allocation decisions were found across any of the 500 scored cases.

---

## 6. Examples Using Actual Case IDs

- **`case_382` & `case_429` (False `evidence_refs_json` metric attribution):** Both cases require a separate zero-misroute `live_mode_misrouting_rate` check alongside `first_attempt_assigned_test_link_share`. While `allocations_json` is valid (`ad_107` in `scope_525` for `$140` in `case_382`; `$0` allocated / `$140` unallocated in `case_429`), `evidence_refs_json` attaches `first_attempt_assigned_test_link_share was 95 of 100 (95.0%).` to `secondary-report_1182` (which is actually a `live_mode_misrouting_rate` report).
- **`case_528` & `case_550` (False-positive creative rec & proposed test):** Questions ask *"Review the A/B report... Can the team apply the proposed creative edit in Colorado/Twin Cities before the next flight?"* The optimizer correctly funds the challenger (`ad_174` in `scope_211` for `$130` in `case_528`; `ad_145` in `scope_131` for `$125` in `case_550`), but `creative_analyzer.py` matches `"creative edit"` and generates a generic `creative_recommendations_json` + unrequested `proposed` test on the already-winning challenger.
- **`case_275` (Under-specified new creative brief):** Asks *"What should a small-fleet owner see in the image, and what should the ad say? Review Renault's existing ads and Ford Pro UK's creative. Explain which detail is worth borrowing..."* `creative_recommendations_json` dumps both Ford `ad_77` (Ranger pickup) and `ad_78` (E-Transit Custom) catalog summaries verbatim without concrete Renault headline/copy, and `rationale` omits the Ford comparison entirely.
- **`case_75`, `case_101`, `case_103`, `case_162`, `case_188`, `case_237`, `case_513`, `case_570`, `case_625` (Missing placement retention/creative deliverables):** `case_188` asks *"say what should stay if design creates a new still"* (needs: single image of real hand holding dark-red case with visible camera cutout from `ad-limit_662`/`ad-limit_665`); `case_570` asks *"Suggest one wording change if we test this placement later"* (both `creative_recommendations_json` and `comparisons_json` are `[]`); `case_103` has `creative_recommendations_json: []` and generic placeholder arms `["Control (current rollout-ready creative)", "Treatment (single-element creative edit)"]`.
- **`case_614` (Missing video cut recommendation):** Asks *"Explain what you would keep in a shorter version."* Funds `ad_21` (`scope_1373`, `$116`), leaves `$19` unallocated, but emits `creative_recommendations_json: []` and never mentions preserving the physical Postal Service sign and presenter's purple gift message board (`ad-limit_680`) or high-performing segment `video-segment_465` (`3.3s–4.8s`).
- **`case_642` & `case_643` (Spanish language detection & decision-change explanation):** Both `comparisons_json` entries list `varied: ["ad copy"]` instead of recognizing Spanish vs. English copy; `case_642` `rationale` omits what evidence would change the decision.
- **`case_65` & `case_199` (Unanswered funnel-vs-final discrepancy):** Ask why scheduled announcements (`case_65`) or playset carts/orders placed (`case_199`) disagree with final confirmed outcomes; `rationale` only reports the allocation without citing funnel counts vs. confirmed outcomes.
- **`case_50`, `case_55`, `case_71` (Truncated strings):** `case_50` and `case_71` `comparisons_json` treatment arms end mid-word/mid-paren (`...eligibility/ful)`, `...source video ()`); `case_55` `creative_recommendations_json.reference` cuts off mid-sentence at 120 chars.

---

## 7. Recommended Fixes, Prioritized by Severity

### P0 — Critical / Factual Accuracy
1. **Fix `evidence_refs_json` secondary metric labeling (`code/agent/metrics.py`):** Store `(report_id, metric_name, numerator, denominator, status, expected_date)` per secondary report rather than reusing the primary request's `secondary_metric` and `sec_num_sum/sec_den_sum` for `live_mode_misrouting_rate` (`case_382`, `case_429`).
2. **Deduplicate `evidence_refs_json` by `source_id` (`code/agent/planner.py`):** Merge or deduplicate citations sharing the same `source_id` across `metrics.py` and `comparison_engine.py` (fixes 96 cases).

### P1 — High / Missing Deliverables & False-Positive Outputs
3. **Stop triggering `creative_recommendations_json` & `proposed` tests on `"Review the A/B report ... Can the team apply the proposed creative edit"` (`creative_analyzer.py`, `comparison_engine.py`):** Exclude `"can the team apply the proposed creative edit"` from `asks_edit_or_brief` and `asks_proposal`; instead, answer in `rationale` whether the completed test's edit is cleared and passes the secondary limit (fixes 18 cases).
4. **Emit grounded `creative_recommendations_json` (and `rationale` explanations) for placement-retention & shorter-cut requests (`creative_analyzer.py`):** Handle `case_75`, `case_101`, `case_103`, `case_162`, `case_188`, `case_237`, `case_513`, `case_570`, `case_614`, and `case_625` by extracting the exact cleared visual/copy/CTA/on-screen/segment elements from active `ad_limits` + `media_catalog.json` + `video_segment_metrics` (`element: "approved visual & CTA cues to retain"` or `"shorter cut / preserved elements"`), and propose a concrete wording test for `case_570` and `case_103`.
5. **Replace the 64-case canned boilerplate & upgrade `case_275` new-creative brief (`creative_analyzer.py`):**
   - For copy/edit proposals (including `draft_creative_question`, video edits, and `case_636`/`case_637`-style verification prompts), generate specific, ad-grounded copy rewrites, headlines, CTAs, or visual/timestamp edits (leveraging `OptionalGeminiClient` when available, with rich deterministic per-campaign/ad-copy rules as fallback).
   - For `case_275`, choose the single most relevant peer cue (`ad_78` Ford E-Transit Custom dusk unloading scene for small-fleet vans, not `ad_77` Ranger pickup), write a concrete Renault scene description, headline, body copy, and `'Book Now'` CTA, and explain in `rationale` why it helps drive test-drive attendance.

### P2 — Medium / Reasoning, Narrative Completeness & Evaluator Independence
6. **Eliminate mid-word truncation & `held_fixed` contradictions (`creative_analyzer.py`, `comparison_engine.py`):**
   - Replace `ad_copy[:120]` and `chg[:70]` with word-boundary / full-sentence or concise arm naming (`"Control (ad_13 current opening)"` / `"Treatment (ad_13 00:03–00:04 phone-shot opener)"`) so no `reference` (47 cases) or `arms` label (82 cases) is cut mid-word.
   - Do not add `"media asset"` to `held_fixed` when `varied` is `"video opening"`.
7. **Add Spanish language detection in `comparison_engine.py` (`_detect_copy_language`):** Detect Spanish copy markers (`prueba`, `español`, `enlace`, `cliente`, `¿`, `ñ`, accented vowels) so `case_642` and `case_643` accurately report English vs. Spanish copy variation.
8. **Answer all sub-questions in `rationale` & clean formatting (`planner.py`):**
   - Add concise explanations for `funnel_vs_final_disagree` (12 cases using `funnel_counts`), `explain which breakdown matters` (44 cases), `what can we claim and where could we repeat it` (15+ clean A/B cases), `case_642` decision-change trigger, and `case_275` peer insight.
   - Replace raw `finding` dumps with concise A/B summaries and fix `..` double-period concatenation (207 cases).
9. **Make `code/evaluation/main.py` & `code/tests/` non-circular and output-quality aware:** Compute ground-truth metrics/constraints without calling `agent.metrics` or `agent.creative_analyzer` compliance directly, and add assertions checking for truncated arms/references, mislabeled `evidence_refs_json`, duplicate `source_id`s, generic placeholders, and unanswered prompt sub-questions.

---

## 8. Final Readiness Assessment

- **Can `output.csv` be submitted as-is for hard constraint / numeric checks?** Yes—all 500 rows pass schema, budget, scope eligibility, spend/capacity caps, secondary limits, `as_of` cutoffs, and `decision_metrics_json` arithmetic with 0 errors.
- **Is it ready for full holistic grading (creative deliverables, A/B design quality, evidence accuracy, and rationale completeness)?** **No — Conditional Hold.** Addressing the **P0** (`evidence_refs_json` mislabeling in `case_382`/`case_429` and duplicate `source_id`s) and **P1** (18 false-positive creative/test outputs, 10 missing placement/video creative deliverables, 64 boilerplate edits, and `case_275` brief) issues—followed by regenerating `output.csv`, `scored_traces.jsonl`, `evaluation.md`, `usage_report.md`, `code.zip`, and `chat_transcript.zip`—will bring the solution from a strong deterministic baseline to full end-to-end submission quality.

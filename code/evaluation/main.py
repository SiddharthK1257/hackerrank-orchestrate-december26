"""Comprehensive automated evaluator for the 37 sample cases and all 500 scored cases.

Verifies Evidence, Reasoning, Decisions, and Output Schema independently against
the raw SQLite databases, campaign briefs, and cutoff rules, and generates
code/evaluation/evaluation.md with one verdict per scored case_id.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

CODE_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = CODE_DIR.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from agent.creative_analyzer import CreativeAnalyzer
from agent.data_loader import DatasetRepository
from agent.evidence_engine import (
    filter_bundle_by_cutoff,
    parse_request_constraints,
    select_active_ad_limit,
    select_authoritative_outcome_report,
    select_authoritative_secondary_report,
)
from agent.metrics import compute_all_candidates
from agent.planner import CampaignPlanner
from agent.validator import REQUIRED_COLUMNS


def _load_traces(traces_path: Path) -> dict[str, dict[str, Any]]:
    traces: dict[str, dict[str, Any]] = {}
    if not traces_path.exists():
        return traces
    with open(traces_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            if "case_id" in obj:
                traces[obj["case_id"]] = obj
    return traces


def _evaluate_sample_regression(repo: DatasetRepository, analyzer: CreativeAnalyzer) -> dict[str, Any]:
    planner = CampaignPlanner(repo, analyzer)
    sample_reqs = repo.load_requests("sample_marketing_requests.csv")
    expected_rows = repo.load_sample_outputs("sample_output.csv")
    failures: list[str] = []

    for req in sample_reqs:
        got_row, _ = planner.plan_case(req)
        exp_row = expected_rows[req.case_id]

        got_alloc = sorted(
            (a["ad_variant_id"], a["scope"]["scope_id"], round(float(a["allocation_usd"]), 2))
            for a in json.loads(got_row["allocations_json"])
        )
        exp_alloc = sorted(
            (a["ad_variant_id"], a["scope"]["scope_id"], round(float(a["allocation_usd"]), 2))
            for a in json.loads(exp_row["allocations_json"])
        )
        if got_alloc != exp_alloc:
            failures.append(f"{req.case_id}: alloc {got_alloc} != {exp_alloc}")

        if round(float(got_row["unallocated_budget_usd"]), 2) != round(float(exp_row["unallocated_budget_usd"]), 2):
            failures.append(f"{req.case_id}: unalloc mismatch")

        got_m = {(m["scope"]["scope_id"], m["ad_variant_id"]): m for m in json.loads(got_row["decision_metrics_json"])}
        exp_m = {(m["scope"]["scope_id"], m["ad_variant_id"]): m for m in json.loads(exp_row["decision_metrics_json"])}
        for key, em in exp_m.items():
            gm = got_m.get(key)
            if not gm or gm["primary"]["status"] != em["primary"]["status"] or gm["primary"]["value"] != em["primary"]["value"]:
                failures.append(f"{req.case_id} {key}: primary mismatch")
            if not gm or gm["secondary"]["status"] != em["secondary"]["status"] or gm["secondary"]["meets_limit"] != em["secondary"]["meets_limit"]:
                failures.append(f"{req.case_id} {key}: secondary mismatch")

        got_c = sorted(c["status"] for c in json.loads(got_row["comparisons_json"]))
        exp_c = sorted(c["status"] for c in json.loads(exp_row["comparisons_json"]))
        if got_c != exp_c:
            failures.append(f"{req.case_id}: comparisons {got_c} != {exp_c}")

    return {
        "total": len(sample_reqs),
        "passed": len(sample_reqs) - len({f.split(":")[0] for f in failures}),
        "failures": failures,
    }


def evaluate_scored_run(
    dataset_dir: Path,
    output_csv: Path,
    traces_path: Path,
    eval_report_path: Path,
) -> dict[str, Any]:
    repo = DatasetRepository(dataset_dir)
    analyzer = CreativeAnalyzer(dataset_dir, CODE_DIR / "prompts" / "media_catalog.json")
    sample_summary = _evaluate_sample_regression(repo, analyzer)

    requests = repo.load_requests("marketing_requests.csv")
    req_by_id = {r.case_id: r for r in requests}
    traces_by_id = _load_traces(traces_path)

    with open(output_csv, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        actual_cols = reader.fieldnames
        rows = list(reader)

    schema_errors: list[str] = []
    if actual_cols != REQUIRED_COLUMNS:
        schema_errors.append(f"Header mismatch: {actual_cols} != {REQUIRED_COLUMNS}")
    if len(rows) != len(requests):
        schema_errors.append(f"Row count mismatch: {len(rows)} != {len(requests)}")

    row_by_id: dict[str, dict[str, str]] = {}
    dup_ids: set[str] = set()
    for r in rows:
        cid = r.get("case_id", "")
        if cid in row_by_id:
            dup_ids.add(cid)
        row_by_id[cid] = r

    case_verdicts: list[dict[str, Any]] = []
    pass_count = 0
    dim_counts = {"evidence": 0, "reasoning": 0, "decision": 0, "output": 0}

    for req in requests:
        cid = req.case_id
        ev_errs: list[str] = []
        rs_errs: list[str] = []
        dc_errs: list[str] = []
        out_errs: list[str] = []

        if cid in dup_ids:
            out_errs.append("Duplicate case_id in output.csv")
        row = row_by_id.get(cid)
        if row is None:
            out_errs.append("Missing case_id in output.csv")
            case_verdicts.append({
                "case_id": cid,
                "campaign_id": req.campaign_id,
                "verdict": "FAIL",
                "evidence_ok": False,
                "reasoning_ok": False,
                "decision_ok": False,
                "output_ok": False,
                "details": "Missing row in output.csv.",
            })
            continue

        # D. Output JSON checks
        parsed: dict[str, list[Any]] = {}
        for col in [
            "allocations_json",
            "decision_metrics_json",
            "creative_recommendations_json",
            "comparisons_json",
            "evidence_refs_json",
        ]:
            raw = row.get(col, "")
            if "\n" in raw or "\r" in raw:
                out_errs.append(f"{col} is not single-line")
            try:
                val = json.loads(raw)
                if not isinstance(val, list):
                    out_errs.append(f"{col} is not a JSON array")
                else:
                    parsed[col] = val
            except Exception as exc:
                out_errs.append(f"{col} invalid JSON: {exc}")
                parsed[col] = []

        if not (row.get("rationale") or "").strip():
            out_errs.append("Empty rationale")

        try:
            unalloc = float(row.get("unallocated_budget_usd", "nan"))
        except ValueError:
            out_errs.append("Non-numeric unallocated_budget_usd")
            unalloc = 0.0

        # Retrieve raw and cutoff-filtered ground-truth bundle
        raw_bundle = repo.get_raw_case_bundle(req)
        bundle = filter_bundle_by_cutoff(raw_bundle)
        cands, constraints = compute_all_candidates(bundle)
        for c in cands:
            ass = analyzer.assess_candidate_compliance(c, bundle, constraints)
            c.creative_compliant = ass.compliant
            c.creative_rejection_reasons = ass.reasons
        cand_map = {(c.scope_id, c.ad_id): c for c in cands}
        scope_map = {s.scope_id: s for s in bundle.scopes}

        # A. Evidence checks
        if not bundle.brief_text:
            ev_errs.append(f"Missing brief for {req.campaign_id}")
        trace = traces_by_id.get(cid)
        if trace is None:
            ev_errs.append("Missing agent trace record")
        elif trace.get("campaign_id") != req.campaign_id or trace.get("as_of") != req.as_of:
            ev_errs.append("Trace campaign_id/as_of mismatch")

        excluded_set = set(bundle.excluded_after_cutoff_ids)
        ev_refs = parsed["evidence_refs_json"]
        cited_ids = {str(r.get("source_id", "")) for r in ev_refs}
        if req.case_id not in cited_ids:
            ev_errs.append("case_id not cited in evidence_refs_json")
        if req.campaign_id not in cited_ids:
            ev_errs.append("campaign_id not cited in evidence_refs_json")

        leaked = cited_ids & excluded_set
        if leaked:
            ev_errs.append(f"Post-cutoff record(s) cited: {sorted(leaked)}")

        # Check all cited IDs belong to this case/campaign
        valid_ids = {req.case_id, req.campaign_id}
        valid_ids.update(scope_map.keys())
        valid_ids.update(bundle.ads_by_id.keys())
        for dels in bundle.deliveries_by_scope.values():
            for d in dels:
                valid_ids.add(d.delivery_id)
        for _, _, d in bundle.peer_deliveries:
            valid_ids.add(d.delivery_id)
        for outs in bundle.outcomes_by_delivery.values():
            for o in outs:
                valid_ids.add(o.report_id)
        for secs in bundle.secondaries_by_delivery.values():
            for s in secs:
                valid_ids.add(s.report_id)
        for lims in bundle.ad_limits_by_scope_ad.values():
            for l in lims:
                valid_ids.add(l.limit_id)
        valid_ids.update(bundle.ab_tests_by_comparison.keys())
        for vlist in bundle.video_segments_by_delivery.values():
            for v in vlist:
                valid_ids.add(v.segment_report_id)

        foreign_ids = {sid for sid in cited_ids if sid and sid not in valid_ids}
        if foreign_ids:
            ev_errs.append(f"Foreign/unknown source_ids cited: {sorted(foreign_ids)}")

        # B. Reasoning checks
        dm_list = parsed["decision_metrics_json"]
        dm_map = {((m.get("scope") or {}).get("scope_id"), m.get("ad_variant_id")): m for m in dm_list}
        for c in cands:
            if c.scope.eligible != 1 and any(x.scope.eligible == 1 for x in cands):
                continue
            dm = dm_map.get((c.scope_id, c.ad_id))
            if dm is None:
                rs_errs.append(f"Missing decision_metric for ({c.scope_id}, {c.ad_id})")
                continue
            prim = dm.get("primary", {})
            sec = dm.get("secondary", {})
            if prim.get("status") != c.primary_status:
                rs_errs.append(f"Primary status mismatch on ({c.scope_id}, {c.ad_id}): {prim.get('status')} != {c.primary_status}")
            exp_pval = round(c.primary_value, 2) if c.primary_value is not None else None
            got_pval = round(float(prim["value"]), 2) if prim.get("value") is not None else None
            if exp_pval != got_pval:
                rs_errs.append(f"Primary value mismatch on ({c.scope_id}, {c.ad_id}): {got_pval} != {exp_pval}")
            if sec.get("status") != c.secondary_status:
                rs_errs.append(f"Secondary status mismatch on ({c.scope_id}, {c.ad_id}): {sec.get('status')} != {c.secondary_status}")
            if sec.get("meets_limit") != c.meets_limit:
                rs_errs.append(f"meets_limit mismatch on ({c.scope_id}, {c.ad_id}): {sec.get('meets_limit')} != {c.meets_limit}")
            if c.secondary_status == "pending" and sec.get("meets_limit") is True:
                rs_errs.append(f"Pending secondary treated as pass on ({c.scope_id}, {c.ad_id})")

        # A/B comparison checks
        comps = parsed["comparisons_json"]
        analyzed_by_id = {cp.get("comparison_id"): cp for cp in comps if cp.get("status") == "analyzed"}
        analyzed_ids = set(analyzed_by_id.keys())
        expected_ab_ids = set(bundle.ab_tests_by_comparison.keys())
        if expected_ab_ids - analyzed_ids:
            rs_errs.append(f"Missing completed A/B analysis for {sorted(expected_ab_ids - analyzed_ids)}")
        if analyzed_ids & excluded_set:
            rs_errs.append("Analyzed comparison violates as_of cutoff")

        invalid_pool_markers = [
            "cannot clear household overlap",
            "cannot be joined back",
            "never used the first-install assignment roster",
            "contains repeat shoppers",
            "reconcile within each delivery only",
        ]
        has_invalid_ab_pool = False
        for ab_id, ab_rows in bundle.ab_tests_by_comparison.items():
            ab_blob = " ".join(r.assignment_method.lower() for r in ab_rows)
            if len(ab_rows) > 2 and any(m in ab_blob for m in invalid_pool_markers):
                has_invalid_ab_pool = True
                ac = analyzed_by_id.get(ab_id, {})
                finding_low = str(ac.get("finding", "")).lower()
                if "(pooled " in finding_low:
                    rs_errs.append(f"{ab_id} falsely pooled invalid/contaminated deliveries")
                if "invalid" not in finding_low:
                    rs_errs.append(f"{ab_id} did not flag invalid pooling")

        proposed_list = [cp for cp in comps if cp.get("status") == "proposed"]
        for cp in proposed_list:
            if not cp.get("arms") or not cp.get("varied") or not cp.get("held_fixed") or not cp.get("decision_rule"):
                rs_errs.append("Incomplete proposed test fields")
            if constraints.get("settled_zero_test_ad"):
                sz_ad = constraints["settled_zero_test_ad"]
                has_sz = any(
                    c.ad_id == sz_ad and c.scope.eligible == 1 and c.outcome_status == "confirmed" and c.qualifying_outcomes == 0
                    for c in cands
                )
                if not has_sz:
                    rs_errs.append(f"Proposed test generated even though {sz_ad} cohort is not settled at 0")

        ql = req.question.lower()
        if "if needed, propose" in ql and "return risk" in ql:
            has_ret_fail = any(c.scope.eligible == 1 and c.meets_limit is False for c in cands)
            if has_ret_fail and not proposed_list:
                rs_errs.append("Missing conditional return-risk proposed test after secondary failure")
            if not has_ret_fail and proposed_list:
                rs_errs.append("Proposed return-risk test even though all eligible candidates pass secondary limit")

        if "keep visible?" in ql and proposed_list:
            if any("approved creative & visual focus" in str(v).lower() for v in proposed_list[0].get("varied", [])):
                rs_errs.append("Placement-review proposed test varied placeholder instead of follow-up edit")

        needs_proposed = (
            bool(constraints.get("draft_creative_question"))
            or (
                has_invalid_ab_pool
                and any(k in ql for k in ["rerun", "clean comparison", "different assignment", "inconclusive"])
            )
            or any(
                k in ql
                for k in [
                    "recommend a comparison",
                    "recommend a test",
                    "recommend an a/b",
                    "a/b design",
                    "separate test slot",
                    "opening test",
                    "opening-copy test",
                    "test that surfaces",
                    "price the london video experiment",
                ]
            )
        ) and not constraints.get("settled_zero_test_ad")
        if needs_proposed and not proposed_list:
            rs_errs.append("Missing required proposed A/B comparison for test/slot/rerun request")

        active_lim_text = " ".join(
            act.reason
            for lims in bundle.ad_limits_by_scope_ad.values()
            for act in [select_active_ad_limit(lims, req.as_of)]
            if act is not None
        )
        has_test_price = bool(
            re.search(r"(?:per|for each)\s*(?:proposed test\s*)?arm|media floor is \$|standard costs \$", req.question + " " + active_lim_text, re.I)
        )
        has_test_schedule = "compute the result date" in active_lim_text.lower() or "per arm per day" in active_lim_text.lower() or "per arm each day" in active_lim_text.lower()
        if proposed_list and has_test_price:
            p0 = proposed_list[0]
            if "estimated_cost_usd" not in p0 or "available_for_test_usd" not in p0 or "fits_budget" not in p0:
                rs_errs.append("Proposed test missing required budget feasibility fields")
            elif abs(float(p0["available_for_test_usd"]) - unalloc) > 0.01:
                rs_errs.append(f"available_for_test_usd {p0['available_for_test_usd']} != unallocated {unalloc}")
        if proposed_list and has_test_schedule and "fits_deadline" not in proposed_list[0]:
            rs_errs.append("Proposed test missing fits_deadline for scheduled test slot")

        # Creative recommendation grounding checks
        crec_list = parsed["creative_recommendations_json"]
        if ("brief for one new" in ql or "new still-image" in ql) and (
            not crec_list or crec_list[0].get("ad_variant_id") is not None
        ):
            rs_errs.append("New creative brief must use ad_variant_id=null")
        for crec in crec_list:
            if not crec.get("element") or not crec.get("proposed_change"):
                rs_errs.append("Creative recommendation missing element or proposed_change")
            src = crec.get("source_id")
            if src and src not in valid_ids:
                rs_errs.append(f"Creative recommendation cites unknown source_id {src}")

        # C. Decision checks
        allocs = parsed["allocations_json"]
        total_alloc = sum(float(a.get("allocation_usd", 0)) for a in allocs)
        if abs((total_alloc + unalloc) - req.budget_usd) > 0.01:
            dc_errs.append(f"Budget mismatch: alloc {total_alloc} + unalloc {unalloc} != {req.budget_usd}")
        if unalloc < -1e-6:
            dc_errs.append(f"Negative unallocated_budget_usd {unalloc}")

        scope_spent: dict[str, float] = {}
        ad_spent: dict[str, float] = {}
        for a in allocs:
            ad_id = a.get("ad_variant_id")
            sc_id = (a.get("scope") or {}).get("scope_id")
            amt = float(a.get("allocation_usd", 0))
            if amt <= 0:
                dc_errs.append(f"Non-positive allocation {amt}")
            sc = scope_map.get(sc_id)
            if sc is None or sc.eligible != 1:
                dc_errs.append(f"Ineligible or unknown scope {sc_id}")
            cand = cand_map.get((sc_id, ad_id))
            if cand is None:
                dc_errs.append(f"Unknown candidate ({sc_id}, {ad_id})")
            else:
                if not cand.creative_compliant:
                    dc_errs.append(f"Creative-noncompliant ad funded: {ad_id} in {sc_id}")
                if cand.meets_limit is not True:
                    dc_errs.append(f"Secondary-noncompliant ad funded: {ad_id} in {sc_id}")
                if cand.outcome_status not in ("confirmed", "projected"):
                    dc_errs.append(f"Unconfirmed outcome funded: {ad_id} ({cand.outcome_status})")
                if cand.effective_ad_cap_usd is not None and amt > cand.effective_ad_cap_usd + 1e-6:
                    dc_errs.append(f"Ad cap exceeded: {amt} > {cand.effective_ad_cap_usd}")
                if cand.remaining_capacity is not None and cand.remaining_capacity <= 0:
                    dc_errs.append(f"Zero remaining capacity funded: {ad_id}")
                if req.objective == "net_value" and cand.primary_value is not None and cand.primary_value <= 0:
                    dc_errs.append(f"Non-positive net value funded: {cand.primary_value}")
            scope_spent[sc_id] = scope_spent.get(sc_id, 0.0) + amt
            if ad_id:
                ad_spent[ad_id] = ad_spent.get(ad_id, 0.0) + amt

        for sc_id, spent in scope_spent.items():
            sc = scope_map.get(sc_id)
            if sc and sc.max_spend_usd is not None and spent > sc.max_spend_usd + 1e-6:
                dc_errs.append(f"Scope cap exceeded in {sc_id}: {spent} > {sc.max_spend_usd}")

        for scap in constraints.get("shared_caps") or []:
            tot_shared = sum(ad_spent.get(aid, 0.0) for aid in scap["ads"])
            if tot_shared > float(scap["cap_usd"]) + 1e-6:
                dc_errs.append(f"Shared cap exceeded across {scap['ads']}: {tot_shared} > {scap['cap_usd']}")

        ev_ok = len(ev_errs) == 0
        rs_ok = len(rs_errs) == 0
        dc_ok = len(dc_errs) == 0
        out_ok = len(out_errs) == 0
        all_ok = ev_ok and rs_ok and dc_ok and out_ok

        if ev_ok:
            dim_counts["evidence"] += 1
        if rs_ok:
            dim_counts["reasoning"] += 1
        if dc_ok:
            dim_counts["decision"] += 1
        if out_ok:
            dim_counts["output"] += 1
        if all_ok:
            pass_count += 1

        all_errs = ev_errs + rs_errs + dc_errs + out_errs
        alloc_brief = ", ".join(f"{a['ad_variant_id']}@{a['scope']['scope_id']}=${a['allocation_usd']}" for a in allocs) or "none"
        detail_msg = (
            f"All checks passed (alloc=[{alloc_brief}], unalloc=${unalloc:g}, refs={len(ev_refs)}, comps={len(comps)}, recs={len(parsed['creative_recommendations_json'])})."
            if all_ok
            else "Failures: " + "; ".join(all_errs)
        )
        case_verdicts.append({
            "case_id": cid,
            "campaign_id": req.campaign_id,
            "verdict": "PASS" if all_ok else "FAIL",
            "evidence_ok": ev_ok,
            "reasoning_ok": rs_ok,
            "decision_ok": dc_ok,
            "output_ok": out_ok,
            "details": detail_msg,
        })

    # Write evaluation.md
    eval_report_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Marketing Campaign Agent Evaluation Report",
        "",
        "## Summary",
        "",
        f"- **Sample Regression Suite**: {sample_summary['passed']}/{sample_summary['total']} worked sample cases passed exact allocation, metric, and comparison parity.",
        f"- **Scored Cases Evaluated**: {len(requests)}",
        f"- **Overall Passed**: {pass_count}/{len(requests)}",
        f"- **Overall Failed**: {len(requests) - pass_count}/{len(requests)}",
        f"- **Evidence Checks Passed**: {dim_counts['evidence']}/{len(requests)}",
        f"- **Reasoning Checks Passed**: {dim_counts['reasoning']}/{len(requests)}",
        f"- **Decision & Constraint Checks Passed**: {dim_counts['decision']}/{len(requests)}",
        f"- **Output Schema Checks Passed**: {dim_counts['output']}/{len(requests)}",
        f"- **Global CSV Schema Errors**: {len(schema_errors)}",
        "",
    ]
    if schema_errors:
        lines.append("### Schema Errors")
        for se in schema_errors:
            lines.append(f"- {se}")
        lines.append("")

    if sample_summary["failures"]:
        lines.append("### Sample Regression Failures")
        for sf in sample_summary["failures"]:
            lines.append(f"- {sf}")
        lines.append("")

    lines.extend([
        "## Per-Case Verdicts (All 500 Scored Cases)",
        "",
        "| case_id | campaign_id | verdict | evidence | reasoning | decision | output | details |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for v in case_verdicts:
        esc_details = v["details"].replace("|", "\\|")
        lines.append(
            f"| {v['case_id']} | {v['campaign_id']} | **{v['verdict']}** | "
            f"{'PASS' if v['evidence_ok'] else 'FAIL'} | "
            f"{'PASS' if v['reasoning_ok'] else 'FAIL'} | "
            f"{'PASS' if v['decision_ok'] else 'FAIL'} | "
            f"{'PASS' if v['output_ok'] else 'FAIL'} | "
            f"{esc_details} |"
        )

    eval_report_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    return {
        "sample_regression": sample_summary,
        "scored_total": len(requests),
        "scored_passed": pass_count,
        "scored_failed": len(requests) - pass_count,
        "dimension_counts": dim_counts,
        "schema_errors": schema_errors,
        "report_path": str(eval_report_path),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Marketing Agent Run")
    parser.add_argument("--dataset", type=Path, default=REPO_ROOT / "dataset")
    parser.add_argument("--output", type=Path, default=REPO_ROOT / "output.csv")
    parser.add_argument("--traces", type=Path, default=CODE_DIR / "evaluation" / "traces" / "scored_traces.jsonl")
    parser.add_argument("--report", type=Path, default=CODE_DIR / "evaluation" / "evaluation.md")
    args = parser.parse_args()

    summary = evaluate_scored_run(args.dataset, args.output, args.traces, args.report)
    print(json.dumps(summary, indent=2))
    return 0 if (summary["scored_failed"] == 0 and not summary["schema_errors"] and not summary["sample_regression"]["failures"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())

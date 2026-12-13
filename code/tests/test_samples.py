"""Regression tests comparing the agent against all 37 worked sample plans."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = CODE_DIR.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from agent.creative_analyzer import CreativeAnalyzer
from agent.data_loader import DatasetRepository
from agent.planner import CampaignPlanner


def test_37_samples_allocations_and_metrics() -> None:
    dataset_dir = REPO_ROOT / "dataset"
    repo = DatasetRepository(dataset_dir)
    analyzer = CreativeAnalyzer(dataset_dir, CODE_DIR / "prompts" / "media_catalog.json")
    planner = CampaignPlanner(repo, analyzer)

    sample_reqs = repo.load_requests("sample_marketing_requests.csv")
    expected_rows = repo.load_sample_outputs("sample_output.csv")

    assert len(sample_reqs) == 37

    mismatches: list[str] = []
    for req in sample_reqs:
        got_row, _ = planner.plan_case(req)
        exp_row = expected_rows[req.case_id]

        got_alloc = json.loads(got_row["allocations_json"])
        exp_alloc = json.loads(exp_row["allocations_json"])

        # Normalize allocations as sorted tuples (ad_id, scope_id, amount)
        def norm_alloc(lst: list[dict]) -> list[tuple[str, str, float]]:
            return sorted(
                (a["ad_variant_id"], a["scope"]["scope_id"], round(float(a["allocation_usd"]), 2))
                for a in lst
            )

        if norm_alloc(got_alloc) != norm_alloc(exp_alloc):
            mismatches.append(f"{req.case_id} alloc: got {norm_alloc(got_alloc)} != exp {norm_alloc(exp_alloc)}")

        got_unalloc = round(float(got_row["unallocated_budget_usd"]), 2)
        exp_unalloc = round(float(exp_row["unallocated_budget_usd"]), 2)
        if got_unalloc != exp_unalloc:
            mismatches.append(f"{req.case_id} unalloc: got {got_unalloc} != exp {exp_unalloc}")

        # Check decision_metrics_json matches per (ad, scope)
        got_metrics = {
            (m["scope"]["scope_id"], m["ad_variant_id"]): m
            for m in json.loads(got_row["decision_metrics_json"])
        }
        exp_metrics = {
            (m["scope"]["scope_id"], m["ad_variant_id"]): m
            for m in json.loads(exp_row["decision_metrics_json"])
        }
        for key, em in exp_metrics.items():
            if key not in got_metrics:
                mismatches.append(f"{req.case_id} missing metric {key}")
                continue
            gm = got_metrics[key]
            if gm["primary"]["status"] != em["primary"]["status"] or gm["primary"]["value"] != em["primary"]["value"]:
                mismatches.append(f"{req.case_id} {key} primary: got {gm['primary']} != exp {em['primary']}")
            if gm["secondary"]["status"] != em["secondary"]["status"] or gm["secondary"]["meets_limit"] != em["secondary"]["meets_limit"]:
                mismatches.append(f"{req.case_id} {key} secondary: got {gm['secondary']} != exp {em['secondary']}")

        # Check creative_recommendations_json presence parity
        got_crec = json.loads(got_row["creative_recommendations_json"])
        exp_crec = json.loads(exp_row["creative_recommendations_json"])
        if bool(got_crec) != bool(exp_crec):
            mismatches.append(f"{req.case_id} creative_recs presence: got {len(got_crec)} != exp {len(exp_crec)}")

        # Check comparisons count & status
        got_comps = json.loads(got_row["comparisons_json"])
        exp_comps = json.loads(exp_row["comparisons_json"])
        got_statuses = sorted(c["status"] for c in got_comps)
        exp_statuses = sorted(c["status"] for c in exp_comps)
        if got_statuses != exp_statuses:
            mismatches.append(f"{req.case_id} comparisons status: got {got_statuses} != exp {exp_statuses}")

        # Check proposed test budget fields when expected has them
        for ec in exp_comps:
            if ec.get("status") == "proposed" and "fits_budget" in ec:
                gp = [c for c in got_comps if c.get("status") == "proposed"]
                if not gp or gp[0].get("fits_budget") != ec.get("fits_budget") or gp[0].get("estimated_cost_usd") != ec.get("estimated_cost_usd"):
                    mismatches.append(f"{req.case_id} proposed test budget: got {gp} != exp {ec}")

    assert not mismatches, "Sample mismatches:\n" + "\n".join(mismatches)

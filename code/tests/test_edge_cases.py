"""Regression tests for critical scored edge cases."""

from __future__ import annotations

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


def _make_planner() -> tuple[DatasetRepository, CampaignPlanner]:
    dataset_dir = REPO_ROOT / "dataset"
    repo = DatasetRepository(dataset_dir)
    analyzer = CreativeAnalyzer(dataset_dir, CODE_DIR / "prompts" / "media_catalog.json")
    return repo, CampaignPlanner(repo, analyzer)


def test_operational_dashboard_does_not_override_signed_reconciliation() -> None:
    repo, planner = _make_planner()
    reqs = {r.case_id: r for r in repo.load_requests("marketing_requests.csv")}

    row164, _ = planner.plan_case(reqs["case_164"])
    m164 = {m["ad_variant_id"]: m for m in json.loads(row164["decision_metrics_json"])}
    assert m164["ad_01"]["qualifying_outcomes"] == 23

    row323, _ = planner.plan_case(reqs["case_323"])
    m323 = {m["ad_variant_id"]: m for m in json.loads(row323["decision_metrics_json"])}
    assert m323["ad_01"]["qualifying_outcomes"] == 13
    alloc323 = json.loads(row323["allocations_json"])
    assert alloc323 == [{"ad_variant_id": "ad_05", "scope": {"scope_id": "scope_490"}, "allocation_usd": 120}]


def test_fixed_bundle_three_options_starbucks() -> None:
    repo, planner = _make_planner()
    reqs = {r.case_id: r for r in repo.load_requests("marketing_requests.csv")}

    # case_293: account-wide 10% limit allows Seattle video ($60) + Boston text ($60) = 20 orders
    row293, _ = planner.plan_case(reqs["case_293"])
    alloc293 = {(a["scope"]["scope_id"], a["ad_variant_id"]): a["allocation_usd"] for a in json.loads(row293["allocations_json"])}
    assert alloc293 == {("scope_291", "ad_13"): 60, ("scope_292", "ad_12"): 60}
    assert row293["unallocated_budget_usd"] == "0"

    # case_442: per-market 12% cap rejects Seattle standalone (15%), selects Two-market bundle ($42+$58) = 17 orders
    row442, _ = planner.plan_case(reqs["case_442"])
    alloc442 = {(a["scope"]["scope_id"], a["ad_variant_id"]): a["allocation_usd"] for a in json.loads(row442["allocations_json"])}
    assert alloc442 == {("scope_293", "ad_13"): 42, ("scope_294", "ad_12"): 58}
    assert row442["unallocated_budget_usd"] == "20"


def test_unresolved_cohort_worst_case_rate() -> None:
    repo, planner = _make_planner()
    reqs = {r.case_id: r for r in repo.load_requests("marketing_requests.csv")}

    # case_642: 0/98 adjudicated + 2 unresolved -> 2% worst-case <= 2% -> funds ad_191
    row642, _ = planner.plan_case(reqs["case_642"])
    alloc642 = json.loads(row642["allocations_json"])
    assert alloc642 == [{"ad_variant_id": "ad_191", "scope": {"scope_id": "scope_1462"}, "allocation_usd": 140}]

    # case_643: 1/98 adjudicated + 2 unresolved -> 3% worst-case > 2% -> rejects ad_191, funds ad_107
    row643, _ = planner.plan_case(reqs["case_643"])
    alloc643 = json.loads(row643["allocations_json"])
    assert alloc643 == [{"ad_variant_id": "ad_107", "scope": {"scope_id": "scope_1464"}, "allocation_usd": 140}]


def test_conditional_settled_zero_followup_test() -> None:
    repo, planner = _make_planner()
    reqs = {r.case_id: r for r in repo.load_requests("marketing_requests.csv")}

    # case_55: ad_46 cohort settled at 0 -> proposes test
    row55, _ = planner.plan_case(reqs["case_55"])
    comps55 = json.loads(row55["comparisons_json"])
    assert any(c.get("status") == "proposed" for c in comps55)

    # case_83: ad_75 cohort is still pending -> must NOT propose test
    row83, _ = planner.plan_case(reqs["case_83"])
    comps83 = json.loads(row83["comparisons_json"])
    assert not any(c.get("status") == "proposed" for c in comps83)

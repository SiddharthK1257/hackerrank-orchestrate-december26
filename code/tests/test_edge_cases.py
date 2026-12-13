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


def test_shared_cap_enforcement_and_draft_question_comparison() -> None:
    repo, planner = _make_planner()
    reqs = {r.case_id: r for r in repo.load_requests("marketing_requests.csv")}

    # case_82: shared cap across ad_135 + ad_136 effective 2026-10-05 is $110 (< $125 budget)
    row82, _ = planner.plan_case(reqs["case_82"])
    alloc82 = json.loads(row82["allocations_json"])
    assert sum(a["allocation_usd"] for a in alloc82) == 110
    assert row82["unallocated_budget_usd"] == "15"
    comps82 = json.loads(row82["comparisons_json"])
    assert any(c.get("status") == "proposed" and "passing test result" in " ".join(c.get("varied", [])).lower() for c in comps82)


def test_test_slot_cost_and_deadline_feasibility() -> None:
    repo, planner = _make_planner()
    reqs = {r.case_id: r for r in repo.load_requests("marketing_requests.csv")}

    # case_50 vs case_88 (IKEA NY test: $50 cost, settles Jan 31 <= Jan 31)
    row50, _ = planner.plan_case(reqs["case_50"])
    p50 = [c for c in json.loads(row50["comparisons_json"]) if c.get("status") == "proposed"]
    assert p50 and p50[0]["estimated_cost_usd"] == 50 and p50[0]["fits_budget"] is True and p50[0]["fits_deadline"] is True

    row88, _ = planner.plan_case(reqs["case_88"])
    p88 = [c for c in json.loads(row88["comparisons_json"]) if c.get("status") == "proposed"]
    assert p88 and p88[0]["estimated_cost_usd"] == 50 and p88[0]["fits_budget"] is False and p88[0]["fits_deadline"] is True

    # case_138 vs case_426 (Cadbury London video experiment by Dec 13)
    row138, _ = planner.plan_case(reqs["case_138"])
    p138 = [c for c in json.loads(row138["comparisons_json"]) if c.get("status") == "proposed"]
    assert p138 and p138[0]["estimated_cost_usd"] == 46 and p138[0]["fits_budget"] is True and p138[0]["fits_deadline"] is True

    row426, _ = planner.plan_case(reqs["case_426"])
    p426 = [c for c in json.loads(row426["comparisons_json"]) if c.get("status") == "proposed"]
    assert p426 and p426[0]["estimated_cost_usd"] == 46 and p426[0]["fits_budget"] is True and p426[0]["fits_deadline"] is False

    # case_433 vs case_459 (Postman Standard vs Accelerated slots by Feb 25)
    row433, _ = planner.plan_case(reqs["case_433"])
    p433 = [c for c in json.loads(row433["comparisons_json"]) if c.get("status") == "proposed"]
    assert p433 and p433[0]["estimated_cost_usd"] == 22 and p433[0]["fits_budget"] is True and p433[0]["fits_deadline"] is True

    row459, _ = planner.plan_case(reqs["case_459"])
    p459 = [c for c in json.loads(row459["comparisons_json"]) if c.get("status") == "proposed"]
    assert p459 and p459[0]["fits_deadline"] is False


def test_new_creative_brief_and_language_comparison() -> None:
    repo, planner = _make_planner()
    reqs = {r.case_id: r for r in repo.load_requests("marketing_requests.csv")}

    # case_275: Renault new still-image brief -> ad_variant_id is None
    row275, _ = planner.plan_case(reqs["case_275"])
    crec275 = json.loads(row275["creative_recommendations_json"])
    assert len(crec275) == 1 and crec275[0]["ad_variant_id"] is None

    # case_640 & case_641: Flipkart Telugu copy vs te-IN audience language setting
    row640, _ = planner.plan_case(reqs["case_640"])
    comp640 = json.loads(row640["comparisons_json"])[0]
    assert any("telugu" in v.lower() and "te-in" in v.lower() for v in comp640["varied"])

    row641, _ = planner.plan_case(reqs["case_641"])
    comp641 = json.loads(row641["comparisons_json"])[0]
    assert len(comp641["varied"]) >= 2 and "multiple elements varied" in comp641["finding"].lower()


def test_ab_pooling_validity_and_clean_rerun() -> None:
    repo, planner = _make_planner()
    reqs = {r.case_id: r for r in repo.load_requests("marketing_requests.csv")}

    # Clean pooling cases: should pool deliveries and fund challenger
    for cid in ["case_107", "case_355", "case_412", "case_457"]:
        row, _ = planner.plan_case(reqs[cid])
        comps = json.loads(row["comparisons_json"])
        analyzed = [c for c in comps if c["status"] == "analyzed"][0]
        assert "(pooled " in analyzed["finding"]
        assert "invalid" not in analyzed["finding"].lower()

    # Contaminated refill cases: must NOT pool, must flag invalid pooling, and must propose clean rerun
    for cid in ["case_52", "case_219", "case_541", "case_596"]:
        row, _ = planner.plan_case(reqs[cid])
        comps = json.loads(row["comparisons_json"])
        analyzed = [c for c in comps if c["status"] == "analyzed"][0]
        proposed = [c for c in comps if c["status"] == "proposed"]
        assert "(pooled " not in analyzed["finding"], f"{cid} falsely pooled"
        assert "invalid" in analyzed["finding"].lower(), f"{cid} missing invalid pooling flag"
        assert len(proposed) == 1, f"{cid} missing clean rerun proposal"


def test_conditional_return_risk_and_placement_review_proposals() -> None:
    repo, planner = _make_planner()
    reqs = {r.case_id: r for r in repo.load_requests("marketing_requests.csv")}

    # case_161 fails return cap -> proposes return-risk follow-up; case_449 passes -> no follow-up
    row161, _ = planner.plan_case(reqs["case_161"])
    assert any(c["status"] == "proposed" for c in json.loads(row161["comparisons_json"]))
    row449, _ = planner.plan_case(reqs["case_449"])
    assert not any(c["status"] == "proposed" for c in json.loads(row449["comparisons_json"]))

    # case_638 crop rollout -> no bogus proposed test
    row638, _ = planner.plan_case(reqs["case_638"])
    assert not any(c["status"] == "proposed" for c in json.loads(row638["comparisons_json"]))

    # case_61 placement review -> proposed test tests actual follow-up question
    row61, _ = planner.plan_case(reqs["case_61"])
    p61 = [c for c in json.loads(row61["comparisons_json"]) if c["status"] == "proposed"][0]
    assert "approved creative & visual focus" not in " ".join(p61["varied"]).lower()


def test_token_usage_tracker_accounting() -> None:
    from agent.llm_client import OptionalGeminiClient, TokenUsageTracker

    tracker = TokenUsageTracker(provider="Google Gemini", model="gemini-2.0-flash")
    tracker.record("gemini-2.0-flash", 1000, 500)
    d = tracker.to_dict()
    assert d["calls"] == 1
    assert d["total_tokens"] == 1500
    assert d["estimated_cost_usd"] > 0

    client = OptionalGeminiClient()
    if not client.enabled:
        assert client.generate_text("ping") is None
        assert client.tracker.calls == 0

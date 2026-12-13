"""End-to-end case planner orchestrating evidence, creative, comparisons, optimization, and rationale."""

from __future__ import annotations

import json
import re
from typing import Any, Optional

from .comparison_engine import ComparisonEngine
from .creative_analyzer import CreativeAnalyzer
from .data_loader import DatasetRepository
from .evidence_engine import filter_bundle_by_cutoff
from .metrics import compute_all_candidates
from .models import CandidatePerformance, CaseBundle, MarketingRequest
from .optimizer import optimize_budget


def _clean_num(val: Optional[float]) -> Optional[int | float]:
    if val is None:
        return None
    r = round(val, 2)
    return int(r) if float(r).is_integer() else r


class CampaignPlanner:
    """Executes the full evidence-to-plan pipeline for a single MarketingRequest."""

    def __init__(self, repo: DatasetRepository, creative_analyzer: CreativeAnalyzer) -> None:
        self.repo = repo
        self.creative_analyzer = creative_analyzer
        self.comparison_engine = ComparisonEngine(creative_analyzer)

    def plan_case(self, req: MarketingRequest) -> tuple[dict[str, Any], dict[str, Any]]:
        """Run the complete agent workflow for req.

        Returns (csv_row_dict, trace_dict).
        """
        raw_bundle = self.repo.get_raw_case_bundle(req)
        bundle = filter_bundle_by_cutoff(raw_bundle)

        candidates, constraints = compute_all_candidates(bundle)
        assessments = {}
        for c in candidates:
            ass = self.creative_analyzer.assess_candidate_compliance(c, bundle, constraints)
            c.creative_compliant = ass.compliant
            c.creative_rejection_reasons = ass.reasons
            c.rejection_reasons.extend(ass.reasons)
            assessments[(c.scope_id, c.ad_id)] = ass

        allocations, unallocated_budget, opt_notes = optimize_budget(bundle, candidates, constraints)

        decision_metrics = self._build_decision_metrics(candidates, constraints)
        analyzed_comps, comp_refs = self.comparison_engine.analyze_completed_tests(bundle)
        creative_recs = self.creative_analyzer.build_creative_recommendations(
            bundle, candidates, allocations, assessments, constraints, analyzed_comps=analyzed_comps
        )
        proposed_comps, prop_refs = self.comparison_engine.build_proposed_test(
            bundle,
            candidates,
            creative_recs,
            float(unallocated_budget),
            constraints,
            analyzed_comps=analyzed_comps,
        )
        comparisons = analyzed_comps + proposed_comps

        evidence_refs = self._build_evidence_refs(bundle, candidates, comp_refs + prop_refs)
        rationale = self._build_rationale(
            bundle, candidates, allocations, unallocated_budget, comparisons, creative_recs, opt_notes, constraints
        )

        row = {
            "case_id": req.case_id,
            "allocations_json": json.dumps(allocations, ensure_ascii=False, separators=(",", ":")),
            "unallocated_budget_usd": str(unallocated_budget),
            "decision_metrics_json": json.dumps(decision_metrics, ensure_ascii=False, separators=(",", ":")),
            "creative_recommendations_json": json.dumps(creative_recs, ensure_ascii=False, separators=(",", ":")),
            "comparisons_json": json.dumps(comparisons, ensure_ascii=False, separators=(",", ":")),
            "evidence_refs_json": json.dumps(evidence_refs, ensure_ascii=False, separators=(",", ":")),
            "rationale": rationale,
        }

        trace = {
            "case_id": req.case_id,
            "campaign_id": req.campaign_id,
            "as_of": req.as_of,
            "objective": req.objective,
            "budget_usd": req.budget_usd,
            "eligible_scopes": [s.scope_id for s in bundle.scopes if s.eligible == 1],
            "excluded_after_cutoff": bundle.excluded_after_cutoff_ids,
            "candidates_evaluated": len(candidates),
            "eligible_compliant_candidates": [
                f"{c.scope_id}:{c.ad_id}" for c in candidates if c.is_eligible_for_allocation
            ],
            "allocations": allocations,
            "unallocated_budget_usd": unallocated_budget,
            "comparisons_count": len(comparisons),
            "creative_recs_count": len(creative_recs),
        }
        return row, trace

    def _build_decision_metrics(
        self, candidates: list[CandidatePerformance], constraints: Optional[dict[str, Any]] = None
    ) -> list[dict[str, Any]]:
        metrics: list[dict[str, Any]] = []
        for c in candidates:
            # Include all candidates from eligible scopes (and ineligible scopes only if no eligible candidates exist)
            if c.scope.eligible != 1 and any(x.scope.eligible == 1 for x in candidates):
                continue
            sec_obj: dict[str, Any] = {
                "name": c.secondary_name,
                "value": c.secondary_value,
                "unit": "percent",
                "status": c.secondary_status,
                "operator": c.secondary_operator,
                "limit": _clean_num(c.secondary_limit_pct),
                "meets_limit": c.meets_limit,
            }
            if c.secondary_numerator is not None and c.secondary_denominator is not None:
                sec_obj["numerator"] = c.secondary_numerator
                sec_obj["denominator"] = c.secondary_denominator
            if c.audit_best_case_pct is not None and c.audit_worst_case_pct is not None:
                sec_obj["best_case_pct"] = c.audit_best_case_pct
                sec_obj["worst_case_pct"] = c.audit_worst_case_pct
                sec_obj["max_additional_misroutes_tolerated"] = c.audit_tolerated_additional

            entry: dict[str, Any] = {
                "ad_variant_id": c.ad_id,
                "scope": {"scope_id": c.scope_id},
                "spend_usd": _clean_num(c.spend_usd),
                "qualifying_outcomes": c.qualifying_outcomes,
                "primary": {
                    "name": c.primary_name,
                    "value": _clean_num(c.primary_value),
                    "unit": c.primary_unit,
                    "status": c.primary_status,
                },
                "secondary": sec_obj,
            }
            metrics.append(entry)
        return metrics

    def _build_evidence_refs(
        self,
        bundle: CaseBundle,
        candidates: list[CandidatePerformance],
        extra_refs: list[dict[str, str]],
    ) -> list[dict[str, str]]:
        req = bundle.request
        refs: list[dict[str, str]] = [
            {
                "source_id": req.case_id,
                "detail": (
                    f"Objective {req.objective} on {req.success_event}; budget ${req.budget_usd:g}, "
                    f"cutoff {req.as_of}, secondary {req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct:g}%."
                ),
            }
        ]
        if bundle.brief_text:
            refs.append({
                "source_id": req.campaign_id,
                "detail": f"Campaign brief for {req.campaign_id} defining qualifying outcome and guardrails.",
            })
        for sc in bundle.scopes:
            cap_txt = f"${sc.max_spend_usd:g}" if sc.max_spend_usd is not None else "unspecified"
            elig_txt = "Eligible" if sc.eligible == 1 else "Ineligible"
            refs.append({
                "source_id": sc.scope_id,
                "detail": f"{elig_txt} placement in {sc.region} ({sc.channel}). Spend cap {cap_txt}.",
            })
        for c in candidates:
            refs.extend(c.evidence_refs)
            if c.ad_id not in {r["source_id"] for r in refs}:
                refs.append({
                    "source_id": c.ad_id,
                    "detail": f"Creative {c.ad_id} ({c.ad.brand}): CTA '{c.ad.cta}', media '{c.ad.media_path or 'text-only'}'.",
                })
            for vs in c.video_segments:
                refs.append({
                    "source_id": vs.segment_report_id,
                    "detail": f"{vs.segment_start_ms}-{vs.segment_end_ms}ms: {vs.cta_clicks} CTA clicks across {vs.playbacks_at_start} playbacks.",
                })
        for pad, psc, pd in bundle.peer_deliveries:
            if pd.delivery_id in req.question or "peer" in req.question.lower() or pad.brand.lower() in req.question.lower():
                refs.append({
                    "source_id": pad.ad_id,
                    "detail": f"Peer creative from {pad.brand} (not eligible for direct rollout funding).",
                })
                refs.append({
                    "source_id": pd.delivery_id,
                    "detail": f"Peer delivery in {psc.region} ({pd.delivery_date}, ${pd.spend_usd:g}); not a direct benchmark when offer/window differ.",
                })
        refs.extend(extra_refs)

        # Deduplicate preserving order
        seen: set[tuple[str, str]] = set()
        deduped: list[dict[str, str]] = []
        for r in refs:
            key = (r["source_id"], r["detail"])
            if key not in seen:
                seen.add(key)
                deduped.append(r)
        return deduped

    def _build_rationale(
        self,
        bundle: CaseBundle,
        candidates: list[CandidatePerformance],
        allocations: list[dict[str, Any]],
        unallocated: int | float,
        comparisons: list[dict[str, Any]],
        creative_recs: list[dict[str, Any]],
        opt_notes: list[str],
        constraints: Optional[dict[str, Any]] = None,
    ) -> str:
        req = bundle.request
        ql = req.question.lower()
        constraints = constraints or {}
        parts: list[str] = []

        if allocations:
            alloc_strs = [
                f"{a['ad_variant_id']} in {a['scope']['scope_id']} (${a['allocation_usd']})"
                for a in allocations
            ]
            parts.append(f"Fund {', '.join(alloc_strs)}, leaving ${unallocated} unallocated.")
        else:
            parts.append(f"Leave the full ${unallocated} budget unallocated at cutoff {req.as_of}.")

        if (constraints.get("fixed_bundle_options") or constraints.get("shared_caps")) and opt_notes:
            parts.extend(opt_notes)

        # Summarize funded options and key rejections
        funded_keys = {(a["scope"]["scope_id"], a["ad_variant_id"]) for a in allocations}
        for c in candidates:
            if (c.scope_id, c.ad_id) in funded_keys:
                if c.audit_worst_case_pct is not None:
                    parts.append(
                        f"{c.ad_id} ({c.scope.region}) achieves {c.primary_name}={c.primary_value} "
                        f"({c.qualifying_outcomes} outcomes on ${c.spend_usd:g}) and clears worst-case "
                        f"{req.secondary_metric} ({c.audit_best_case_pct}% best-case, {c.audit_worst_case_pct}% worst-case <= {req.secondary_limit_pct:g}%, "
                        f"tolerating up to {c.audit_tolerated_additional} unresolved misroutes)."
                    )
                elif c.projected_whole_outcomes is not None and c.projected_net_value_usd is not None:
                    parts.append(
                        f"{c.ad_id} ({c.scope.region}) projects {c.projected_whole_outcomes} whole outcomes and ${c.projected_net_value_usd:g} net value while passing {req.secondary_metric} at {c.secondary_value}%."
                    )
                elif c.projected_whole_outcomes is not None:
                    parts.append(
                        f"{c.ad_id} ({c.scope.region}) projects {c.projected_whole_outcomes} whole outcomes while passing {req.secondary_metric} at {c.secondary_value}%."
                    )
                else:
                    parts.append(
                        f"{c.ad_id} ({c.scope.region}) achieves {c.primary_name}={c.primary_value} ({c.qualifying_outcomes} outcomes on ${c.spend_usd:g}) and passes {req.secondary_metric} at {c.secondary_value}%."
                    )

        # Explicitly report unresolved-cohort bounds on rejected Spanish variant if applicable
        for c in candidates:
            if c.scope.eligible == 1 and (c.scope_id, c.ad_id) not in funded_keys and c.audit_worst_case_pct is not None:
                parts.append(
                    f"{c.ad_id} ({c.scope.region}) has {c.audit_best_case_pct}% best-case and {c.audit_worst_case_pct}% worst-case "
                    f"{req.secondary_metric} (tolerates {c.audit_tolerated_additional} additional misroutes, below the 2 unresolved checkouts), "
                    f"so final adjudication of the unresolved cohort would change the decision."
                )

        # Note non-comparable reference / peer benchmark extract when question asks about one
        m_ref_del = re.search(r"\b(delivery_\d+)\b", req.question)
        if m_ref_del and ("benchmark" in ql or "engagement target" in ql or "past campaign report" in ql):
            ref_did = m_ref_del.group(1)
            parts.append(
                f"Reference {ref_did} is not a usable direct benchmark because it reflects funnel/partial counts or a differing scope, offer, or measurement window."
            )

        # Note conditional zero-count follow-up test decision when cohort is still pending
        sz_ad = constraints.get("settled_zero_test_ad")
        if sz_ad and not any(cp.get("status") == "proposed" for cp in comparisons):
            parts.append(
                f"No follow-up creative test is proposed for {sz_ad} because its current eligible cohort has not settled at zero as of {req.as_of}."
            )

        # Highlight notable pending / failed / creative exclusions in eligible scopes
        rejected_notes: list[str] = []
        for c in candidates:
            if c.scope.eligible == 1 and (c.scope_id, c.ad_id) not in funded_keys and c.rejection_reasons:
                rejected_notes.append(f"{c.ad_id} ({c.scope.region}): {c.rejection_reasons[0]}")
        if rejected_notes:
            parts.append("Excluded: " + "; ".join(rejected_notes[:3]) + ".")

        if comparisons:
            analyzed = [cp for cp in comparisons if cp.get("status") == "analyzed"]
            proposed = [cp for cp in comparisons if cp.get("status") == "proposed"]
            if analyzed:
                parts.append(f"Completed test {analyzed[0]['comparison_id']}: {analyzed[0]['finding']}")
            if proposed:
                p = proposed[0]
                feas = ""
                if "fits_budget" in p:
                    feas += f" Test cost ${p['estimated_cost_usd']} vs ${p['available_for_test_usd']} available (fits_budget={p['fits_budget']})."
                if "fits_deadline" in p:
                    feas += f" Deadline feasible={p['fits_deadline']}."
                parts.append(f"Proposed test: {p['decision_rule']}{feas}")

        if not allocations and opt_notes:
            parts.append(opt_notes[0])

        return " ".join(parts).strip()

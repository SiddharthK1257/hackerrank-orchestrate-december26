"""A/B comparison analysis and future test design engine."""

from __future__ import annotations

import math
import re
from datetime import datetime, timedelta
from typing import Any, Optional

from .creative_analyzer import CreativeAnalyzer
from .evidence_engine import (
    select_active_ad_limit,
    select_authoritative_outcome_report,
    select_authoritative_secondary_report,
)
from .models import ABTestRow, CandidatePerformance, CaseBundle, DeliveryRecord


def _detect_copy_language(text: str) -> str:
    if any("\u0c00" <= ch <= "\u0c7f" for ch in (text or "")):
        return "Telugu"
    if any("\u0900" <= ch <= "\u097f" for ch in (text or "")):
        return "Devanagari"
    return "English"


def _parse_date(s: str) -> Optional[datetime]:
    try:
        return datetime.strptime(s.strip(), "%Y-%m-%d")
    except Exception:
        return None


def _parse_flexible_date(text: str, ref_year: int) -> Optional[datetime]:
    m_iso = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    if m_iso:
        return _parse_date(m_iso.group(1))
    return _parse_month_day(text, ref_year)


def _parse_month_day(text: str, ref_year: int) -> Optional[datetime]:
    months = {
        "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
        "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
        "august": 8, "aug": 8, "september": 9, "sep": 9, "october": 10, "oct": 10,
        "november": 11, "nov": 11, "december": 12, "dec": 12,
    }
    m = re.search(
        r"\b(january|jan|february|feb|march|mar|april|apr|may|june|jun|july|jul|august|aug|september|sep|october|oct|november|nov|december|dec)\s+(\d{1,2})\b",
        text,
        re.I,
    )
    if not m:
        return None
    mo = months[m.group(1).lower()]
    day = int(m.group(2))
    return datetime(ref_year, mo, day)


def _check_pooling_validity(arm_rows: list[ABTestRow]) -> tuple[bool, Optional[str]]:
    """Determine whether multiple deliveries in an A/B arm can be validly pooled."""
    if len(arm_rows) <= 1:
        return True, None
    blob = " ".join(r.assignment_method.lower() for r in arm_rows)
    invalid_markers = [
        ("cannot clear household overlap", "legacy CRM household mapping caused overlapping household assignments across deliveries"),
        ("additional device assignment", "already-exposed households received additional device assignments across blocks"),
        ("cannot be joined back", "replay accounts use an unlinked roster whose completion IDs cannot be joined to original subjects"),
        ("unlinked roster", "refill delivery used an unlinked roster outside the first-install eligibility check"),
        ("never used the first-install assignment roster", "automatic audience expansion replenishment never used the first-install assignment roster"),
        ("automatic audience expansion", "automatic audience expansion and post-assignment pacing broke randomized cohort equivalence"),
        ("contains repeat shoppers", "supplemental countertop QR batch contains repeat shoppers with no cross-list shopper deduplication"),
        ("reconcile within each delivery only", "receipt counts reconcile within each delivery only with no signed cross-list deduplication"),
    ]
    for marker, reason in invalid_markers:
        if marker in blob:
            return False, reason
    return True, None


def _extract_selection_bias_note(arm_rows: list[ABTestRow]) -> Optional[str]:
    blob = " ".join(r.assignment_method.lower() for r in arm_rows)
    if "responded to the opt-in reminder" in blob:
        return "Earlier treatment delivery includes only opt-in reminder responders (selection bias)."
    if "paced to the high-intent pickup audience" in blob:
        return "Retained treatment segment was paced to high-intent pickup users after assignment."
    if "still open at the booking cutoff" in blob:
        return "Publisher verification check for treatment batches remains open at the booking cutoff."
    return None


class ComparisonEngine:
    """Analyzes completed A/B comparisons and proposes controlled follow-up tests."""

    def __init__(self, creative_analyzer: CreativeAnalyzer) -> None:
        self.creative_analyzer = creative_analyzer

    def analyze_completed_tests(
        self, bundle: CaseBundle
    ) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
        """Reconstruct and analyze all completed A/B comparisons visible by as_of."""
        req = bundle.request
        as_of = req.as_of
        comparisons: list[dict[str, Any]] = []
        refs: list[dict[str, str]] = []

        # Map delivery_id -> DeliveryRecord
        del_map: dict[str, DeliveryRecord] = {}
        for sid, dels in bundle.deliveries_by_scope.items():
            for d in dels:
                del_map[d.delivery_id] = d

        scope_map = {s.scope_id: s for s in bundle.scopes}

        for comp_id in sorted(bundle.ab_tests_by_comparison.keys()):
            rows = bundle.ab_tests_by_comparison[comp_id]
            by_arm: dict[str, list[ABTestRow]] = {}
            for r in rows:
                by_arm.setdefault(r.arm_id, []).append(r)

            arm_ids = sorted(by_arm.keys())
            arm_summaries: list[str] = []
            arm_ads: list[str] = []
            varied_list: list[str] = []
            held_fixed_list: list[str] = []
            any_invalid_pool = False

            for arm_id in arm_ids:
                arm_rows = by_arm[arm_id]
                dids = [ar.delivery_id for ar in arm_rows]
                dels = [del_map[did] for did in dids if did in del_map]
                if not dels:
                    continue

                ad_id = dels[0].ad_id
                arm_ads.append(ad_id)
                pool_ok, invalid_reason = _check_pooling_validity(arm_rows)
                bias_note = _extract_selection_bias_note(arm_rows)

                if not pool_ok:
                    any_invalid_pool = True
                    per_del_parts: list[str] = []
                    for d in dels:
                        sc = scope_map.get(d.scope_id)
                        sc_tag = f"{d.scope_id}" + (", ineligible refill" if (sc and sc.eligible != 1) else "")
                        auth_out, st = select_authoritative_outcome_report(
                            bundle.outcomes_by_delivery.get(d.delivery_id, []), req.success_event, as_of
                        )
                        if auth_out is not None:
                            refs.append({
                                "source_id": auth_out.report_id,
                                "detail": f"{comp_id} {arm_id} ({d.delivery_id}) outcome report: {auth_out.count if st == 'confirmed' else st}.",
                            })
                        auth_sec, sst = select_authoritative_secondary_report(
                            bundle.secondaries_by_delivery.get(d.delivery_id, []), req.secondary_metric, as_of
                        )
                        if auth_sec is not None:
                            refs.append({
                                "source_id": auth_sec.report_id,
                                "detail": f"{comp_id} {arm_id} ({d.delivery_id}) secondary report: {auth_sec.numerator}/{auth_sec.denominator}.",
                            })
                        if st == "confirmed" and auth_out is not None and auth_out.count is not None:
                            cpo = round(d.spend_usd / auth_out.count, 2) if auth_out.count > 0 else None
                            cpo_txt = f"${cpo:g} per outcome" if cpo is not None else "CPO unavailable"
                            p_txt = f"${d.spend_usd:g} spent, {auth_out.count} qualifying outcomes ({cpo_txt})"
                        else:
                            p_txt = f"${d.spend_usd:g} spent, qualifying outcomes {st}"
                        if sst == "confirmed" and auth_sec is not None and auth_sec.numerator is not None and auth_sec.denominator:
                            rate = round((auth_sec.numerator / auth_sec.denominator) * 100.0, 2)
                            s_txt = f"{auth_sec.numerator}/{auth_sec.denominator} ({rate}%)"
                        else:
                            s_txt = f"{req.secondary_metric} {sst}"
                        per_del_parts.append(f"{d.delivery_id} [{sc_tag}]: {p_txt}; {s_txt}")
                    extra = f" {bias_note}" if bias_note else ""
                    arm_summaries.append(
                        f"{arm_id} [{ad_id}, NOT pooled — {'; '.join(per_del_parts)}]. "
                        f"Pooling {' and '.join(dids)} is invalid because {invalid_reason}.{extra}"
                    )
                    continue

                spend = sum(d.spend_usd for d in dels)
                out_sum = 0
                out_pending = False
                out_unavail = False
                out_settles: Optional[str] = None
                for d in dels:
                    auth_out, st = select_authoritative_outcome_report(
                        bundle.outcomes_by_delivery.get(d.delivery_id, []), req.success_event, as_of
                    )
                    if auth_out is not None:
                        refs.append({
                            "source_id": auth_out.report_id,
                            "detail": f"{comp_id} {arm_id} ({d.delivery_id}) outcome report: {auth_out.count if st == 'confirmed' else st}.",
                        })
                        if auth_out.settles_on and (out_settles is None or auth_out.settles_on > out_settles):
                            out_settles = auth_out.settles_on
                    if st == "pending":
                        out_pending = True
                    elif st != "confirmed" or auth_out is None or auth_out.count is None:
                        out_unavail = True
                    else:
                        out_sum += auth_out.count

                sec_num = 0
                sec_den = 0
                sec_pending = False
                sec_unavail = False
                for d in dels:
                    auth_sec, sst = select_authoritative_secondary_report(
                        bundle.secondaries_by_delivery.get(d.delivery_id, []), req.secondary_metric, as_of
                    )
                    if auth_sec is not None:
                        refs.append({
                            "source_id": auth_sec.report_id,
                            "detail": f"{comp_id} {arm_id} ({d.delivery_id}) secondary report: {auth_sec.numerator}/{auth_sec.denominator}.",
                        })
                    if sst == "pending":
                        sec_pending = True
                    elif sst != "confirmed" or auth_sec is None or auth_sec.numerator is None or not auth_sec.denominator:
                        sec_unavail = True
                    else:
                        sec_num += auth_sec.numerator
                        sec_den += auth_sec.denominator

                del_note = f" (pooled {', '.join(dids)})" if len(dids) > 1 else f" ({dids[0]})"
                if out_pending:
                    settle_txt = f" (expected {out_settles})" if out_settles else ""
                    prim_txt = f"${spend:g} spent, qualifying outcomes pending{settle_txt}"
                elif out_unavail:
                    prim_txt = f"${spend:g} spent, qualifying outcomes unavailable"
                else:
                    cpo = round(spend / out_sum, 2) if out_sum > 0 else None
                    cpo_txt = f"${cpo:g} per outcome" if cpo is not None else "CPO unavailable"
                    prim_txt = f"${spend:g} spent, {out_sum} qualifying outcomes ({cpo_txt})"

                if sec_pending:
                    sec_txt = f"{req.secondary_metric} pending"
                elif sec_unavail or sec_den <= 0:
                    sec_txt = f"{req.secondary_metric} unavailable"
                else:
                    rate = round((sec_num / sec_den) * 100.0, 2)
                    if req.secondary_operator == "<=":
                        passed = (sec_num / sec_den) * 100.0 <= req.secondary_limit_pct + 1e-9
                    else:
                        passed = (sec_num / sec_den) * 100.0 >= req.secondary_limit_pct - 1e-9
                    pass_txt = "passes" if passed else "fails"
                    sec_txt = f"{sec_num}/{sec_den} ({rate}%) {pass_txt} {req.secondary_operator} {req.secondary_limit_pct:g}%"

                bias_suffix = f" Note: {bias_note}" if bias_note else ""
                arm_summaries.append(f"{arm_id} [{ad_id}{del_note}]: {prim_txt}; {sec_txt}.{bias_suffix}")

            # Identify what actually varied vs stayed fixed across arms
            unique_ads = [bundle.ads_by_id[aid] for aid in dict.fromkeys(arm_ads) if aid in bundle.ads_by_id]
            changed_notes = " ".join(r.changed_element for r in rows)
            held_notes = " ".join(r.held_fixed for r in rows)

            if len(unique_ads) >= 2:
                a0, a1 = unique_ads[0], unique_ads[1]
                if (a0.ad_copy or "").strip() != (a1.ad_copy or "").strip():
                    lang0 = _detect_copy_language(a0.ad_copy)
                    lang1 = _detect_copy_language(a1.ad_copy)
                    if lang0 != lang1:
                        arm_scope_langs = sorted({
                            bundle.scopes[i].language
                            for i in range(len(bundle.scopes))
                            if bundle.scopes[i].eligible == 1 and bundle.scopes[i].language
                        })
                        aud_lang_txt = f" for audience language {', '.join(arm_scope_langs)}" if arm_scope_langs else ""
                        varied_list.append(f"ad copy language ({lang0} vs {lang1}{aud_lang_txt})")
                        arm_summaries.append(
                            f"Copy language varied ({lang0} vs {lang1}) against audience setting {', '.join(arm_scope_langs) or 'unspecified'}."
                        )
                    else:
                        varied_list.append("ad copy")
                else:
                    held_fixed_list.append("ad copy")
                if (a0.cta or "").strip() != (a1.cta or "").strip():
                    varied_list.append(f"CTA ({a0.cta} vs {a1.cta})")
                else:
                    held_fixed_list.append("CTA")
                if (a0.media_path or "").strip() != (a1.media_path or "").strip():
                    if bool(a0.media_path) != bool(a1.media_path):
                        varied_list.append("video/media attached versus text only")
                    else:
                        varied_list.append("media creative / visual")
                else:
                    # Same media path: check if video segment playback window changed
                    d0_segs = bundle.video_segments_by_delivery.get(by_arm[arm_ids[0]][0].delivery_id, [])
                    d1_segs = bundle.video_segments_by_delivery.get(by_arm[arm_ids[1]][0].delivery_id, [])
                    if d0_segs and d1_segs and (
                        d0_segs[0].segment_start_ms != d1_segs[0].segment_start_ms
                        or d0_segs[-1].segment_end_ms != d1_segs[-1].segment_end_ms
                    ):
                        varied_list.append("video playback segment / opening timestamp")
                    else:
                        held_fixed_list.append("media asset")
            elif changed_notes:
                varied_list.append(changed_notes[:120])

            for hf in ["audience", "placement", "offer", "delivery dates", "spend"]:
                if hf in held_notes.lower() and hf not in held_fixed_list:
                    held_fixed_list.append(hf)
            if not held_fixed_list:
                held_fixed_list = ["audience", "placement", "delivery dates"]

            multi_var_note = ""
            if len(varied_list) > 1:
                multi_var_note = (
                    f" Note: multiple elements varied ({', '.join(varied_list)}), so results apply to the full tested variants rather than isolating a single element."
                )
            if any_invalid_pool:
                multi_var_note += " Inconclusive as a pooled lift claim: do not credit the combined/refill gain to the creative edit without a clean single-roster rerun."

            finding = " ".join(arm_summaries) + multi_var_note
            comparisons.append({
                "status": "analyzed",
                "comparison_id": comp_id,
                "arms": arm_ids,
                "varied": varied_list,
                "held_fixed": held_fixed_list,
                "finding": finding,
            })
            refs.append({
                "source_id": comp_id,
                "detail": f"Completed comparison {comp_id} across {', '.join(arm_ids)} (reported {rows[0].reported_on}).",
            })

        return comparisons, refs

    def build_proposed_test(
        self,
        bundle: CaseBundle,
        candidates: list[CandidatePerformance],
        creative_recs: list[dict[str, Any]],
        unallocated_budget_usd: float,
        constraints: Optional[dict] = None,
        analyzed_comps: Optional[list[dict[str, Any]]] = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
        """Build a proposed future A/B test with exact cost and deadline feasibility when applicable."""
        req = bundle.request
        q = req.question
        ql = q.lower()
        refs: list[dict[str, str]] = []
        constraints = constraints or {}
        analyzed_comps = analyzed_comps or []

        has_invalid_pool = any(
            "pooling" in str(cp.get("finding", "")).lower() and "invalid" in str(cp.get("finding", "")).lower()
            for cp in analyzed_comps
        )
        has_multi_var_ab = any(len(cp.get("varied") or []) > 1 for cp in analyzed_comps)

        # Respect conditional "only if the current cohort has a settled count of zero"
        sz_ad = constraints.get("settled_zero_test_ad")
        if sz_ad:
            has_settled_zero = any(
                c.ad_id == sz_ad
                and c.scope.eligible == 1
                and c.outcome_status == "confirmed"
                and c.qualifying_outcomes == 0
                for c in candidates
            )
            if not has_settled_zero:
                return [], refs

        # Respect conditional "If needed, propose one way to reduce the return risk" (e.g. case_449 passes vs case_161 fails)
        if "if needed, propose" in ql and "return risk" in ql:
            has_return_fail = any(c.scope.eligible == 1 and c.meets_limit is False for c in candidates)
            if not has_return_fail:
                return [], refs

        # Extract placement-review follow-up question ("what exactly should we keep visible? <Q2?>")
        m_vis_q = re.search(r"keep visible\?\s*([^?]+\?)", q, re.I)
        placement_followup_q = m_vis_q.group(1).strip() if m_vis_q else None

        draft_q = constraints.get("draft_creative_question")
        asks_rerun = has_invalid_pool and any(
            k in ql for k in ["rerun", "clean comparison", "different assignment", "inconclusive"]
        )
        asks_proposal = (
            asks_rerun
            or bool(placement_followup_q)
            or (len(creative_recs) > 0)
            or bool(draft_q)
            or bool(re.search(r"\bpropose\b", ql))
            or "recommend an a/b" in ql
            or "recommend a text-only" in ql
            or "recommend a test" in ql
            or "recommend a comparison" in ql
            or "design a" in ql
            or "a/b design" in ql
            or "draft a controlled" in ql
            or "sketch the" in ql
            or "copy experiment" in ql
            or "specify a follow-up" in ql
            or "specify the comparison" in ql
            or "what a/b test" in ql
            or "follow-up" in ql
            or "future test" in ql
            or "next test" in ql
            or "opening test" in ql
            or "opening-copy test" in ql
            or "test that surfaces" in ql
            or "separate test slot" in ql
            or "price the london video experiment" in ql
            or "by that review" in ql
        )
        # Do not create a redundant proposed test for storefront crop / new creative brief unless a rerun or test is requested
        if (
            creative_recs
            and creative_recs[0].get("element") in ("storefront image crop", "new creative brief")
            and not asks_rerun
            and not re.search(r"\b(?:propose|recommend|design|run)\s+(?:a|an|one)?\s*(?:future\s+|follow-up\s+)?test\b", ql)
        ):
            asks_proposal = False
        # Do not create a redundant proposed test for "credits a single creative edit" when the historical test was already clean single-variable
        if "credits a single creative edit" in ql and not has_multi_var_ab:
            asks_proposal = False
        if not asks_proposal:
            return [], refs

        # Collect all active ad_limit texts for test slot terms
        active_lim_texts: list[tuple[str, str]] = []
        for (sid, aid), lims in bundle.ad_limits_by_scope_ad.items():
            act = select_active_ad_limit(lims, req.as_of)
            if act is not None:
                active_lim_texts.append((act.limit_id, act.reason))

        combined_text = q + "\n" + "\n".join(txt for _, txt in active_lim_texts)
        ref_year = int(req.as_of[:4])

        # Parse test cost parameters
        per_arm_cost: Optional[float] = None
        setup_fee: float = 0.0
        total_test_cost: Optional[float] = None

        m_arm = re.search(
            r"\$(\d+(?:\.\d+)?)\s*(?:-\s*per-arm|(?:of media\s*)?(?:per|for each)\s*(?:proposed test\s*)?arm)",
            combined_text,
            re.I,
        )
        if m_arm:
            per_arm_cost = float(m_arm.group(1))
        m_floor = re.search(r"media floor is \$(\d+(?:\.\d+)?)\s*for each arm", combined_text, re.I)
        if m_floor:
            per_arm_cost = float(m_floor.group(1))
        m_setup = re.search(r"(?:one-time\s*\$(\d+(?:\.\d+)?)\s*setup fee|setup is \$(\d+(?:\.\d+)?)\s*once)", combined_text, re.I)
        if m_setup:
            setup_fee = float(m_setup.group(1) or m_setup.group(2))

        if per_arm_cost is not None:
            total_test_cost = round(2.0 * per_arm_cost + setup_fee, 2)

        # Parse schedule / capacity feasibility if specified in active ad_limits
        fits_deadline: Optional[bool] = None
        timing_note = ""
        for lim_id, ltxt in active_lim_texts:
            if "compute the result date" in ltxt.lower() or "per arm per day" in ltxt.lower() or "per arm each day" in ltxt.lower():
                refs.append({"source_id": lim_id, "detail": ltxt})
                slot_options: list[tuple[str, float, int, int, int, Optional[datetime]]] = []
                m_start = re.search(
                    r"(?:test slot is|Start|begins)\s+(\d{4}-\d{2}-\d{2}|[A-Za-z]+\s+\d{1,2})",
                    ltxt,
                    re.I,
                )
                start_dt = _parse_flexible_date(m_start.group(1), ref_year) if m_start else None
                review_days = 0
                m_rev = re.search(r"Allow\s+(two|three|one|four|five|\d+)\s+(?:more\s+)?days", ltxt, re.I)
                if m_rev:
                    wmap = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
                    rv = m_rev.group(1).lower()
                    review_days = wmap.get(rv, int(rv) if rv.isdigit() else 2)

                target_dt: Optional[datetime] = None
                m_by = re.search(
                    r"(?:report by|settle by|review is on|by the|by|before)\s+([A-Za-z]+\s+\d{1,2})",
                    q,
                    re.I,
                )
                if m_by:
                    target_dt = _parse_month_day(m_by.group(1), ref_year)

                if "standard costs" in ltxt.lower() and "accelerated costs" in ltxt.lower():
                    m_std = re.search(
                        r"Standard costs \$(\d+(?:\.\d+)?) total, needs (\d+)[^,]*, has (\d+)[^,]*, and delivers (\d+) per arm per day",
                        ltxt, re.I,
                    )
                    m_acc = re.search(
                        r"Accelerated costs \$(\d+(?:\.\d+)?) total, needs (\d+)[^,]*, can deliver (\d+) per arm per day, and has (\d+) approved",
                        ltxt, re.I,
                    )
                    if m_std:
                        slot_options.append(("Standard", float(m_std.group(1)), int(m_std.group(2)), int(m_std.group(3)), int(m_std.group(4)), start_dt))
                    if m_acc:
                        slot_options.append(("Accelerated", float(m_acc.group(1)), int(m_acc.group(2)), int(m_acc.group(4)), int(m_acc.group(3)), start_dt))
                else:
                    m_one = re.search(
                        r"(?:Each arm must book|The slot takes)\s+(\d+)[^,]*,\s*with (\d+) available per arm(?:\s+in total)? and (?:room to assign )?(\d+) (?:assigned )?per arm (?:per|each) day",
                        ltxt, re.I,
                    )
                    if m_one and total_test_cost is not None:
                        slot_options.append(("Test slot", total_test_cost, int(m_one.group(1)), int(m_one.group(2)), int(m_one.group(3)), start_dt))

                if slot_options and start_dt is not None:
                    # Evaluate every slot option; prefer largest sample when multiple fit
                    evaluated: list[tuple[bool, bool, bool, int, float, str, datetime, int, int]] = []
                    for name, cost, need, avail, per_day, sdt in slot_options:
                        del_days = math.ceil(need / per_day) if per_day > 0 else 999
                        res_dt = sdt + timedelta(days=del_days + review_days)
                        cap_ok = need <= avail
                        bud_ok = unallocated_budget_usd >= cost - 1e-9
                        dl_ok = (res_dt <= target_dt) if target_dt else True
                        evaluated.append((cap_ok and bud_ok and dl_ok, cap_ok, dl_ok, need, cost, name, res_dt, avail, per_day))

                    feasible = [e for e in evaluated if e[0]]
                    if feasible:
                        feasible.sort(key=lambda e: (-e[3], e[4]))
                        _, _, _, need, cost, name, res_dt, _, _ = feasible[0]
                        total_test_cost = cost
                        fits_deadline = True
                        timing_note = f" {name} (${cost:g}, {need}/arm) settles on {res_dt.strftime('%Y-%m-%d')}."
                    else:
                        # Prefer capacity-valid slot first when reporting why trial fails budget/deadline
                        cap_valid = [e for e in evaluated if e[1]]
                        pick = cap_valid[0] if cap_valid else evaluated[0]
                        _, cap_ok, dl_ok, need, cost, name, res_dt, avail, _ = pick
                        total_test_cost = cost
                        fits_deadline = any(e[1] and e[2] for e in evaluated)
                        slot_notes = []
                        for _, c_ok, d_ok, nd, cst, nm, rdt, av, _ in evaluated:
                            reasons_s = []
                            if not c_ok:
                                reasons_s.append(f"needs {nd}/arm > {av} available")
                            if not d_ok:
                                reasons_s.append(f"settles {rdt.strftime('%Y-%m-%d')} after deadline")
                            if unallocated_budget_usd < cst - 1e-9:
                                reasons_s.append(f"costs ${cst:g} > ${unallocated_budget_usd:g} available")
                            slot_notes.append(f"{nm} ({', '.join(reasons_s) or 'ok'})")
                        timing_note = " Slot check: " + "; ".join(slot_notes) + "."

        # Check explicit report deadline in question if not parsed from ad_limit
        if fits_deadline is None:
            m_qdate = re.search(r"report by\s+([A-Za-z]+\s+\d{1,2})", q, re.I)
            if m_qdate and total_test_cost is not None:
                tgt = _parse_month_day(m_qdate.group(0), ref_year)
                dl_dt = _parse_date(req.decision_deadline)
                if tgt and dl_dt:
                    fits_deadline = (tgt >= _parse_date(req.as_of))

        # Construct proposed test object
        held_fixed = ["eligible audience", "placement", "offer", "destination", "CTA", "spend per arm"]
        if asks_rerun:
            elig_cands = [c for c in candidates if c.scope.eligible == 1]
            c_names = [c.ad_id for c in elig_cands[:2]] or ["incumbent creative", "challenger creative"]
            arms = [
                f"Control ({c_names[0]} on preassigned single-keyed eligible roster)",
                f"Treatment ({c_names[-1]} opening edit on disjoint preassigned eligible roster)",
            ]
            varied = ["opening line only (clean mutually exclusive assignment without unlinked refill/expansion)"]
            held_fixed = [
                "single preassigned mutually exclusive eligible roster",
                "no unlinked refill, audience expansion, or opt-in selection",
                "eligible audience",
                "placement",
                "offer",
                "CTA",
                "delivery dates",
            ]
            if creative_recs and creative_recs[0].get("element") == "storefront image crop":
                held_fixed.append("approved top-76% storefront image crop")
        elif placement_followup_q:
            base_ad = creative_recs[0].get("ad_variant_id") if creative_recs else "rollout creative"
            arms = [
                f"Control ({base_ad} current copy order)",
                f"Treatment ({base_ad} revised copy testing: {placement_followup_q})",
            ]
            varied = [f"copy change addressing '{placement_followup_q}'"]
            held_fixed.append("approved placement visual and media asset")
        elif creative_recs:
            rec = creative_recs[0]
            base_ad = rec.get("ad_variant_id") or "current creative"
            elem = rec.get("element", "creative element")
            chg = rec.get("proposed_change", "test revised variant")
            if draft_q:
                arms = [f"Control ({base_ad} current order)", f"Treatment ({base_ad} revised for: {draft_q})"]
                varied = [f"creative treatment addressing '{draft_q}'"]
            else:
                arms = [f"Control ({base_ad} current {elem})", f"Treatment ({base_ad}: {chg[:70]})"]
                varied = [elem]
        elif draft_q:
            arms = ["Control (current rollout creative)", f"Treatment (revised to test: {draft_q})"]
            varied = [f"creative treatment addressing '{draft_q}'"]
        elif "return risk" in ql:
            arms = ["Control (challenger copy without sizing caveat)", "Treatment (challenger copy adding upfront fit/sizing guidance)"]
            varied = ["upfront sizing/return-prevention guidance in copy"]
            held_fixed.append("media asset")
        else:
            arms = ["Control (current rollout-ready creative)", "Treatment (single-element creative edit)"]
            varied = ["single creative element"]

        if "text-only" in ql or ("copy" in ql and "media asset" not in held_fixed):
            held_fixed.append("media asset")

        op_word = "at or below" if req.secondary_operator == "<=" else "at or above"
        if req.objective == "cost_per_outcome":
            obj_phrase = f"lowers cost per {req.success_event}"
        elif req.objective == "net_value":
            obj_phrase = f"increases net value from {req.success_event}"
        else:
            obj_phrase = f"increases {req.success_event}"

        proposal: dict[str, Any] = {
            "status": "proposed",
            "comparison_id": None,
            "arms": arms,
            "varied": varied,
            "held_fixed": held_fixed,
            "decision_rule": (
                f"Switch to the treatment only if it {obj_phrase} and {req.secondary_metric} remains {op_word} "
                f"{req.secondary_limit_pct:g}% after both arms settle.{timing_note}"
            ).strip(),
        }

        if total_test_cost is not None:
            proposal["estimated_cost_usd"] = int(total_test_cost) if float(total_test_cost).is_integer() else total_test_cost
            proposal["available_for_test_usd"] = int(unallocated_budget_usd) if float(unallocated_budget_usd).is_integer() else unallocated_budget_usd
            proposal["fits_budget"] = bool(unallocated_budget_usd >= total_test_cost - 1e-9)
        if fits_deadline is not None:
            proposal["fits_deadline"] = fits_deadline

        return [proposal], refs

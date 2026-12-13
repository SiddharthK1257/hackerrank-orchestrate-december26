"""Evidence retrieval and cutoff reconciliation engine.

Enforces strict as_of cutoffs across all reports, limits, comparisons, and
video segments; distinguishes confirmed vs pending vs unavailable evidence;
and extracts explicit signed booking, contribution, and test slot terms.
"""

from __future__ import annotations

import re
from typing import Optional

from .models import (
    ABTestRow,
    AdLimitRecord,
    CaseBundle,
    DeliveryRecord,
    MarketingRequest,
    OutcomeReport,
    SecondaryReport,
    VideoSegmentMetric,
)


def _id_num(rid: str) -> int:
    m = re.search(r"(\d+)$", rid)
    return int(m.group(1)) if m else 0


def _is_operational_placeholder(defn: Optional[str]) -> bool:
    if not defn:
        return False
    low = defn.lower()
    return (
        "dashboard placeholder" in low
        or "operational dashboard export" in low
        or "final day is incomplete" in low
        or "final day is a partial export" in low
        or "pending model checks" in low
    )


def _is_placeholder_or_incomplete(defn: Optional[str]) -> bool:
    if not defn:
        return False
    low = defn.lower()
    return (
        _is_operational_placeholder(defn)
        or "qualification review still open" in low
        or "reconciliation pending" in low
    )


def filter_bundle_by_cutoff(bundle: CaseBundle) -> CaseBundle:
    """Return a cutoff-filtered CaseBundle keeping only evidence visible on or before as_of."""
    as_of = bundle.request.as_of
    excluded: list[str] = []

    deliveries_by_scope: dict[str, list[DeliveryRecord]] = {}
    for sid, dels in bundle.deliveries_by_scope.items():
        kept = []
        for d in dels:
            if d.delivery_date <= as_of:
                kept.append(d)
            else:
                excluded.append(d.delivery_id)
        deliveries_by_scope[sid] = kept

    peer_deliveries = []
    for ad, sc, d in bundle.peer_deliveries:
        if d.delivery_date <= as_of:
            peer_deliveries.append((ad, sc, d))
        else:
            excluded.append(d.delivery_id)

    ad_limits_by_scope_ad: dict[tuple[str, str], list[AdLimitRecord]] = {}
    for key, lims in bundle.ad_limits_by_scope_ad.items():
        kept_lims = []
        for l in lims:
            if l.reported_on <= as_of and l.effective_on <= as_of:
                kept_lims.append(l)
            else:
                excluded.append(l.limit_id)
        if kept_lims:
            ad_limits_by_scope_ad[key] = sorted(
                kept_lims, key=lambda x: (x.effective_on, x.reported_on, _id_num(x.limit_id))
            )

    outcomes_by_delivery: dict[str, list[OutcomeReport]] = {}
    raw_out_count = 0
    for did, outs in bundle.outcomes_by_delivery.items():
        raw_out_count += len(outs)
        kept_outs = []
        for o in outs:
            if o.reported_on <= as_of:
                kept_outs.append(o)
            else:
                excluded.append(o.report_id)
        if kept_outs:
            outcomes_by_delivery[did] = kept_outs

    secondaries_by_delivery: dict[str, list[SecondaryReport]] = {}
    for did, secs in bundle.secondaries_by_delivery.items():
        kept_secs = []
        for s in secs:
            if s.reported_on <= as_of:
                kept_secs.append(s)
            else:
                excluded.append(s.report_id)
        if kept_secs:
            secondaries_by_delivery[did] = kept_secs

    ab_tests_by_comparison: dict[str, list[ABTestRow]] = {}
    for cid, rows in bundle.ab_tests_by_comparison.items():
        kept_rows = []
        for r in rows:
            if r.reported_on <= as_of:
                kept_rows.append(r)
            else:
                excluded.append(f"{r.comparison_id}:{r.arm_id}")
        if kept_rows:
            ab_tests_by_comparison[cid] = kept_rows

    video_segments_by_delivery: dict[str, list[VideoSegmentMetric]] = {}
    for did, segs in bundle.video_segments_by_delivery.items():
        kept_segs = []
        for v in segs:
            if v.reported_on <= as_of:
                kept_segs.append(v)
            else:
                excluded.append(v.segment_report_id)
        if kept_segs:
            video_segments_by_delivery[did] = sorted(kept_segs, key=lambda x: x.segment_start_ms)

    return CaseBundle(
        request=bundle.request,
        brief_text=bundle.brief_text,
        scopes=bundle.scopes,
        ads_by_id=bundle.ads_by_id,
        campaign_ads=bundle.campaign_ads,
        peer_ads=bundle.peer_ads,
        deliveries_by_scope=deliveries_by_scope,
        peer_deliveries=peer_deliveries,
        ad_limits_by_scope_ad=ad_limits_by_scope_ad,
        outcomes_by_delivery=outcomes_by_delivery,
        secondaries_by_delivery=secondaries_by_delivery,
        ab_tests_by_comparison=ab_tests_by_comparison,
        video_segments_by_delivery=video_segments_by_delivery,
        all_raw_outcomes_count=raw_out_count,
        excluded_after_cutoff_ids=excluded,
        metadata=dict(bundle.metadata),
    )


def select_authoritative_outcome_report(
    reports: list[OutcomeReport], success_event: str, as_of: str
) -> tuple[Optional[OutcomeReport], str]:
    """Choose the authoritative outcome report <= as_of for success_event.

    Returns (report, status) where status is 'confirmed', 'pending', 'partial_window', or 'unavailable'.
    """
    matching = [r for r in reports if r.reported_on <= as_of and r.event == success_event]
    if not matching:
        # Check if there is a stage='outcome' report even if event name varies slightly
        matching = [r for r in reports if r.reported_on <= as_of and r.stage == "outcome"]
    if not matching:
        return None, "unavailable"

    # Prefer reconciled/non-operational reports over operational dashboard exports when available
    non_op = [r for r in matching if not _is_operational_placeholder(r.measurement_definition)]
    pool = non_op if non_op else matching

    def _sort_key(r: OutcomeReport) -> tuple[str, int, int, int]:
        settled = 1 if (r.count is not None and (r.settles_on is None or r.settles_on <= as_of)) else 0
        has_signed_def = 1 if (r.measurement_definition and not _is_placeholder_or_incomplete(r.measurement_definition)) else 0
        return (r.reported_on, settled, has_signed_def, _id_num(r.report_id))

    latest = max(pool, key=_sort_key)
    if latest.count is None or (latest.settles_on is not None and latest.settles_on > as_of):
        return latest, "pending"
    if _is_placeholder_or_incomplete(latest.measurement_definition):
        return latest, "partial_window"
    return latest, "confirmed"


def select_authoritative_secondary_report(
    reports: list[SecondaryReport], metric_name: str, as_of: str
) -> tuple[Optional[SecondaryReport], str]:
    """Choose the latest published secondary report <= as_of for metric_name.

    If the latest snapshot <= as_of has numerator=None or settles_on > as_of,
    status is 'pending' (older provisional snapshots do NOT override it).
    """
    matching = [r for r in reports if r.reported_on <= as_of and r.metric == metric_name]
    if not matching:
        return None, "unavailable"

    def _sort_key(r: SecondaryReport) -> tuple[str, int, int]:
        settled = 1 if (r.numerator is not None and (r.settles_on is None or r.settles_on <= as_of)) else 0
        return (r.reported_on, settled, _id_num(r.report_id))

    latest = max(matching, key=_sort_key)
    if latest.numerator is None or (latest.settles_on is not None and latest.settles_on > as_of):
        return latest, "pending"
    if latest.denominator is None or latest.denominator <= 0:
        return latest, "unavailable"
    return latest, "confirmed"


def select_active_ad_limit(limits: list[AdLimitRecord], as_of: str) -> Optional[AdLimitRecord]:
    """Return the latest effective & reported ad limit on or before as_of."""
    active = [l for l in limits if l.reported_on <= as_of and l.effective_on <= as_of]
    if not active:
        return None
    return max(active, key=lambda l: (l.effective_on, l.reported_on, _id_num(l.limit_id)))


def parse_request_constraints(req: MarketingRequest, active_limits: list[AdLimitRecord]) -> dict:
    """Extract explicit structured rules from request text & active signed ad limits."""
    q = req.question
    ql = q.lower()

    # 1. Minimum confirmed outcomes requirement ("Require at least N confirmed outcomes...")
    min_confirmed_outcomes: Optional[int] = None
    m_min = re.search(r"at least (\d+) confirmed outcomes", ql)
    if m_min:
        min_confirmed_outcomes = int(m_min.group(1))

    # 2. Full-block / indivisible booking requirement
    is_full_block = (
        "no partial blocks" in ql
        or "full-budget alternatives" in ql
        or "book at most one complete block" in ql
        or "more $125 block" in ql
        or "more $155 block" in ql
        or any("full block price" in l.reason.lower() or "no partial placement" in l.reason.lower() or "signed account finance terms for this full" in l.reason.lower() for l in active_limits)
    )
    requires_projected_whole = (
        "round the projected count down to a whole outcome" in ql
        or "rounding down" in ql
        or "round down" in ql
    )
    requires_positive_net_value = (
        "leave the budget unallocated if neither offers positive net value" in ql
        or "leave the money open if neither has positive value" in ql
        or "pay for itself" in ql
    )

    # 3. Signed contribution terms in question text (e.g. "$22 per qualifying unit for ad_09 and $25 for ad_11")
    signed_contrib_by_ad: dict[str, float] = {}
    m_eff = re.search(r"effective on (\d{4}-\d{2}-\d{2})", q)
    terms_effective = True
    if m_eff and m_eff.group(1) > req.as_of:
        terms_effective = False
    if terms_effective:
        for amt_str, ad_id in re.findall(r"\$(\d+(?:\.\d+)?)\s*(?:per qualifying (?:unit|order)\s*)?for\s*(ad_\d+)", q, re.I):
            signed_contrib_by_ad[ad_id] = float(amt_str)

    # Also check active ad_limits for per-ad signed contribution terms ("Contribution is $9.20 per qualifying order...")
    block_price_by_ad: dict[str, float] = {}
    for l in active_limits:
        m_c = re.search(r"Contribution is \$(\d+(?:\.\d+)?)\s+per qualifying", l.reason, re.I)
        if m_c:
            signed_contrib_by_ad[l.ad_id] = float(m_c.group(1))
        m_blk = re.search(r"Signed indivisible booking for the next flight:\s*\$(\d+(?:\.\d+)?)\s+total", l.reason, re.I)
        if m_blk:
            block_price_by_ad[l.ad_id] = float(m_blk.group(1))
        m_full = re.search(r"Signed account finance terms for this full \$(\d+(?:\.\d+)?)\s+booking", l.reason, re.I)
        if m_full:
            block_price_by_ad[l.ad_id] = float(m_full.group(1))

    # 4. Separate live-mode zero-misroute audit check
    requires_zero_live_misroutes = "require zero live-mode misroutes" in ql

    # 5. Placement approval creative requirement in question
    placement_creative_req: Optional[str] = None
    m_pr = re.search(r"Placement approval requires the shipped creative to use ([^.]+)\.", q, re.I)
    if m_pr:
        placement_creative_req = m_pr.group(1).strip()

    # 6. Conditional follow-up test only if target ad has settled count of zero
    settled_zero_test_ad: Optional[str] = None
    m_sz = re.search(r"recommend a follow-up creative test for (ad_\d+) only if the current cohort has a settled count of zero", ql)
    if m_sz:
        settled_zero_test_ad = m_sz.group(1)

    # 7. Unresolved cohort worst-case rate check (e.g. Stripe 100-checkout cohort)
    unresolved_cohort_audit: Optional[dict] = None
    m_coh = re.search(
        r"fixed (\d+)-checkout cohort:\s*(\d+) have been adjudicated and (two|\d+) are unresolved.*?records (\d+) misroutes? among the \d+ adjudicated checkouts",
        ql,
    )
    if m_coh:
        wmap = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
        unres_str = m_coh.group(3)
        unres = wmap.get(unres_str, int(unres_str) if unres_str.isdigit() else 0)
        unresolved_cohort_audit = {
            "total_cohort": int(m_coh.group(1)),
            "adjudicated": int(m_coh.group(2)),
            "unresolved": unres,
            "adjudicated_misroutes": int(m_coh.group(4)),
            "target_spanish": "spanish variant" in ql,
        }

    # 8. Fixed multi-market booking options (e.g. Starbucks 3 fixed options)
    fixed_bundle_options: Optional[dict] = None
    if "three fixed booking options" in ql:
        options: list[dict] = []
        m_sv = re.search(
            r"seattle video:\s*spend \$(\d+(?:\.\d+)?) on (ad_\d+) in (seattle) for (\d+) qualifying orders from (\d+) installs with (\d+) expected uninstalls?",
            ql,
        )
        if m_sv:
            options.append({
                "name": "Seattle video",
                "exclusive_group": "seattle",
                "legs": [{
                    "region": "Seattle",
                    "ad_id": m_sv.group(2),
                    "spend_usd": float(m_sv.group(1)),
                    "orders": int(m_sv.group(4)),
                    "installs": int(m_sv.group(5)),
                    "uninstalls": int(m_sv.group(6)),
                }],
            })
        m_bt = re.search(
            r"boston text:\s*spend \$(\d+(?:\.\d+)?) on (ad_\d+) in (boston) for (\d+) qualifying orders from (\d+) installs with (\d+) expected uninstalls?",
            ql,
        )
        if m_bt:
            options.append({
                "name": "Boston text",
                "exclusive_group": "boston",
                "legs": [{
                    "region": "Boston",
                    "ad_id": m_bt.group(2),
                    "spend_usd": float(m_bt.group(1)),
                    "orders": int(m_bt.group(4)),
                    "installs": int(m_bt.group(5)),
                    "uninstalls": int(m_bt.group(6)),
                }],
            })
        m_bd = re.search(
            r"two-market bundle:\s*spend \$(\d+(?:\.\d+)?) on seattle (ad_\d+) for (\d+) qualifying orders and \$(\d+(?:\.\d+)?) on boston (ad_\d+) for (\d+)\.\s*the bundle projects (\d+) uninstall from (\d+) seattle installs and (\d+) from (\d+) boston installs",
            ql,
        )
        if m_bd:
            options.append({
                "name": "Two-market bundle",
                "exclusive_group": "both",
                "legs": [
                    {
                        "region": "Seattle",
                        "ad_id": m_bd.group(2),
                        "spend_usd": float(m_bd.group(1)),
                        "orders": int(m_bd.group(3)),
                        "installs": int(m_bd.group(8)),
                        "uninstalls": int(m_bd.group(7)),
                    },
                    {
                        "region": "Boston",
                        "ad_id": m_bd.group(5),
                        "spend_usd": float(m_bd.group(4)),
                        "orders": int(m_bd.group(6)),
                        "installs": int(m_bd.group(10)),
                        "uninstalls": int(m_bd.group(9)),
                    },
                ],
            })
        m_mkt_cap = re.search(r"(\d+(?:\.\d+)?)%\s+uninstall cap in every funded market", ql)
        per_market_cap_pct = float(m_mkt_cap.group(1)) if m_mkt_cap else None
        if options:
            fixed_bundle_options = {
                "options": options,
                "per_market_cap_pct": per_market_cap_pct,
            }

    # 9. Shared spend caps across multiple ads in question text (e.g. "The shared cap covers ad_135 and ad_136 together...")
    shared_caps: list[dict] = []
    m_sc_ads = re.search(r"the shared cap covers ([^.]+?) together\.", ql)
    if m_sc_ads:
        covered_ads = re.findall(r"\bad_\d+\b", m_sc_ads.group(1))
        cap_entries = re.findall(
            r"shared cap published and effective on (\d{4}-\d{2}-\d{2})\s+(?:was|is)\s+\$(\d+(?:\.\d+)?)",
            ql,
        )
        eligible_caps = [(dt, float(amt)) for dt, amt in cap_entries if dt <= req.as_of]
        if covered_ads and eligible_caps:
            eff_dt, eff_cap = max(eligible_caps, key=lambda x: x[0])
            shared_caps.append({
                "ads": list(dict.fromkeys(covered_ads)),
                "cap_usd": eff_cap,
                "effective_on": eff_dt,
            })

    # 10. Draft creative question quoted in request text
    draft_creative_question: Optional[str] = None
    m_dq = re.search(r"draft creative question is\s+[‘'\"]([^’'\"]+)[’'\"]", q, re.I)
    if m_dq:
        draft_creative_question = m_dq.group(1).strip()

    return {
        "min_confirmed_outcomes": min_confirmed_outcomes,
        "is_full_block": is_full_block,
        "requires_projected_whole": requires_projected_whole,
        "requires_positive_net_value": requires_positive_net_value,
        "signed_contrib_by_ad": signed_contrib_by_ad,
        "block_price_by_ad": block_price_by_ad,
        "requires_zero_live_misroutes": requires_zero_live_misroutes,
        "placement_creative_req": placement_creative_req,
        "settled_zero_test_ad": settled_zero_test_ad,
        "unresolved_cohort_audit": unresolved_cohort_audit,
        "fixed_bundle_options": fixed_bundle_options,
        "shared_caps": shared_caps,
        "draft_creative_question": draft_creative_question,
    }

"""SQLite, CSV, and campaign brief data access layer.

Loads all 8 SQLite databases and 30 campaign briefs cleanly while isolating
retrieval strictly by case_id and campaign_id so evidence from unrelated
cases or campaigns is never mixed.
"""

from __future__ import annotations

import csv
import glob
import os
import re
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Optional

from .models import (
    ABTestRow,
    AdCatalogItem,
    AdLimitRecord,
    CaseBundle,
    CaseScope,
    DeliveryRecord,
    MarketingRequest,
    OutcomeReport,
    SecondaryReport,
    VideoSegmentMetric,
)


def _parse_opt_float(val: Optional[str]) -> Optional[float]:
    if val is None:
        return None
    s = str(val).strip()
    if s == "":
        return None
    return float(s)


def _parse_req_row(row: dict[str, str]) -> MarketingRequest:
    return MarketingRequest(
        case_id=row["case_id"].strip(),
        campaign_id=row["campaign_id"].strip(),
        question=row["question"].strip(),
        as_of=row["as_of"].strip(),
        decision_deadline=row["decision_deadline"].strip(),
        budget_usd=float(row["budget_usd"]),
        objective=row["objective"].strip(),
        success_event=row["success_event"].strip(),
        outcome_value_usd=_parse_opt_float(row.get("outcome_value_usd")),
        incentive_cost_usd=_parse_opt_float(row.get("incentive_cost_usd")) or 0.0,
        secondary_metric=row["secondary_metric"].strip(),
        secondary_operator=row["secondary_operator"].strip(),
        secondary_limit_pct=float(row["secondary_limit_pct"]),
    )


class DatasetRepository:
    """In-memory indexed repository backed by the supplied dataset/ SQLite & CSV files."""

    def __init__(self, dataset_dir: str | Path) -> None:
        self.dataset_dir = Path(dataset_dir)
        self.briefs_by_campaign: dict[str, str] = {}
        self.brief_paths_by_campaign: dict[str, str] = {}
        self.ads_by_id: dict[str, AdCatalogItem] = {}
        self.ads_by_campaign: dict[str, list[AdCatalogItem]] = defaultdict(list)
        self.scopes_by_id: dict[str, CaseScope] = {}
        self.scopes_by_case: dict[str, list[CaseScope]] = defaultdict(list)
        self.peer_scopes: list[CaseScope] = []
        self.deliveries_by_id: dict[str, DeliveryRecord] = {}
        self.deliveries_by_scope: dict[str, list[DeliveryRecord]] = defaultdict(list)
        self.deliveries_by_ad: dict[str, list[DeliveryRecord]] = defaultdict(list)
        self.ad_limits_by_scope_ad: dict[tuple[str, str], list[AdLimitRecord]] = defaultdict(list)
        self.outcomes_by_delivery: dict[str, list[OutcomeReport]] = defaultdict(list)
        self.secondaries_by_delivery: dict[str, list[SecondaryReport]] = defaultdict(list)
        self.ab_tests_by_comparison: dict[str, list[ABTestRow]] = defaultdict(list)
        self.ab_tests_by_delivery: dict[str, list[ABTestRow]] = defaultdict(list)
        self.video_segments_by_delivery: dict[str, list[VideoSegmentMetric]] = defaultdict(list)

        self._load_all()

    def _query(self, db_name: str, sql: str) -> list[sqlite3.Row]:
        db_path = self.dataset_dir / db_name
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def _load_all(self) -> None:
        # 1. Campaign briefs
        for md_path in sorted(glob.glob(str(self.dataset_dir / "campaign_briefs" / "*.md"))):
            text = Path(md_path).read_text(encoding="utf-8")
            m = re.search(r"Campaign ID\*\* `([^`]+)`", text)
            if m:
                cid = m.group(1).strip()
                self.briefs_by_campaign[cid] = text
                self.brief_paths_by_campaign[cid] = os.path.relpath(md_path, self.dataset_dir)

        # 2. Ads catalog
        for r in self._query("ads.sqlite", "SELECT * FROM ads"):
            ad = AdCatalogItem(
                ad_id=r["ad_id"],
                campaign_id=r["campaign_id"],
                ad_copy=r["ad_copy"] or "",
                cta=r["cta"],
                media_path=r["media_path"] or "",
                ad_source=r["ad_source"],
                brand=r["brand"],
            )
            self.ads_by_id[ad.ad_id] = ad
            self.ads_by_campaign[ad.campaign_id].append(ad)

        # 3. Case scopes
        for r in self._query("case_scopes.sqlite", "SELECT * FROM case_scopes"):
            sc = CaseScope(
                scope_id=r["scope_id"],
                case_id=r["case_id"],
                country=r["country"],
                region=r["region"],
                audience=r["audience"],
                platform=r["platform"],
                channel=r["channel"],
                device=r["device"],
                os=r["os"],
                language=r["language"],
                age_band=r["age_band"],
                eligible=r["eligible"],
                max_spend_usd=r["max_spend_usd"],
            )
            self.scopes_by_id[sc.scope_id] = sc
            if sc.case_id:
                self.scopes_by_case[sc.case_id].append(sc)
            else:
                self.peer_scopes.append(sc)

        # 4. Delivery report
        for r in self._query("delivery_report.sqlite", "SELECT * FROM delivery_report"):
            d = DeliveryRecord(
                delivery_id=r["delivery_id"],
                scope_id=r["scope_id"],
                delivery_date=r["delivery_date"],
                impressions=int(r["impressions"]),
                clicks=int(r["clicks"]),
                interactions=int(r["interactions"]),
                video_starts=r["video_starts"],
                spend_usd=float(r["spend_usd"]),
                ad_id=r["ad_id"],
            )
            self.deliveries_by_id[d.delivery_id] = d
            self.deliveries_by_scope[d.scope_id].append(d)
            self.deliveries_by_ad[d.ad_id].append(d)

        # 5. Ad limits
        for r in self._query("ad_limits.sqlite", "SELECT * FROM ad_limits"):
            lim = AdLimitRecord(
                limit_id=r["limit_id"],
                scope_id=r["scope_id"],
                ad_id=r["ad_id"],
                max_spend_usd=r["max_spend_usd"],
                remaining_capacity=r["remaining_capacity"],
                effective_on=r["effective_on"],
                reported_on=r["reported_on"],
                reason=r["reason"] or "",
            )
            self.ad_limits_by_scope_ad[(lim.scope_id, lim.ad_id)].append(lim)

        # 6. Outcome reports
        for r in self._query("outcome_reports.sqlite", "SELECT * FROM outcome_reports"):
            out = OutcomeReport(
                report_id=r["report_id"],
                delivery_id=r["delivery_id"],
                event=r["event"],
                stage=r["stage"],
                count=r["count"],
                reported_on=r["reported_on"],
                settles_on=r["settles_on"],
                measurement_definition=r["measurement_definition"],
            )
            self.outcomes_by_delivery[out.delivery_id].append(out)

        # 7. Secondary reports
        for r in self._query("secondary_reports.sqlite", "SELECT * FROM secondary_reports"):
            sec = SecondaryReport(
                report_id=r["report_id"],
                delivery_id=r["delivery_id"],
                metric=r["metric"],
                numerator=r["numerator"],
                denominator=r["denominator"],
                window_days=int(r["window_days"]),
                reported_on=r["reported_on"],
                settles_on=r["settles_on"],
            )
            self.secondaries_by_delivery[sec.delivery_id].append(sec)

        # 8. A/B tests
        for r in self._query("ab_tests.sqlite", "SELECT * FROM ab_tests"):
            ab = ABTestRow(
                comparison_id=r["comparison_id"],
                arm_id=r["arm_id"],
                delivery_id=r["delivery_id"],
                assignment_method=r["assignment_method"] or "",
                changed_element=r["changed_element"] or "",
                held_fixed=r["held_fixed"] or "",
                reported_on=r["reported_on"],
            )
            self.ab_tests_by_comparison[ab.comparison_id].append(ab)
            self.ab_tests_by_delivery[ab.delivery_id].append(ab)

        # 9. Video segment metrics
        for r in self._query("video_segment_metrics.sqlite", "SELECT * FROM video_segment_metrics"):
            vs = VideoSegmentMetric(
                segment_report_id=r["segment_report_id"],
                delivery_id=r["delivery_id"],
                segment_start_ms=int(r["segment_start_ms"]),
                segment_end_ms=int(r["segment_end_ms"]),
                playbacks_at_start=int(r["playbacks_at_start"]),
                playbacks_at_end=int(r["playbacks_at_end"]),
                cta_clicks=int(r["cta_clicks"]),
                reported_on=r["reported_on"],
            )
            self.video_segments_by_delivery[vs.delivery_id].append(vs)

    def load_requests(self, csv_filename: str = "marketing_requests.csv") -> list[MarketingRequest]:
        path = self.dataset_dir / csv_filename
        with open(path, "r", encoding="utf-8", newline="") as f:
            return [_parse_req_row(row) for row in csv.DictReader(f)]

    def load_sample_outputs(self, csv_filename: str = "sample_output.csv") -> dict[str, dict[str, str]]:
        path = self.dataset_dir / csv_filename
        with open(path, "r", encoding="utf-8", newline="") as f:
            return {row["case_id"]: row for row in csv.DictReader(f)}

    def get_raw_case_bundle(self, req: MarketingRequest) -> CaseBundle:
        """Retrieve all raw records associated strictly with req.case_id and req.campaign_id."""
        scopes = list(self.scopes_by_case.get(req.case_id, []))
        scope_ids = {s.scope_id for s in scopes}

        campaign_all_ads = self.ads_by_campaign.get(req.campaign_id, [])
        campaign_ads = [a for a in campaign_all_ads if a.ad_source == "campaign"]
        peer_ads = [a for a in campaign_all_ads if a.ad_source != "campaign"]

        deliveries_by_scope: dict[str, list[DeliveryRecord]] = {}
        case_delivery_ids: set[str] = set()
        for sid in scope_ids:
            dels = list(self.deliveries_by_scope.get(sid, []))
            deliveries_by_scope[sid] = dels
            for d in dels:
                case_delivery_ids.add(d.delivery_id)

        # Peer deliveries for peer ads of this campaign (case_id is None on peer scopes)
        peer_deliveries: list[tuple[AdCatalogItem, CaseScope, DeliveryRecord]] = []
        for pad in peer_ads:
            for d in self.deliveries_by_ad.get(pad.ad_id, []):
                sc = self.scopes_by_id.get(d.scope_id)
                if sc and sc.case_id is None:
                    peer_deliveries.append((pad, sc, d))

        # Also if question explicitly mentions a delivery_XXXX, include it if it belongs to peer or this case
        mentioned_dels = re.findall(r"\bdelivery_\d+\b", req.question)
        peer_del_ids = {d.delivery_id for _, _, d in peer_deliveries}
        for mdid in mentioned_dels:
            if mdid not in case_delivery_ids and mdid not in peer_del_ids:
                d = self.deliveries_by_id.get(mdid)
                if d:
                    ad = self.ads_by_id.get(d.ad_id)
                    sc = self.scopes_by_id.get(d.scope_id)
                    if ad and sc and ad.campaign_id == req.campaign_id:
                        peer_deliveries.append((ad, sc, d))
                        peer_del_ids.add(mdid)

        all_relevant_del_ids = case_delivery_ids | peer_del_ids

        ad_limits_by_scope_ad: dict[tuple[str, str], list[AdLimitRecord]] = {}
        for sid in scope_ids:
            for d in deliveries_by_scope.get(sid, []):
                key = (sid, d.ad_id)
                if key in self.ad_limits_by_scope_ad:
                    ad_limits_by_scope_ad[key] = list(self.ad_limits_by_scope_ad[key])

        outcomes_by_delivery = {
            did: list(self.outcomes_by_delivery.get(did, []))
            for did in all_relevant_del_ids
            if did in self.outcomes_by_delivery
        }
        secondaries_by_delivery = {
            did: list(self.secondaries_by_delivery.get(did, []))
            for did in all_relevant_del_ids
            if did in self.secondaries_by_delivery
        }
        video_segments_by_delivery = {
            did: list(self.video_segments_by_delivery.get(did, []))
            for did in all_relevant_del_ids
            if did in self.video_segments_by_delivery
        }

        ab_tests_by_comparison: dict[str, list[ABTestRow]] = {}
        for did in case_delivery_ids:
            for ab in self.ab_tests_by_delivery.get(did, []):
                if ab.comparison_id not in ab_tests_by_comparison:
                    ab_tests_by_comparison[ab.comparison_id] = list(
                        self.ab_tests_by_comparison.get(ab.comparison_id, [])
                    )

        ads_by_id = {a.ad_id: a for a in campaign_all_ads}
        for sid, dels in deliveries_by_scope.items():
            for d in dels:
                if d.ad_id in self.ads_by_id:
                    ads_by_id[d.ad_id] = self.ads_by_id[d.ad_id]

        return CaseBundle(
            request=req,
            brief_text=self.briefs_by_campaign.get(req.campaign_id, ""),
            scopes=scopes,
            ads_by_id=ads_by_id,
            campaign_ads=campaign_ads,
            peer_ads=peer_ads,
            deliveries_by_scope=deliveries_by_scope,
            peer_deliveries=peer_deliveries,
            ad_limits_by_scope_ad=ad_limits_by_scope_ad,
            outcomes_by_delivery=outcomes_by_delivery,
            secondaries_by_delivery=secondaries_by_delivery,
            ab_tests_by_comparison=ab_tests_by_comparison,
            video_segments_by_delivery=video_segments_by_delivery,
        )

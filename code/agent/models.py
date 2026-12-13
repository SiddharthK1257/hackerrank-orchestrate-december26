"""Typed domain models for the marketing campaign optimization agent."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class MarketingRequest:
    case_id: str
    campaign_id: str
    question: str
    as_of: str
    decision_deadline: str
    budget_usd: float
    objective: str
    success_event: str
    outcome_value_usd: Optional[float]
    incentive_cost_usd: float
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: float


@dataclass
class CaseScope:
    scope_id: str
    case_id: Optional[str]
    country: str
    region: str
    audience: str
    platform: str
    channel: str
    device: str
    os: str
    language: str
    age_band: str
    eligible: Optional[int]
    max_spend_usd: Optional[float]


@dataclass
class AdCatalogItem:
    ad_id: str
    campaign_id: str
    ad_copy: str
    cta: Optional[str]
    media_path: str
    ad_source: str
    brand: str


@dataclass
class AdLimitRecord:
    limit_id: str
    scope_id: str
    ad_id: str
    max_spend_usd: Optional[float]
    remaining_capacity: Optional[int]
    effective_on: str
    reported_on: str
    reason: str


@dataclass
class DeliveryRecord:
    delivery_id: str
    scope_id: str
    delivery_date: str
    impressions: int
    clicks: int
    interactions: int
    video_starts: Optional[int]
    spend_usd: float
    ad_id: str


@dataclass
class OutcomeReport:
    report_id: str
    delivery_id: str
    event: str
    stage: str
    count: Optional[int]
    reported_on: str
    settles_on: Optional[str]
    measurement_definition: Optional[str]


@dataclass
class SecondaryReport:
    report_id: str
    delivery_id: str
    metric: str
    numerator: Optional[int]
    denominator: Optional[int]
    window_days: int
    reported_on: str
    settles_on: Optional[str]


@dataclass
class ABTestRow:
    comparison_id: str
    arm_id: str
    delivery_id: str
    assignment_method: str
    changed_element: str
    held_fixed: str
    reported_on: str


@dataclass
class VideoSegmentMetric:
    segment_report_id: str
    delivery_id: str
    segment_start_ms: int
    segment_end_ms: int
    playbacks_at_start: int
    playbacks_at_end: int
    cta_clicks: int
    reported_on: str


@dataclass
class CreativeAssessment:
    ad_id: str
    scope_id: str
    compliant: bool
    reasons: list[str] = field(default_factory=list)
    visual_details: str = ""
    source_ids: list[str] = field(default_factory=list)


@dataclass
class CandidatePerformance:
    ad_id: str
    scope_id: str
    scope: CaseScope
    ad: AdCatalogItem
    deliveries: list[DeliveryRecord]
    spend_usd: float
    qualifying_outcomes: Optional[int]
    outcome_status: str  # confirmed | pending | unavailable | partial_window | projected
    outcome_report_ids: list[str]
    primary_name: str
    primary_value: Optional[float]
    primary_unit: str
    primary_status: str
    secondary_name: str
    secondary_value: Optional[float]
    secondary_numerator: Optional[int]
    secondary_denominator: Optional[int]
    secondary_status: str
    secondary_operator: str
    secondary_limit_pct: float
    meets_limit: Optional[bool]
    secondary_report_ids: list[str]
    secondary_expected_date: Optional[str] = None
    active_limits: list[AdLimitRecord] = field(default_factory=list)
    effective_ad_cap_usd: Optional[float] = None
    remaining_capacity: Optional[int] = None
    is_block_quote: bool = False
    block_price_usd: Optional[float] = None
    signed_contribution_usd: Optional[float] = None
    projected_whole_outcomes: Optional[int] = None
    projected_net_value_usd: Optional[float] = None
    audit_best_case_pct: Optional[float] = None
    audit_worst_case_pct: Optional[float] = None
    audit_tolerated_additional: Optional[int] = None
    creative_compliant: bool = True
    creative_rejection_reasons: list[str] = field(default_factory=list)
    funnel_counts: dict[str, int] = field(default_factory=dict)
    video_segments: list[VideoSegmentMetric] = field(default_factory=list)
    rejection_reasons: list[str] = field(default_factory=list)
    evidence_refs: list[dict[str, str]] = field(default_factory=list)

    @property
    def is_eligible_for_allocation(self) -> bool:
        if self.scope.eligible != 1:
            return False
        if not self.creative_compliant:
            return False
        if self.meets_limit is not True:
            return False
        if self.outcome_status not in ("confirmed", "projected"):
            return False
        if self.qualifying_outcomes is None:
            return False
        if self.primary_value is None:
            return False
        return True


@dataclass
class CaseBundle:
    request: MarketingRequest
    brief_text: str
    scopes: list[CaseScope]
    ads_by_id: dict[str, AdCatalogItem]
    campaign_ads: list[AdCatalogItem]
    peer_ads: list[AdCatalogItem]
    deliveries_by_scope: dict[str, list[DeliveryRecord]]
    peer_deliveries: list[tuple[AdCatalogItem, CaseScope, DeliveryRecord]]
    ad_limits_by_scope_ad: dict[tuple[str, str], list[AdLimitRecord]]
    outcomes_by_delivery: dict[str, list[OutcomeReport]]
    secondaries_by_delivery: dict[str, list[SecondaryReport]]
    ab_tests_by_comparison: dict[str, list[ABTestRow]]
    video_segments_by_delivery: dict[str, list[VideoSegmentMetric]]
    all_raw_outcomes_count: int = 0
    excluded_after_cutoff_ids: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

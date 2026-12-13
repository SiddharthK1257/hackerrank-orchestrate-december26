"""Deterministic output schema, JSON, budget, cutoff, and constraint validator."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from .data_loader import DatasetRepository
from .evidence_engine import filter_bundle_by_cutoff
from .metrics import compute_all_candidates

REQUIRED_COLUMNS = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]


def validate_output_csv(
    output_csv_path: str | Path,
    repo: DatasetRepository,
    requests_csv: str = "marketing_requests.csv",
) -> dict[str, Any]:
    """Validate CSV schema, row count, JSON arrays, budget reconciliation, and constraints."""
    requests = repo.load_requests(requests_csv)
    expected_ids = [r.case_id for r in requests]
    req_by_id = {r.case_id: r for r in requests}

    with open(output_csv_path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        actual_cols = reader.fieldnames
        rows = list(reader)

    errors: list[str] = []
    if actual_cols != REQUIRED_COLUMNS:
        errors.append(f"Header mismatch: got {actual_cols}, expected {REQUIRED_COLUMNS}")

    if len(rows) != len(expected_ids):
        errors.append(f"Row count mismatch: got {len(rows)}, expected {len(expected_ids)}")

    seen_ids: set[str] = set()
    for row in rows:
        cid = row.get("case_id", "")
        if cid in seen_ids:
            errors.append(f"Duplicate case_id: {cid}")
        seen_ids.add(cid)
        if cid not in req_by_id:
            errors.append(f"Unexpected case_id: {cid}")
            continue

        req = req_by_id[cid]
        # Validate JSON columns
        parsed_json: dict[str, list] = {}
        for jcol in [
            "allocations_json",
            "decision_metrics_json",
            "creative_recommendations_json",
            "comparisons_json",
            "evidence_refs_json",
        ]:
            raw = row.get(jcol, "")
            try:
                val = json.loads(raw)
                if not isinstance(val, list):
                    errors.append(f"{cid} {jcol}: not a JSON array")
                else:
                    parsed_json[jcol] = val
            except Exception as exc:
                errors.append(f"{cid} {jcol}: invalid JSON ({exc})")

        # Validate budget reconciliation
        try:
            unalloc = float(row.get("unallocated_budget_usd", "nan"))
        except ValueError:
            errors.append(f"{cid}: non-numeric unallocated_budget_usd")
            unalloc = 0.0

        allocs = parsed_json.get("allocations_json", [])
        total_alloc = sum(float(a.get("allocation_usd", 0)) for a in allocs)
        if abs((total_alloc + unalloc) - req.budget_usd) > 0.01:
            errors.append(
                f"{cid}: budget mismatch alloc={total_alloc} + unalloc={unalloc} != {req.budget_usd}"
            )
        if unalloc < -1e-6:
            errors.append(f"{cid}: negative unallocated_budget_usd={unalloc}")

        # Validate scope eligibility, caps, secondary compliance
        bundle = filter_bundle_by_cutoff(repo.get_raw_case_bundle(req))
        cands, constraints = compute_all_candidates(bundle)
        cand_map = {(c.scope_id, c.ad_id): c for c in cands}
        scope_map = {s.scope_id: s for s in bundle.scopes}
        scope_spent: dict[str, float] = {}
        ad_spent: dict[str, float] = {}

        for a in allocs:
            ad_id = a.get("ad_variant_id")
            sc_id = (a.get("scope") or {}).get("scope_id")
            amt = float(a.get("allocation_usd", 0))
            if amt <= 0:
                errors.append(f"{cid}: non-positive allocation {amt} for {ad_id} in {sc_id}")
            sc = scope_map.get(sc_id)
            if sc is None or sc.eligible != 1:
                errors.append(f"{cid}: allocation to ineligible/missing scope {sc_id}")
            cand = cand_map.get((sc_id, ad_id))
            if cand is None:
                errors.append(f"{cid}: allocation to unknown (scope={sc_id}, ad={ad_id})")
            else:
                if cand.meets_limit is not True:
                    errors.append(f"{cid}: allocation to secondary-noncompliant {ad_id} in {sc_id}")
                if cand.effective_ad_cap_usd is not None and amt > cand.effective_ad_cap_usd + 1e-6:
                    errors.append(f"{cid}: ad limit exceeded ({amt} > {cand.effective_ad_cap_usd}) for {ad_id} in {sc_id}")
            scope_spent[sc_id] = scope_spent.get(sc_id, 0.0) + amt
            if ad_id:
                ad_spent[ad_id] = ad_spent.get(ad_id, 0.0) + amt

        for sc_id, spent in scope_spent.items():
            sc = scope_map.get(sc_id)
            if sc and sc.max_spend_usd is not None and spent > sc.max_spend_usd + 1e-6:
                errors.append(f"{cid}: scope cap exceeded ({spent} > {sc.max_spend_usd}) in {sc_id}")

        for scap in constraints.get("shared_caps") or []:
            tot_shared = sum(ad_spent.get(aid, 0.0) for aid in scap["ads"])
            if tot_shared > float(scap["cap_usd"]) + 1e-6:
                errors.append(
                    f"{cid}: shared cap exceeded ({tot_shared} > {scap['cap_usd']}) across {scap['ads']}"
                )

        if not (row.get("rationale") or "").strip():
            errors.append(f"{cid}: empty rationale")

    missing = set(expected_ids) - seen_ids
    if missing:
        errors.append(f"Missing case_ids ({len(missing)}): {sorted(missing)[:10]}")

    return {
        "valid": len(errors) == 0,
        "row_count": len(rows),
        "expected_count": len(expected_ids),
        "errors": errors,
    }

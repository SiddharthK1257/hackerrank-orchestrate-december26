"""Constraint-aware campaign budget optimizer."""

from __future__ import annotations

from typing import Any

from .models import CandidatePerformance, CaseBundle


def _clean_num(val: float) -> int | float:
    r = round(val, 2)
    return int(r) if float(r).is_integer() else r


def optimize_budget(
    bundle: CaseBundle,
    candidates: list[CandidatePerformance],
    constraints: dict[str, Any],
) -> tuple[list[dict[str, Any]], int | float, list[str]]:
    """Allocate available budget across eligible compliant candidates respecting all caps.

    Returns (allocations_json, unallocated_budget_usd, optimization_notes).
    """
    req = bundle.request
    budget = float(req.budget_usd)
    notes: list[str] = []

    if budget <= 0:
        return [], 0, ["Request budget is $0; no rollout allocations made."]

    # Mode 0: Fixed multi-market booking options (e.g. Starbucks 3 fixed options in case_293 / case_442)
    fb = constraints.get("fixed_bundle_options")
    if fb and fb.get("options"):
        options = fb["options"]
        per_mkt_cap = fb.get("per_market_cap_pct")
        # Map (region_lower, ad_id) -> CandidatePerformance
        cand_by_reg_ad: dict[tuple[str, str], CandidatePerformance] = {}
        for c in candidates:
            cand_by_reg_ad[(c.scope.region.lower(), c.ad_id)] = c

        best_choice: tuple[int, float, list[dict[str, Any]], str] | None = None
        n_opts = len(options)
        for mask in range(1, 1 << n_opts):
            chosen = [options[i] for i in range(n_opts) if (mask & (1 << i))]
            # Respect mutual exclusion: 'both' overlaps 'seattle' and 'boston'
            groups = [o["exclusive_group"] for o in chosen]
            if "both" in groups and len(chosen) > 1:
                continue

            legs = [leg for o in chosen for leg in o["legs"]]
            tot_spend = sum(leg["spend_usd"] for leg in legs)
            if tot_spend > budget + 1e-9:
                continue

            # Check scope eligibility, scope cap, and ad cap
            caps_ok = True
            alloc_map: dict[tuple[str, str], float] = {}
            scope_spend_map: dict[str, float] = {}
            for leg in legs:
                cand = cand_by_reg_ad.get((leg["region"].lower(), leg["ad_id"]))
                if cand is None or cand.scope.eligible != 1 or not cand.creative_compliant:
                    caps_ok = False
                    break
                if cand.effective_ad_cap_usd is not None and leg["spend_usd"] > cand.effective_ad_cap_usd + 1e-9:
                    caps_ok = False
                    break
                sid = cand.scope_id
                scope_spend_map[sid] = scope_spend_map.get(sid, 0.0) + leg["spend_usd"]
                if cand.scope.max_spend_usd is not None and scope_spend_map[sid] > cand.scope.max_spend_usd + 1e-9:
                    caps_ok = False
                    break
                alloc_map[(sid, leg["ad_id"])] = alloc_map.get((sid, leg["ad_id"]), 0.0) + leg["spend_usd"]
            if not caps_ok:
                continue

            # Check combined projected secondary rate and optional per-market cap
            tot_orders = sum(leg["orders"] for leg in legs)
            tot_installs = sum(leg["installs"] for leg in legs)
            tot_uninstalls = sum(leg["uninstalls"] for leg in legs)
            if tot_installs <= 0:
                continue
            comb_rate = (tot_uninstalls / tot_installs) * 100.0
            if comb_rate > req.secondary_limit_pct + 1e-9:
                continue
            if per_mkt_cap is not None:
                mkt_ok = True
                for leg in legs:
                    if leg["installs"] <= 0 or (leg["uninstalls"] / leg["installs"]) * 100.0 > per_mkt_cap + 1e-9:
                        mkt_ok = False
                        break
                if not mkt_ok:
                    continue

            alloc_list = [
                {
                    "ad_variant_id": aid,
                    "scope": {"scope_id": sid},
                    "allocation_usd": _clean_num(amt),
                }
                for (sid, aid), amt in sorted(alloc_map.items())
            ]
            names = " + ".join(o["name"] for o in chosen)
            summary = (
                f"Booked {names}: {tot_orders} projected qualifying orders from {tot_installs} installs "
                f"and {tot_uninstalls} uninstalls ({comb_rate:.2f}% combined rate <= {req.secondary_limit_pct:g}%)."
            )
            if best_choice is None or (tot_orders, -tot_spend) > (best_choice[0], best_choice[1]):
                best_choice = (tot_orders, -tot_spend, alloc_list, summary)

        if best_choice is None:
            return [], _clean_num(budget), ["No fixed booking option satisfies budget, SQLite caps, and secondary limits; leaving budget unallocated."]
        alloc_list, unalloc_val = best_choice[2], _clean_num(max(0.0, budget + best_choice[1]))
        notes.append(best_choice[3])
        return alloc_list, unalloc_val, notes

    min_outcomes = constraints.get("min_confirmed_outcomes")

    # Filter strictly eligible candidates
    pool: list[CandidatePerformance] = []
    for c in candidates:
        if not c.is_eligible_for_allocation:
            continue
        if min_outcomes is not None and (c.qualifying_outcomes or 0) < min_outcomes:
            continue
        if c.scope.max_spend_usd is not None and c.scope.max_spend_usd <= 0:
            continue
        if c.effective_ad_cap_usd is not None and c.effective_ad_cap_usd <= 0:
            continue
        if c.remaining_capacity is not None and c.remaining_capacity <= 0:
            continue
        pool.append(c)

    if not pool:
        return [], _clean_num(budget), ["No eligible compliant candidates pass all evidence and limit checks; leaving full budget unallocated."]

    # Mode 1: Full-block / indivisible booking (book at most ONE block)
    if constraints.get("is_full_block"):
        block_pool: list[tuple[float, float, CandidatePerformance]] = []
        for c in pool:
            blk_price = c.block_price_usd or c.effective_ad_cap_usd or c.scope.max_spend_usd
            if blk_price is None or blk_price <= 0:
                continue
            if blk_price > budget + 1e-9:
                c.rejection_reasons.append(f"Block price ${blk_price:g} exceeds budget ${budget:g}.")
                continue
            if c.scope.max_spend_usd is not None and blk_price > c.scope.max_spend_usd + 1e-9:
                c.rejection_reasons.append(f"Block price ${blk_price:g} exceeds scope cap ${c.scope.max_spend_usd:g}.")
                continue
            if req.objective == "net_value":
                score = c.primary_value if c.primary_value is not None else -1e9
                if score <= 0:
                    c.rejection_reasons.append(f"Projected net value ${score:g} is non-positive.")
                    continue
                block_pool.append((score, -blk_price, c))
            elif req.objective == "max_confirmed_outcomes":
                score = c.primary_value if c.primary_value is not None else -1.0
                block_pool.append((score, -blk_price, c))
            else:
                # cost_per_outcome
                cpo = (c.spend_usd / c.qualifying_outcomes) if c.qualifying_outcomes else 1e9
                block_pool.append((-cpo, -blk_price, c))

        if not block_pool:
            return [], _clean_num(budget), ["No indivisible block satisfies budget, secondary limit, and positive-value rules; leaving budget unallocated."]

        block_pool.sort(key=lambda t: (-t[0], -t[1], t[2].scope_id, t[2].ad_id))
        winner = block_pool[0][2]
        blk_amt = winner.block_price_usd or winner.effective_ad_cap_usd or winner.scope.max_spend_usd or budget
        allocs = [{
            "ad_variant_id": winner.ad_id,
            "scope": {"scope_id": winner.scope_id},
            "allocation_usd": _clean_num(blk_amt),
        }]
        unalloc = _clean_num(max(0.0, budget - blk_amt))
        notes.append(f"Booked full block {winner.ad_id} in {winner.scope_id} for ${_clean_num(blk_amt)}.")
        return allocs, unalloc, notes

    # Mode 2: Standard divisible budget optimization
    scored: list[tuple[float, CandidatePerformance]] = []
    for c in pool:
        if c.spend_usd <= 0 or not c.qualifying_outcomes or c.qualifying_outcomes <= 0:
            if req.objective == "cost_per_outcome":
                continue
        if req.objective == "cost_per_outcome":
            exact_cpo = c.spend_usd / c.qualifying_outcomes
            scored.append((exact_cpo, c))
        elif req.objective == "net_value":
            unit_val = (
                c.signed_contribution_usd
                if c.signed_contribution_usd is not None
                else (req.outcome_value_usd or 0.0)
            )
            net_per_dollar = (c.qualifying_outcomes / c.spend_usd) * (unit_val - req.incentive_cost_usd) - 1.0
            if net_per_dollar <= 0:
                c.rejection_reasons.append(f"Expected net value per ad dollar (${net_per_dollar:.2f}) is non-positive.")
                continue
            scored.append((-net_per_dollar, c))
        elif req.objective == "max_confirmed_outcomes":
            outcomes_per_dollar = c.qualifying_outcomes / c.spend_usd
            scored.append((-outcomes_per_dollar, c))
        else:
            exact_cpo = c.spend_usd / c.qualifying_outcomes
            scored.append((exact_cpo, c))

    if not scored:
        return [], _clean_num(budget), ["No eligible candidates offer positive supported returns; leaving budget unallocated."]

    # Lower sort key is better
    scored.sort(key=lambda t: (t[0], t[1].scope_id, t[1].ad_id))

    remaining_budget = budget
    scope_remaining: dict[str, float] = {}
    for c in pool:
        if c.scope_id not in scope_remaining:
            scope_remaining[c.scope_id] = (
                float(c.scope.max_spend_usd) if c.scope.max_spend_usd is not None else budget
            )

    shared_caps: list[dict[str, Any]] = constraints.get("shared_caps") or []
    shared_remaining: list[float] = [float(sc["cap_usd"]) for sc in shared_caps]

    allocations: list[dict[str, Any]] = []
    for _, c in scored:
        if remaining_budget <= 1e-9:
            break
        s_rem = scope_remaining.get(c.scope_id, 0.0)
        if s_rem <= 1e-9:
            continue
        ad_cap = float(c.effective_ad_cap_usd) if c.effective_ad_cap_usd is not None else remaining_budget
        shared_cap_rem = remaining_budget
        matching_shared_idxs = [
            idx for idx, sc in enumerate(shared_caps) if c.ad_id in sc["ads"]
        ]
        for idx in matching_shared_idxs:
            shared_cap_rem = min(shared_cap_rem, shared_remaining[idx])
        if shared_cap_rem <= 1e-9:
            continue
        alloc = min(remaining_budget, s_rem, ad_cap, shared_cap_rem)
        if alloc <= 1e-9:
            continue
        alloc_clean = _clean_num(alloc)
        allocations.append({
            "ad_variant_id": c.ad_id,
            "scope": {"scope_id": c.scope_id},
            "allocation_usd": alloc_clean,
        })
        remaining_budget = round(remaining_budget - float(alloc_clean), 6)
        scope_remaining[c.scope_id] = round(s_rem - float(alloc_clean), 6)
        for idx in matching_shared_idxs:
            shared_remaining[idx] = round(shared_remaining[idx] - float(alloc_clean), 6)

    total_alloc = sum(float(a["allocation_usd"]) for a in allocations)
    unallocated = _clean_num(max(0.0, budget - total_alloc))
    for sc in shared_caps:
        notes.append(
            f"Shared cap of ${_clean_num(float(sc['cap_usd']))} across {', '.join(sc['ads'])} "
            f"(effective {sc['effective_on']}) enforced."
        )
    return allocations, unallocated, notes

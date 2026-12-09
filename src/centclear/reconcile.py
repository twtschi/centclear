"""Payout-to-bank reconciliation engine with exact integer-cent arithmetic."""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations

from centclear.anomalies import detect_payout_anomalies
from centclear.money import format_minor_units
from centclear.parsers.dates import business_days_between
from centclear.schema import (
    Anomaly,
    BankDeposit,
    BankMatch,
    ClearingRollForward,
    PayoutRecord,
    ReconciliationResult,
)


def _channel_hint_matches(channel: str, deposit: BankDeposit) -> bool:
    hay = f"{deposit.description} {deposit.reference}".lower()
    ch = channel.lower()
    if ch in hay:
        return True
    if ch == "amazon" and ("amzn" in hay or "amazon" in hay):
        return True
    if ch == "shopify" and ("shopify" in hay or "shp" in hay):
        return True
    if ch == "stripe" and ("stripe" in hay or "po_" in hay):
        return True
    if ch == "paypal" and ("paypal" in hay):
        return True
    return False


def _ref_matches(payout: PayoutRecord, deposit: BankDeposit) -> bool:
    hay = f"{deposit.reference} {deposit.description}".lower()
    if payout.bank_reference and payout.bank_reference.lower() in hay:
        return True
    if payout.payout_id and len(payout.payout_id) >= 5 and payout.payout_id.lower() in hay:
        return True
    return False


def reconcile_payouts(
    payouts: list[PayoutRecord],
    bank_deposits: list[BankDeposit],
    parser_anomalies: list[Anomaly] | None = None,
    max_lag_business_days: int = 5,
    max_fee_bps: int = 400,
    opening_balances: dict[tuple[str, str], int] | None = None,
    actual_ending_balances: dict[tuple[str, str], int] | None = None,
) -> ReconciliationResult:
    """Reconcile gateway payouts against bank deposits to the exact integer cent.

    Matching phases:
      1. Exact 1-to-1 match by currency + exact amount + reference match within lag window.
      2. Exact 1-to-1 match by currency + exact amount + channel hint (or closest date) within lag window.
      3. Exact many-to-1 batch match (2 to 4 same-channel payouts summing exactly to 1 bank deposit).
      4. Short/Over deposit match (reference match OR channel-hinted deposit within lag window with variance != 0).
      5. Remaining unmatched payouts -> missing_deposit critical anomalies.
    """
    anomalies: list[Anomaly] = list(parser_anomalies or [])
    anomalies.extend(detect_payout_anomalies(payouts, max_fee_bps=max_fee_bps))

    used_deposit_ids: set[str] = set()
    matched_payout_indices: set[int] = set()
    matches: list[BankMatch] = []

    # Helper to compute valid lag (allow up to -1 business day for timezone differences)
    def in_window(p_date: str, d_date: str) -> tuple[bool, int]:
        if not p_date or not d_date:
            return True, 0
        lag = business_days_between(p_date, d_date)
        return (-1 <= lag <= max_lag_business_days), lag

    # Phase 1: Exact 1-to-1 with explicit reference match
    for i, p in enumerate(payouts):
        best: tuple[int, BankDeposit, int] | None = None
        for d in bank_deposits:
            if d.deposit_id in used_deposit_ids:
                continue
            if d.currency != p.currency or d.amount_minor != p.net_minor:
                continue
            ok, lag = in_window(p.payout_date, d.deposit_date)
            if not ok:
                continue
            if _ref_matches(p, d):
                score = abs(lag)
                if best is None or score < best[0]:
                    best = (score, d, lag)
        if best is not None:
            _, dep, lag = best
            used_deposit_ids.add(dep.deposit_id)
            matched_payout_indices.add(i)
            matches.append(
                BankMatch(
                    payout_ids=(p.payout_id,),
                    channel=p.channel,
                    currency=p.currency,
                    expected_minor=p.net_minor,
                    deposited_minor=dep.amount_minor,
                    variance_minor=0,
                    deposit_id=dep.deposit_id,
                    deposit_date=dep.deposit_date,
                    lag_business_days=lag,
                    match_type="exact_1to1",
                    bank_reference=dep.reference or p.bank_reference,
                )
            )

    # Phase 2: Exact 1-to-1 by amount + window (prefer channel hint + smallest lag)
    for i, p in enumerate(payouts):
        if i in matched_payout_indices or p.net_minor == 0:
            continue
        best2: tuple[int, int, BankDeposit, int] | None = None
        for d in bank_deposits:
            if d.deposit_id in used_deposit_ids:
                continue
            if d.currency != p.currency or d.amount_minor != p.net_minor:
                continue
            ok, lag = in_window(p.payout_date, d.deposit_date)
            if not ok:
                continue
            hint_rank = 0 if _channel_hint_matches(p.channel, d) else 1
            score = abs(lag)
            if best2 is None or (hint_rank, score) < (best2[0], best2[1]):
                best2 = (hint_rank, score, d, lag)
        if best2 is not None:
            _, _, dep, lag = best2
            used_deposit_ids.add(dep.deposit_id)
            matched_payout_indices.add(i)
            matches.append(
                BankMatch(
                    payout_ids=(p.payout_id,),
                    channel=p.channel,
                    currency=p.currency,
                    expected_minor=p.net_minor,
                    deposited_minor=dep.amount_minor,
                    variance_minor=0,
                    deposit_id=dep.deposit_id,
                    deposit_date=dep.deposit_date,
                    lag_business_days=lag,
                    match_type="exact_1to1",
                    bank_reference=dep.reference or p.bank_reference,
                )
            )

    # Phase 3: Exact many-to-1 batch match (2..4 unmatched same-channel payouts == 1 bank deposit)
    unmatched_by_group: dict[tuple[str, str], list[int]] = defaultdict(list)
    for i, p in enumerate(payouts):
        if i not in matched_payout_indices and p.net_minor != 0:
            unmatched_by_group[(p.channel, p.currency)].append(i)

    for (channel, currency), idxs in sorted(unmatched_by_group.items()):
        if len(idxs) < 2:
            continue
        for d in bank_deposits:
            if d.deposit_id in used_deposit_ids or d.currency != currency:
                continue
            candidates = [
                i for i in idxs
                if i not in matched_payout_indices and in_window(payouts[i].payout_date, d.deposit_date)[0]
            ]
            if len(candidates) < 2:
                continue
            # Cap search window for performance on large batches
            search_pool = candidates[:16]
            found_combo: tuple[int, ...] | None = None
            for r in range(2, min(5, len(search_pool) + 1)):
                for combo in combinations(search_pool, r):
                    if sum(payouts[idx].net_minor for idx in combo) == d.amount_minor:
                        found_combo = combo
                        break
                if found_combo is not None:
                    break
            if found_combo is not None:
                used_deposit_ids.add(d.deposit_id)
                for idx in found_combo:
                    matched_payout_indices.add(idx)
                lags = [business_days_between(payouts[idx].payout_date, d.deposit_date) for idx in found_combo]
                matches.append(
                    BankMatch(
                        payout_ids=tuple(payouts[idx].payout_id for idx in found_combo),
                        channel=channel,
                        currency=currency,
                        expected_minor=d.amount_minor,
                        deposited_minor=d.amount_minor,
                        variance_minor=0,
                        deposit_id=d.deposit_id,
                        deposit_date=d.deposit_date,
                        lag_business_days=max(lags),
                        match_type="exact_many_to_1",
                        bank_reference=d.reference,
                    )
                )

    # Phase 4: Short/Over deposit detection (reference match OR channel-hint within window)
    for i, p in enumerate(payouts):
        if i in matched_payout_indices:
            continue
        best_var: tuple[int, int, int, BankDeposit, int] | None = None
        for d in bank_deposits:
            if d.deposit_id in used_deposit_ids or d.currency != p.currency:
                continue
            ok, lag = in_window(p.payout_date, d.deposit_date)
            if not ok:
                continue
            ref_hit = _ref_matches(p, d)
            hint_hit = _channel_hint_matches(p.channel, d)
            if not (ref_hit or hint_hit):
                continue
            # Require same sign, non-zero payout, and variance within 25% unless explicit ref match
            variance = d.amount_minor - p.net_minor
            if not ref_hit:
                if p.net_minor == 0:
                    continue
                if (d.amount_minor > 0) != (p.net_minor > 0):
                    continue
                if abs(variance) * 4 > abs(p.net_minor):
                    continue
            rank = 0 if ref_hit else 1
            if best_var is None or (rank, abs(variance), abs(lag)) < (best_var[0], best_var[1], best_var[2]):
                best_var = (rank, abs(variance), abs(lag), d, lag)

        if best_var is not None:
            _, _, _, dep, lag = best_var
            variance = dep.amount_minor - p.net_minor
            used_deposit_ids.add(dep.deposit_id)
            matched_payout_indices.add(i)
            mtype = "short_deposit" if variance < 0 else "over_deposit"
            matches.append(
                BankMatch(
                    payout_ids=(p.payout_id,),
                    channel=p.channel,
                    currency=p.currency,
                    expected_minor=p.net_minor,
                    deposited_minor=dep.amount_minor,
                    variance_minor=variance,
                    deposit_id=dep.deposit_id,
                    deposit_date=dep.deposit_date,
                    lag_business_days=lag,
                    match_type=mtype,
                    bank_reference=dep.reference or p.bank_reference,
                )
            )
            anomalies.append(
                Anomaly(
                    code="SHORT_BANK_DEPOSIT" if variance < 0 else "OVER_BANK_DEPOSIT",
                    severity="critical",
                    channel=p.channel,
                    currency=p.currency,
                    payout_id=p.payout_id,
                    reference_id=dep.deposit_id,
                    amount_minor=variance,
                    message=(
                        f"Bank deposit {dep.deposit_id} ({format_minor_units(dep.amount_minor, p.currency)}) "
                        f"differs from {p.channel} payout {p.payout_id} "
                        f"({format_minor_units(p.net_minor, p.currency)}) by "
                        f"{format_minor_units(variance, p.currency)}."
                    ),
                    details={
                        "expected_minor": p.net_minor,
                        "deposited_minor": dep.amount_minor,
                        "variance_minor": variance,
                        "deposit_date": dep.deposit_date,
                    },
                )
            )

    # Phase 5: Unmatched payouts -> zero_net_no_bank_transfer (if $0) or MISSING_BANK_DEPOSIT
    for i, p in enumerate(payouts):
        if i in matched_payout_indices:
            continue
        if p.net_minor == 0:
            matches.append(
                BankMatch(
                    payout_ids=(p.payout_id,),
                    channel=p.channel,
                    currency=p.currency,
                    expected_minor=0,
                    deposited_minor=0,
                    variance_minor=0,
                    deposit_id="",
                    deposit_date="",
                    lag_business_days=0,
                    match_type="zero_net_no_bank_transfer",
                    bank_reference=p.bank_reference,
                )
            )
            continue
        matches.append(
            BankMatch(
                payout_ids=(p.payout_id,),
                channel=p.channel,
                currency=p.currency,
                expected_minor=p.net_minor,
                deposited_minor=0,
                variance_minor=-p.net_minor,
                deposit_id="",
                deposit_date="",
                lag_business_days=0,
                match_type="missing_deposit",
                bank_reference=p.bank_reference,
            )
        )
        anomalies.append(
            Anomaly(
                code="MISSING_BANK_DEPOSIT",
                severity="critical",
                channel=p.channel,
                currency=p.currency,
                payout_id=p.payout_id,
                reference_id=p.bank_reference or p.payout_id,
                amount_minor=-p.net_minor,
                message=(
                    f"No matching bank deposit found for {p.channel} payout {p.payout_id} "
                    f"dated {p.payout_date} ({format_minor_units(p.net_minor, p.currency)})."
                ),
                details={"payout_date": p.payout_date, "expected_minor": p.net_minor},
            )
        )

    # Phase 6: Flag unmatched channel-hinted bank deposits (non-ecommerce bank rows stay ignored)
    groups: set[tuple[str, str]] = {(p.channel, p.currency) for p in payouts}
    unmatched_bank_by_group: dict[tuple[str, str], int] = defaultdict(int)
    for d in bank_deposits:
        if d.deposit_id in used_deposit_ids:
            continue
        matching_channels = sorted(
            ch for ch, cur in groups if cur == d.currency and _channel_hint_matches(ch, d)
        )
        if not matching_channels:
            continue
        matched_ch = matching_channels[0]
        unmatched_bank_by_group[(matched_ch, d.currency)] += d.amount_minor
        anomalies.append(
            Anomaly(
                code="UNMATCHED_BANK_DEPOSIT",
                severity="critical",
                channel=matched_ch,
                currency=d.currency,
                payout_id="",
                reference_id=d.deposit_id,
                amount_minor=d.amount_minor,
                message=(
                    f"Unmatched {matched_ch} bank deposit {d.deposit_id} dated {d.deposit_date} "
                    f"({format_minor_units(d.amount_minor, d.currency)}) has no corresponding gateway payout."
                ),
                details={
                    "deposit_date": d.deposit_date,
                    "description": d.description,
                    "reference": d.reference,
                },
            )
        )

    # Clearing Account Roll-Forward per (channel, currency)
    # Non-tautological variance verifies:
    #   (1) component decomposition: gross + refunds + fees + adjustments + reserve + tax == net_minor
    #   (2) bank-side completeness: no unmatched channel-hinted bank deposits
    #   (3) duplicate-payout inflation: duplicate payout IDs break clearing proof
    #   (4) optional actual ending clearing balance check
    openings = opening_balances or {}
    actual_endings = actual_ending_balances or {}
    rollforwards: list[ClearingRollForward] = []
    for channel, currency in sorted(groups):
        opening = openings.get((channel, currency), 0)
        group_payouts = [p for p in payouts if p.channel == channel and p.currency == currency]
        net_activity = sum(p.net_minor for p in group_payouts)
        matched_dep = sum(
            m.deposited_minor for m in matches if m.channel == channel and m.currency == currency
        )
        expected_ending = opening + net_activity - matched_dep
        unmatched_payouts = sum(
            (m.expected_minor - m.deposited_minor)
            for m in matches
            if m.channel == channel and m.currency == currency
        )

        component_variance = 0
        seen_pids: set[str] = set()
        duplicate_payout_minor = 0
        for p in group_payouts:
            if p.payout_id in seen_pids:
                duplicate_payout_minor += p.net_minor
            else:
                seen_pids.add(p.payout_id)
            if p.status != "withdrawal_transfer":
                comp_sum = (
                    p.gross_minor
                    + p.refunds_minor
                    + p.fees_minor
                    + p.adjustments_minor
                    + p.reserve_minor
                    + p.tax_minor
                )
                comp_diff = comp_sum - p.net_minor
                if comp_diff != 0:
                    component_variance += comp_diff
                    anomalies.append(
                        Anomaly(
                            code="PAYOUT_COMPONENT_MISMATCH",
                            severity="critical",
                            channel=p.channel,
                            currency=p.currency,
                            payout_id=p.payout_id,
                            reference_id=p.bank_reference or p.payout_id,
                            amount_minor=comp_diff,
                            message=(
                                f"Payout {p.payout_id} component sum ({format_minor_units(comp_sum, p.currency)}) "
                                f"differs from net ({format_minor_units(p.net_minor, p.currency)}) by "
                                f"{format_minor_units(comp_diff, p.currency)}."
                            ),
                            details={
                                "component_sum_minor": comp_sum,
                                "net_minor": p.net_minor,
                                "unknown_minor": p.unknown_minor,
                            },
                        )
                    )

        unmatched_bank_dep = unmatched_bank_by_group.get((channel, currency), 0)
        match_bridge_variance = (expected_ending - opening) - unmatched_payouts
        ending_diff = (
            actual_endings[(channel, currency)] - expected_ending
            if (channel, currency) in actual_endings
            else 0
        )
        variance = (
            match_bridge_variance
            + component_variance
            - unmatched_bank_dep
            - duplicate_payout_minor
            + ending_diff
        )
        rollforwards.append(
            ClearingRollForward(
                channel=channel,
                currency=currency,
                opening_minor=opening,
                net_activity_minor=net_activity,
                matched_deposits_minor=matched_dep,
                expected_ending_minor=expected_ending,
                unmatched_payouts_minor=unmatched_payouts,
                variance_minor=variance,
                component_variance_minor=component_variance,
                unmatched_bank_deposits_minor=unmatched_bank_dep,
                duplicate_payouts_minor=duplicate_payout_minor,
            )
        )

    return ReconciliationResult(
        payouts=tuple(payouts),
        bank_deposits=tuple(bank_deposits),
        matches=tuple(matches),
        anomalies=tuple(anomalies),
        clearing_rollforward=tuple(rollforwards),
    )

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
        if i in matched_payout_indices:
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
        if i not in matched_payout_indices:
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
            # Require same sign and variance within 25% of payout unless explicit ref match
            variance = d.amount_minor - p.net_minor
            if not ref_hit and p.net_minor != 0 and abs(variance) * 4 > abs(p.net_minor):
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

    # Phase 5: Unmatched payouts -> MISSING_BANK_DEPOSIT
    for i, p in enumerate(payouts):
        if i in matched_payout_indices:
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

    # Clearing Account Roll-Forward per (channel, currency)
    openings = opening_balances or {}
    groups: set[tuple[str, str]] = {(p.channel, p.currency) for p in payouts}
    rollforwards: list[ClearingRollForward] = []
    for channel, currency in sorted(groups):
        opening = openings.get((channel, currency), 0)
        net_activity = sum(p.net_minor for p in payouts if p.channel == channel and p.currency == currency)
        matched_dep = sum(
            m.deposited_minor for m in matches if m.channel == channel and m.currency == currency
        )
        expected_ending = opening + net_activity - matched_dep
        unmatched_payouts = sum(
            (m.expected_minor - m.deposited_minor)
            for m in matches
            if m.channel == channel and m.currency == currency
        )
        # Proof invariant: expected_ending - opening == unmatched_payouts (variance == 0 when roll-forward ties!)
        variance = (expected_ending - opening) - unmatched_payouts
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
            )
        )

    return ReconciliationResult(
        payouts=tuple(payouts),
        bank_deposits=tuple(bank_deposits),
        matches=tuple(matches),
        anomalies=tuple(anomalies),
        clearing_rollforward=tuple(rollforwards),
    )

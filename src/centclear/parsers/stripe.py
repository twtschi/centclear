"""Stripe Balance Change from Activity / Payout Reconciliation CSV parser."""
from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path
from typing import TextIO

from centclear.money import parse_minor_units
from centclear.parsers.dates import parse_iso_date
from centclear.schema import Anomaly, PayoutLine, PayoutRecord


def _get(row: dict[str, str], *keys: str, default: str = "") -> str:
    for k in keys:
        if k in row and row[k] is not None and row[k].strip() != "":
            return row[k].strip()
    return default


def _normalize_stripe_category(raw_cat: str) -> tuple[str, str]:
    c = raw_cat.strip().lower()
    if c in ("charge", "payment"):
        return "charge", "gross_sales"
    if c in ("refund", "payment_refund"):
        return "refund", "refund"
    if c in ("dispute", "chargeback"):
        return "dispute", "dispute"
    if c in ("dispute_reversal", "chargeback_reversal"):
        return "adjustment", "dispute_reversal"
    if c in ("fee", "stripe_fee", "application_fee", "network_cost"):
        return "fee", "processing_fee"
    if c in ("adjustment", "transfer", "other_adjustment", "tax"):
        return "adjustment", "adjustment"
    if c in ("payout", "payout_failure", "payout_cancel"):
        return "payout", "payout_transfer"
    return c or "other", "unknown"


def parse_stripe_balance_csv(
    source: str | Path | TextIO,
    default_currency: str = "USD",
) -> tuple[list[PayoutRecord], list[Anomaly]]:
    """Parse Stripe Balance Change from Activity / Payout Reconciliation CSV."""
    should_close = isinstance(source, (str, Path))
    fh = open(source, "r", encoding="utf-8-sig", newline="") if should_close else source
    reader = csv.DictReader(fh)

    anomalies: list[Anomaly] = []
    lines_by_payout: dict[str, list[PayoutLine]] = defaultdict(list)
    payout_dates: dict[str, str] = {}
    payout_statuses: dict[str, str] = {}
    seen_txn_ids: set[str] = set()

    try:
        for idx, raw in enumerate(reader, start=2):
            if not any((v or "").strip() for v in raw.values()):
                continue
            txn_id = _get(raw, "balance_transaction_id", "id", "Transaction ID", default=f"txn-row-{idx}")
            currency = (_get(raw, "currency", "Currency", default=default_currency)).upper()
            created_raw = _get(raw, "created", "Created (UTC)", "Created")
            tx_date = parse_iso_date(created_raw)
            payout_id = _get(raw, "payout_id", "Payout ID", "automatic_payout_id", default="UNASSIGNED")
            pdate_raw = _get(
                raw,
                "payout_expected_arrival_date",
                "automatic_payout_effective_at",
                "available_on",
                "Available On (UTC)",
                default=created_raw,
            )
            pdate = parse_iso_date(pdate_raw)
            pstatus = _get(raw, "payout_status", "Payout Status", default="paid").lower()
            cat_raw = _get(raw, "reporting_category", "Type", "type", default="charge")
            tx_type, category = _normalize_stripe_category(cat_raw)

            # Skip pure payout-transfer offset rows if present in balance-change export
            if tx_type == "payout":
                continue

            gross = parse_minor_units(_get(raw, "gross", "Amount", "amount", default="0"), currency)
            fee_raw = parse_minor_units(_get(raw, "fee", "Fee", default="0"), currency)
            net = parse_minor_units(_get(raw, "net", "Net", default="0"), currency)

            if txn_id in seen_txn_ids:
                anomalies.append(
                    Anomaly(
                        code="DUPLICATE_TRANSACTION_ID",
                        severity="critical",
                        channel="stripe",
                        currency=currency,
                        payout_id=payout_id,
                        reference_id=txn_id,
                        amount_minor=net,
                        message=f"Duplicate Stripe balance_transaction_id {txn_id} at row {idx}.",
                        details={"row": idx},
                    )
                )
            seen_txn_ids.add(txn_id)

            if fee_raw == 0:
                fee_signed = 0
                math_ok = gross == net
            elif gross - fee_raw == net and (fee_raw > 0 or tx_type != "charge"):
                fee_signed = -fee_raw
                math_ok = True
            elif gross + fee_raw == net and fee_raw < 0:
                fee_signed = fee_raw
                math_ok = True
            else:
                fee_signed = -abs(fee_raw) if tx_type == "charge" else -fee_raw
                math_ok = False

            if not math_ok:
                anomalies.append(
                    Anomaly(
                        code="LINE_MATH_MISMATCH",
                        severity="critical",
                        channel="stripe",
                        currency=currency,
                        payout_id=payout_id,
                        reference_id=txn_id,
                        amount_minor=net - (gross + fee_signed),
                        message=f"Stripe row {idx} ({txn_id}) math mismatch: gross={gross}, fee={fee_raw}, net={net}.",
                        details={"row": idx, "gross_minor": gross, "fee_raw_minor": fee_raw, "net_minor": net},
                    )
                )

            if category == "unknown":
                anomalies.append(
                    Anomaly(
                        code="UNKNOWN_TRANSACTION_TYPE",
                        severity="critical",
                        channel="stripe",
                        currency=currency,
                        payout_id=payout_id,
                        reference_id=txn_id,
                        amount_minor=net,
                        message=f"Unknown Stripe reporting_category {cat_raw!r} at row {idx}.",
                        details={"raw_code": cat_raw, "row": idx},
                    )
                )

            source_id = _get(raw, "source_id", "Source", "Charge ID", default=txn_id)
            desc = _get(raw, "description", "Description", default=cat_raw)

            line = PayoutLine(
                channel="stripe",
                payout_id=payout_id,
                transaction_id=txn_id,
                order_id=source_id,
                tx_date=tx_date,
                posted_at=created_raw or tx_date,
                tx_type=tx_type,
                category=category,
                currency=currency,
                gross_minor=gross,
                fee_minor=fee_signed,
                net_minor=net,
                raw_code=cat_raw,
                description=desc,
                row_number=idx,
            )
            lines_by_payout[payout_id].append(line)
            if payout_id not in payout_dates or pdate > payout_dates[payout_id]:
                payout_dates[payout_id] = pdate
            payout_statuses[payout_id] = pstatus
    finally:
        if should_close:
            fh.close()

    records: list[PayoutRecord] = []
    for pid, group in sorted(lines_by_payout.items()):
        curr = group[0].currency
        gross = sum(l.gross_minor for l in group if l.tx_type == "charge")
        refunds = sum(l.gross_minor for l in group if l.tx_type == "refund")
        fees = sum(l.fee_minor for l in group)
        adjustments = sum(l.gross_minor for l in group if l.tx_type in ("dispute", "adjustment"))
        # Include standalone fee-category rows in fees
        standalone_fees = sum(l.gross_minor for l in group if l.tx_type == "fee")
        fees_total = fees + standalone_fees
        unknown_minor = sum(l.gross_minor for l in group if l.category == "unknown")
        net_total = sum(l.net_minor for l in group)
        records.append(
            PayoutRecord(
                channel="stripe",
                payout_id=pid,
                payout_date=payout_dates[pid],
                currency=curr,
                gross_minor=gross,
                refunds_minor=refunds,
                fees_minor=fees_total,
                adjustments_minor=adjustments,
                reserve_minor=0,
                tax_minor=0,
                net_minor=net_total,
                status=payout_statuses[pid],
                bank_reference=pid if pid != "UNASSIGNED" else "",
                lines=tuple(group),
                unknown_minor=unknown_minor,
            )
        )

    return records, anomalies

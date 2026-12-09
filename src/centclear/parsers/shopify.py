"""Shopify Payments dual-CSV parser (payouts_export.csv + payout_transactions_export.csv)."""
from __future__ import annotations

import csv
import io
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from centclear.money import parse_minor_units
from centclear.parsers.dates import parse_iso_date
from centclear.schema import Anomaly, PayoutLine, PayoutRecord


@dataclass(frozen=True)
class ShopifyPayoutSummaryRow:
    payout_id: str
    payout_date: str
    status: str
    currency: str
    charges_minor: int
    refunds_minor: int
    adjustments_minor: int
    marketplace_tax_minor: int
    advances_minor: int
    reserved_funds_minor: int
    fees_minor: int
    retried_minor: int
    total_minor: int
    bank_reference: str
    row_number: int


def _open_csv(source: str | Path | TextIO) -> tuple[csv.DictReader[str], bool, TextIO]:
    if isinstance(source, (str, Path)):
        fh = open(source, "r", encoding="utf-8-sig", newline="")
        return csv.DictReader(fh), True, fh
    return csv.DictReader(source), False, source


def _get(row: dict[str, str], *keys: str, default: str = "") -> str:
    for k in keys:
        if k in row and row[k] is not None:
            return row[k].strip()
    return default


def parse_shopify_payouts_csv(
    source: str | Path | TextIO,
    default_currency: str = "USD",
) -> tuple[list[ShopifyPayoutSummaryRow], list[Anomaly]]:
    """Parse official Shopify payouts_export.csv summary rows."""
    reader, should_close, fh = _open_csv(source)
    rows: list[ShopifyPayoutSummaryRow] = []
    anomalies: list[Anomaly] = []
    seen_ids: set[str] = set()
    try:
        for idx, raw in enumerate(reader, start=2):
            if not any((v or "").strip() for v in raw.values()):
                continue
            currency = (_get(raw, "Currency") or default_currency).upper()
            payout_date = parse_iso_date(_get(raw, "Payout Date"))
            bank_ref = _get(raw, "Bank Reference")
            payout_id = _get(raw, "Payout ID", "Id", "ID") or f"SHP-{payout_date}-{bank_ref or idx}"
            status = (_get(raw, "Status") or "paid").lower()

            charges = parse_minor_units(_get(raw, "Charges", default="0"), currency)
            refunds = parse_minor_units(_get(raw, "Refunds", default="0"), currency)
            adjustments = parse_minor_units(_get(raw, "Adjustments", default="0"), currency)
            mkt_tax = parse_minor_units(_get(raw, "Marketplace Sales Tax", default="0"), currency)
            advances = parse_minor_units(_get(raw, "Advances", default="0"), currency)
            reserved = parse_minor_units(_get(raw, "Reserved Funds", default="0"), currency)
            fees = parse_minor_units(_get(raw, "Fees", default="0"), currency)
            retried = parse_minor_units(_get(raw, "Retried Amount", default="0"), currency)
            total = parse_minor_units(_get(raw, "Total", default="0"), currency)

            if payout_id in seen_ids:
                anomalies.append(
                    Anomaly(
                        code="DUPLICATE_PAYOUT_ID",
                        severity="critical",
                        channel="shopify",
                        currency=currency,
                        payout_id=payout_id,
                        reference_id=bank_ref or f"row:{idx}",
                        amount_minor=total,
                        message=f"Duplicate Shopify payout ID {payout_id} at row {idx}.",
                        details={"row": idx},
                    )
                )
            seen_ids.add(payout_id)

            rows.append(
                ShopifyPayoutSummaryRow(
                    payout_id=payout_id,
                    payout_date=payout_date,
                    status=status,
                    currency=currency,
                    charges_minor=charges,
                    refunds_minor=refunds,
                    adjustments_minor=adjustments,
                    marketplace_tax_minor=mkt_tax,
                    advances_minor=advances,
                    reserved_funds_minor=reserved,
                    fees_minor=fees,
                    retried_minor=retried,
                    total_minor=total,
                    bank_reference=bank_ref,
                    row_number=idx,
                )
            )
    finally:
        if should_close:
            fh.close()
    return rows, anomalies


def _normalize_shopify_tx_type(raw_type: str) -> tuple[str, str]:
    t = raw_type.strip().lower()
    if t == "charge":
        return "charge", "gross_sales"
    if t == "refund":
        return "refund", "refund"
    if t in ("dispute", "chargeback"):
        return "dispute", "dispute"
    if t in ("shipping_label", "shipping_label_adjustment"):
        return "adjustment", "shipping"
    if t in ("adjustment", "chargeback_won", "dispute_reversal"):
        return "adjustment", "adjustment"
    if t in ("reserve", "reserved_funds"):
        return "reserve", "reserve"
    if t in ("fee", "marketplace_fee"):
        return "fee", "processing_fee"
    return t or "other", "unknown"


def parse_shopify_transactions_csv(
    source: str | Path | TextIO,
    default_currency: str = "USD",
) -> tuple[list[PayoutLine], list[Anomaly]]:
    """Parse official Shopify payout_transactions_export.csv (17 standard columns)."""
    reader, should_close, fh = _open_csv(source)
    lines: list[PayoutLine] = []
    anomalies: list[Anomaly] = []
    try:
        for idx, raw in enumerate(reader, start=2):
            if not any((v or "").strip() for v in raw.values()):
                continue
            currency = (_get(raw, "Currency") or default_currency).upper()
            tx_date_raw = _get(raw, "Transaction Date")
            tx_date = parse_iso_date(tx_date_raw)
            payout_date = parse_iso_date(_get(raw, "Payout Date") or _get(raw, "Available On") or tx_date_raw)
            payout_id = _get(raw, "Payout ID") or f"SHP-{payout_date}"
            order_id = _get(raw, "Order")
            checkout = _get(raw, "Checkout")
            tx_type_raw = _get(raw, "Type")
            tx_type, category = _normalize_shopify_tx_type(tx_type_raw)

            amount = parse_minor_units(_get(raw, "Amount", default="0"), currency)
            fee_raw = parse_minor_units(_get(raw, "Fee", default="0"), currency)
            net = parse_minor_units(_get(raw, "Net", default="0"), currency)

            # Normalize fee as signed deduction (negative for fee charged, positive only for legitimate fee rebates).
            # Standard Shopify payout_transactions_export.csv reports positive Fee deducted from Amount: Amount - Fee == Net.
            # Signed-negative exports report negative Fee added to Amount: Amount + Fee == Net (with Fee < 0).
            # Reject corrupted charge rows where Fee increases Net (e.g. Amount=100, Fee=+2.90, Net=102.90).
            if fee_raw == 0:
                fee_signed = 0
                math_ok = amount == net
            elif amount - fee_raw == net and (fee_raw > 0 or tx_type != "charge"):
                fee_signed = -fee_raw
                math_ok = True
            elif amount + fee_raw == net and fee_raw < 0:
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
                        channel="shopify",
                        currency=currency,
                        payout_id=payout_id,
                        reference_id=order_id or checkout or f"row:{idx}",
                        amount_minor=net - (amount + fee_signed),
                        message=(
                            f"Shopify row {idx} (order {order_id}) math mismatch: "
                            f"amount={amount}, fee={fee_raw}, net={net}."
                        ),
                        details={"row": idx, "amount_minor": amount, "fee_raw_minor": fee_raw, "net_minor": net},
                    )
                )

            if category == "unknown":
                anomalies.append(
                    Anomaly(
                        code="UNKNOWN_TRANSACTION_TYPE",
                        severity="critical",
                        channel="shopify",
                        currency=currency,
                        payout_id=payout_id,
                        reference_id=order_id or f"row:{idx}",
                        amount_minor=net,
                        message=f"Unknown Shopify transaction type {tx_type_raw!r} at row {idx}.",
                        details={"raw_type": tx_type_raw, "row": idx},
                    )
                )

            lines.append(
                PayoutLine(
                    channel="shopify",
                    payout_id=payout_id,
                    transaction_id=checkout or f"shp-row-{idx}",
                    order_id=order_id,
                    tx_date=tx_date,
                    posted_at=tx_date_raw or tx_date,
                    tx_type=tx_type,
                    category=category,
                    currency=currency,
                    gross_minor=amount,
                    fee_minor=fee_signed,
                    net_minor=net,
                    raw_code=tx_type_raw,
                    description=_get(raw, "Payment Method Name") or tx_type_raw,
                    row_number=idx,
                )
            )
    finally:
        if should_close:
            fh.close()
    return lines, anomalies


def parse_shopify_dual_csv(
    transactions_source: str | Path | TextIO | None = None,
    payouts_source: str | Path | TextIO | None = None,
    default_currency: str = "USD",
) -> tuple[list[PayoutRecord], list[Anomaly]]:
    """Parse and 0-cent cross-check Shopify payouts_export.csv + payout_transactions_export.csv."""
    if transactions_source is None and payouts_source is None:
        raise ValueError("Provide at least one of transactions_source or payouts_source")

    anomalies: list[Anomaly] = []
    summary_rows: list[ShopifyPayoutSummaryRow] = []
    tx_lines: list[PayoutLine] = []

    if payouts_source is not None:
        summary_rows, sum_anoms = parse_shopify_payouts_csv(payouts_source, default_currency=default_currency)
        anomalies.extend(sum_anoms)

    if transactions_source is not None:
        tx_lines, tx_anoms = parse_shopify_transactions_csv(transactions_source, default_currency=default_currency)
        anomalies.extend(tx_anoms)

    # Group transaction lines by payout_id
    lines_by_pid: dict[str, list[PayoutLine]] = defaultdict(list)
    lines_by_date_curr: dict[tuple[str, str], list[PayoutLine]] = defaultdict(list)
    for line in tx_lines:
        lines_by_pid[line.payout_id].append(line)
        lines_by_date_curr[(line.tx_date, line.currency)].append(line)

    # Also build mapping by (payout_date from line if embedded in payout_id or grouped)
    records: list[PayoutRecord] = []

    if summary_rows:
        matched_pids: set[str] = set()
        for s in summary_rows:
            matched_lines: list[PayoutLine] = []
            if s.payout_id in lines_by_pid:
                matched_lines = lines_by_pid[s.payout_id]
                matched_pids.add(s.payout_id)
            else:
                # Try matching by payout_date when summary CSV has no explicit Payout ID column
                for pid, group in lines_by_pid.items():
                    if pid in matched_pids:
                        continue
                    if group and group[0].currency == s.currency:
                        # Check if pid embeds payout_date or all lines share payout date <= s.payout_date
                        if s.payout_date in pid or len(summary_rows) == len(lines_by_pid) == 1:
                            matched_lines = group
                            matched_pids.add(pid)
                            break

            if matched_lines:
                tx_net_sum = sum(l.net_minor for l in matched_lines)
                tx_fee_sum = sum(l.fee_minor for l in matched_lines)
                # Official Shopify payouts_export.csv reports signed Fees (negative when deducted).
                # Only negate a positive summary fee if summary row itself uses unsigned-deduction math.
                sum_other = (
                    s.charges_minor
                    + s.refunds_minor
                    + s.adjustments_minor
                    + s.marketplace_tax_minor
                    + s.advances_minor
                    + s.reserved_funds_minor
                    + s.retried_minor
                )
                if (
                    s.fees_minor > 0
                    and sum_other - s.fees_minor == s.total_minor
                    and sum_other + s.fees_minor != s.total_minor
                ):
                    expected_fee_signed = -s.fees_minor
                else:
                    expected_fee_signed = s.fees_minor

                net_diff = tx_net_sum - s.total_minor
                fee_diff = tx_fee_sum - expected_fee_signed

                if net_diff != 0 or fee_diff != 0:
                    anomalies.append(
                        Anomaly(
                            code="PAYOUT_SUMMARY_MISMATCH",
                            severity="critical",
                            channel="shopify",
                            currency=s.currency,
                            payout_id=s.payout_id,
                            reference_id=s.bank_reference or s.payout_id,
                            amount_minor=net_diff if net_diff != 0 else fee_diff,
                            message=(
                                f"Shopify dual-CSV cross-check failed for payout {s.payout_id}: "
                                f"tx_net_sum={tx_net_sum} vs summary_total={s.total_minor} (diff={net_diff}); "
                                f"tx_fee_sum={tx_fee_sum} vs summary_fee={expected_fee_signed} (diff={fee_diff})."
                            ),
                            details={
                                "tx_net_sum_minor": tx_net_sum,
                                "summary_total_minor": s.total_minor,
                                "net_diff_minor": net_diff,
                                "tx_fee_sum_minor": tx_fee_sum,
                                "summary_fee_minor": expected_fee_signed,
                                "fee_diff_minor": fee_diff,
                            },
                        )
                    )
                gross = sum(l.gross_minor for l in matched_lines if l.tx_type == "charge")
                refunds = sum(l.gross_minor for l in matched_lines if l.tx_type == "refund")
                fees = tx_fee_sum + sum(l.gross_minor for l in matched_lines if l.tx_type == "fee")
                adjustments = sum(
                    l.gross_minor for l in matched_lines if l.tx_type in ("adjustment", "dispute")
                )
                reserves = sum(l.gross_minor for l in matched_lines if l.tx_type == "reserve")
                unknown_minor = sum(l.gross_minor for l in matched_lines if l.category == "unknown")
            else:
                gross = s.charges_minor
                refunds = s.refunds_minor
                fees = -abs(s.fees_minor) if s.fees_minor > 0 else s.fees_minor
                adjustments = s.adjustments_minor + s.advances_minor + s.retried_minor
                reserves = s.reserved_funds_minor
                unknown_minor = 0
                if tx_lines:
                    anomalies.append(
                        Anomaly(
                            code="PAYOUT_MISSING_TRANSACTIONS",
                            severity="critical",
                            channel="shopify",
                            currency=s.currency,
                            payout_id=s.payout_id,
                            reference_id=s.bank_reference or s.payout_id,
                            amount_minor=s.total_minor,
                            message=f"Shopify summary payout {s.payout_id} has no matching rows in transactions CSV.",
                        )
                    )

            records.append(
                PayoutRecord(
                    channel="shopify",
                    payout_id=s.payout_id,
                    payout_date=s.payout_date,
                    currency=s.currency,
                    gross_minor=gross,
                    refunds_minor=refunds,
                    fees_minor=fees,
                    adjustments_minor=adjustments,
                    reserve_minor=reserves,
                    tax_minor=s.marketplace_tax_minor,
                    net_minor=s.total_minor,
                    status=s.status,
                    bank_reference=s.bank_reference,
                    lines=tuple(matched_lines),
                    unknown_minor=unknown_minor,
                )
            )

        # Flag orphan transaction payout groups not present in payouts_export.csv
        for pid, group in lines_by_pid.items():
            if pid not in matched_pids:
                net_sum = sum(l.net_minor for l in group)
                anomalies.append(
                    Anomaly(
                        code="PAYOUT_SUMMARY_MISMATCH",
                        severity="critical",
                        channel="shopify",
                        currency=group[0].currency,
                        payout_id=pid,
                        reference_id=group[0].order_id or pid,
                        amount_minor=net_sum,
                        message=f"Transactions exist for payout {pid} (net={net_sum}) missing from payouts_export.csv.",
                    )
                )
    else:
        # Transactions-only mode
        for pid, group in sorted(lines_by_pid.items()):
            curr = group[0].currency
            pdate = max(l.tx_date for l in group)
            gross = sum(l.gross_minor for l in group if l.tx_type == "charge")
            refunds = sum(l.gross_minor for l in group if l.tx_type == "refund")
            fees = sum(l.fee_minor for l in group) + sum(l.gross_minor for l in group if l.tx_type == "fee")
            adjustments = sum(l.gross_minor for l in group if l.tx_type in ("adjustment", "dispute"))
            reserves = sum(l.gross_minor for l in group if l.tx_type == "reserve")
            unknown_minor = sum(l.gross_minor for l in group if l.category == "unknown")
            net_sum = sum(l.net_minor for l in group)
            records.append(
                PayoutRecord(
                    channel="shopify",
                    payout_id=pid,
                    payout_date=pdate,
                    currency=curr,
                    gross_minor=gross,
                    refunds_minor=refunds,
                    fees_minor=fees,
                    adjustments_minor=adjustments,
                    reserve_minor=reserves,
                    tax_minor=0,
                    net_minor=net_sum,
                    status="paid",
                    lines=tuple(group),
                    unknown_minor=unknown_minor,
                )
            )

    return records, anomalies

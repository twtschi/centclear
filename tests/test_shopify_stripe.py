"""Shopify dual-CSV cross-check and Stripe balance-change parser tests."""
from __future__ import annotations

import io
from pathlib import Path

from centclear.parsers.shopify import parse_shopify_dual_csv
from centclear.parsers.stripe import parse_stripe_balance_csv

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_shopify_dual_csv_zero_cent_cross_check() -> None:
    payouts, anomalies = parse_shopify_dual_csv(
        transactions_source=FIXTURES / "shopify_payout_transactions_export.csv",
        payouts_source=FIXTURES / "shopify_payouts_export.csv",
    )
    assert len(payouts) == 3
    assert not any(a.code == "PAYOUT_SUMMARY_MISMATCH" for a in anomalies)
    assert payouts[0].payout_id == "SHP-20260828-01"
    assert payouts[0].net_minor == 22215
    assert payouts[0].fees_minor == -785
    assert payouts[0].bank_reference == "SHP-REF-8801"


def test_shopify_dual_csv_detects_one_cent_mismatch() -> None:
    summary_csv = io.StringIO(
        "Payout Date,Status,Charges,Refunds,Adjustments,Reserved Funds,Fees,Total,Currency,Bank Reference,Payout ID\n"
        "2026-08-28,paid,100.00,0.00,0.00,0.00,-3.20,96.81,USD,REF-1,SHP-1\n"
    )
    tx_csv = io.StringIO(
        "Transaction Date,Type,Order,Card Brand,Card Source,Payout Status,Payout Date,Available On,Amount,Fee,Net,Checkout,Payment Method Name,Presentment Amount,Presentment Currency,Currency,Payout ID\n"
        "2026-08-27,charge,#1,visa,online,paid,2026-08-28,2026-08-28,100.00,3.20,96.80,c1,shopify_payments,100.00,USD,USD,SHP-1\n"
    )
    _, anomalies = parse_shopify_dual_csv(transactions_source=tx_csv, payouts_source=summary_csv)
    mismatch = [a for a in anomalies if a.code == "PAYOUT_SUMMARY_MISMATCH"]
    assert len(mismatch) == 1
    assert mismatch[0].amount_minor == -1


def test_stripe_balance_csv_fees_refunds_and_clawback() -> None:
    payouts, anomalies = parse_stripe_balance_csv(FIXTURES / "stripe_balance_change.csv")
    assert len(payouts) == 2
    assert anomalies == []
    by_id = {p.payout_id: p for p in payouts}
    assert by_id["po_9001"].net_minor == 43520
    assert by_id["po_9001"].fees_minor == -1480
    assert by_id["po_9002"].net_minor == 19020
    assert by_id["po_9002"].fees_minor == -980

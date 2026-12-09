"""Regression tests for reliability audit findings (CRITICAL-1..3, WARNING-1..2)."""
from __future__ import annotations

import csv
import io
from pathlib import Path
import pytest

from centclear.cli import main as cli_main
from centclear.money import currency_exponent, parse_minor_units
from centclear.parsers.shopify import parse_shopify_dual_csv
from centclear.parsers.stripe import parse_stripe_balance_csv
from centclear.reconcile import reconcile_payouts
from centclear.report import write_summary_csv
from centclear.schema import BankDeposit, PayoutRecord


def test_critical1_clearing_variance_breaks_on_component_mismatch_and_unmatched_bank() -> None:
    """Clearing Roll-Forward variance must NOT be a tautology (A - A == 0)."""
    # Case 1: Component sum (100.00 - 2.90 = 97.10) != net_minor (52.90) -> variance != 0
    bad_payout = PayoutRecord(
        channel="shopify",
        payout_id="SHP-CORRUPT",
        payout_date="2026-09-01",
        currency="USD",
        gross_minor=10000,
        refunds_minor=0,
        fees_minor=-290,
        adjustments_minor=0,
        reserve_minor=0,
        tax_minor=0,
        net_minor=5290,
        unknown_minor=-4420,
    )
    dep = BankDeposit("BNK-1", "2026-09-02", "USD", 5290, "SHOPIFY PAYOUT", "SHP-CORRUPT")
    res = reconcile_payouts([bad_payout], [dep])
    cf = res.clearing_rollforward[0]
    assert cf.component_variance_minor == 4420
    assert cf.variance_minor == 4420
    assert any(a.code == "PAYOUT_COMPONENT_MISMATCH" and a.severity == "critical" for a in res.anomalies)

    # Case 2: Unmatched channel-hinted bank deposit breaks clearing variance & raises critical anomaly
    good_payout = PayoutRecord("shopify", "SHP-OK", "2026-09-01", "USD", 10000, 0, -290, 0, 0, 0, 9710)
    deps = [
        BankDeposit("BNK-OK", "2026-09-02", "USD", 9710, "SHOPIFY PAYOUT", "SHP-OK"),
        BankDeposit("BNK-EXTRA", "2026-09-03", "USD", 25000, "SHOPIFY PAYMENTS EXTRA", "SHP-999"),
        BankDeposit("BNK-RENT", "2026-09-03", "USD", -150000, "OFFICE RENT LANDLORD", "RENT"),
    ]
    res2 = reconcile_payouts([good_payout], deps)
    cf2 = res2.clearing_rollforward[0]
    assert cf2.unmatched_bank_deposits_minor == 25000
    assert cf2.variance_minor == -25000
    unmatched_anoms = [a for a in res2.anomalies if a.code == "UNMATCHED_BANK_DEPOSIT"]
    assert len(unmatched_anoms) == 1
    assert unmatched_anoms[0].severity == "critical"
    assert unmatched_anoms[0].reference_id == "BNK-EXTRA"

    # Case 3: Duplicate payout ID inflates net_activity and must break variance
    dup_res = reconcile_payouts([good_payout, good_payout], [deps[0]])
    assert dup_res.clearing_rollforward[0].duplicate_payouts_minor == 9710
    assert dup_res.clearing_rollforward[0].variance_minor == -9710
    assert any(a.code == "DUPLICATE_PAYOUT_ID" and a.severity == "critical" for a in dup_res.anomalies)


def test_critical2_strict_cli_fails_on_missing_transactions_and_unknown_types(tmp_path: Path) -> None:
    """PAYOUT_MISSING_TRANSACTIONS and UNKNOWN_TRANSACTION_TYPE are both critical and fail --strict."""
    summary = tmp_path / "payouts.csv"
    tx = tmp_path / "tx.csv"
    bank = tmp_path / "bank.csv"
    out = tmp_path / "out"

    summary.write_text(
        "Payout Date,Status,Charges,Refunds,Adjustments,Reserved Funds,Fees,Total,Currency,Bank Reference,Payout ID\n"
        "2026-09-01,paid,100.00,0.00,0.00,0.00,-2.90,97.10,USD,REF-1,SHP-1\n"
        "2026-09-02,paid,50.00,0.00,0.00,0.00,-1.50,48.50,USD,REF-2,SHP-2\n",
        encoding="utf-8",
    )
    # SHP-2 missing from transactions CSV
    tx.write_text(
        "Transaction Date,Type,Order,Payout Date,Amount,Fee,Net,Checkout,Payment Method Name,Currency,Payout ID\n"
        "2026-09-01,charge,#1,2026-09-01,100.00,2.90,97.10,c1,shopify_payments,USD,SHP-1\n",
        encoding="utf-8",
    )
    bank.write_text(
        "Date,Description,Amount,Currency,Reference,Deposit ID\n"
        "2026-09-02,SHOPIFY REF-1,97.10,USD,REF-1,BNK-1\n"
        "2026-09-03,SHOPIFY REF-2,48.50,USD,REF-2,BNK-2\n",
        encoding="utf-8",
    )

    _, anoms = parse_shopify_dual_csv(transactions_source=tx, payouts_source=summary)
    missing = [a for a in anoms if a.code == "PAYOUT_MISSING_TRANSACTIONS"]
    assert len(missing) == 1
    assert missing[0].severity == "critical"

    rc = cli_main([
        "reconcile",
        "--shopify-payouts", str(summary),
        "--shopify-transactions", str(tx),
        "--bank", str(bank),
        "--out-dir", str(out),
        "--strict",
    ])
    assert rc == 1


def test_critical3_fee_sign_flip_detection_signed_cross_check_and_unknown_bucket(tmp_path: Path) -> None:
    """Reject charge fee sign-flip (100 + 2.90 = 102.90), compare fees signed, and keep unknown in CSV."""
    # 1. Corrupted Shopify charge row: Amount=100.00, Fee=2.90, Net=102.90 + unknown capital_loan=-50.00
    summary_csv = io.StringIO(
        "Payout Date,Status,Charges,Refunds,Adjustments,Reserved Funds,Fees,Total,Currency,Bank Reference,Payout ID\n"
        "2026-09-01,paid,100.00,0.00,-50.00,0.00,-2.90,52.90,USD,REF-1,SHP-BAD\n"
    )
    tx_csv = io.StringIO(
        "Transaction Date,Type,Order,Payout Date,Amount,Fee,Net,Checkout,Payment Method Name,Currency,Payout ID\n"
        "2026-09-01,charge,#1,2026-09-01,100.00,2.90,102.90,c1,shopify_payments,USD,SHP-BAD\n"
        "2026-09-01,capital_loan,#2,2026-09-01,-50.00,0.00,-50.00,c2,shopify_payments,USD,SHP-BAD\n"
    )
    payouts, anoms = parse_shopify_dual_csv(transactions_source=tx_csv, payouts_source=summary_csv)
    codes = {a.code for a in anoms}
    assert "LINE_MATH_MISMATCH" in codes
    assert "UNKNOWN_TRANSACTION_TYPE" in codes
    assert payouts[0].fees_minor == -290
    assert payouts[0].unknown_minor == -5000

    # Verify payout_summary.csv exposes 'unknown' column so horizontal components are visible
    res = reconcile_payouts(payouts, [BankDeposit("B1", "2026-09-02", "USD", 5290, "SHOPIFY", "REF-1")], parser_anomalies=anoms)
    csv_path = tmp_path / "payout_summary.csv"
    write_summary_csv(res, csv_path)
    rows = list(csv.DictReader(csv_path.open("r", encoding="utf-8")))
    assert rows[0]["unknown"] == "-50.00"
    assert res.clearing_rollforward[0].variance_minor != 0

    # 2. Signed fee comparison: tx has fee rebate (+2.90 on refund), summary says -2.90 -> must flag PAYOUT_SUMMARY_MISMATCH
    sum_signed = io.StringIO(
        "Payout Date,Status,Charges,Refunds,Adjustments,Reserved Funds,Fees,Total,Currency,Bank Reference,Payout ID\n"
        "2026-09-01,paid,0.00,-100.00,0.00,0.00,-2.90,-97.10,USD,REF-S,SHP-SIGN\n"
    )
    tx_signed = io.StringIO(
        "Transaction Date,Type,Order,Payout Date,Amount,Fee,Net,Checkout,Payment Method Name,Currency,Payout ID\n"
        "2026-09-01,refund,#1,2026-09-01,-100.00,-2.90,-97.10,c1,shopify_payments,USD,SHP-SIGN\n"
    )
    _, sign_anoms = parse_shopify_dual_csv(transactions_source=tx_signed, payouts_source=sum_signed)
    assert any(a.code == "PAYOUT_SUMMARY_MISMATCH" for a in sign_anoms)

    # 3. Corrupted Stripe charge row: gross=100, fee=2.90, net=102.90 -> LINE_MATH_MISMATCH
    stripe_bad = io.StringIO(
        "balance_transaction_id,created,available_on,currency,gross,fee,net,reporting_category,source_id,description,payout_id,payout_expected_arrival_date,payout_status\n"
        "txn_bad,2026-09-01,2026-09-02,usd,100.00,2.90,102.90,charge,ch_bad,Order,po_bad,2026-09-02,paid\n"
    )
    st_payouts, st_anoms = parse_stripe_balance_csv(stripe_bad)
    assert any(a.code == "LINE_MATH_MISMATCH" and a.severity == "critical" for a in st_anoms)
    assert st_payouts[0].fees_minor == -290

    # 4. Valid signed-negative Stripe charge row (gross=100, fee=-2.90, net=97.10) still passes cleanly
    stripe_neg_fee = io.StringIO(
        "balance_transaction_id,created,available_on,currency,gross,fee,net,reporting_category,source_id,description,payout_id,payout_expected_arrival_date,payout_status\n"
        "txn_ok,2026-09-01,2026-09-02,usd,100.00,-2.90,97.10,charge,ch_ok,Order,po_ok,2026-09-02,paid\n"
    )
    st_ok, st_ok_anoms = parse_stripe_balance_csv(stripe_neg_fee)
    assert st_ok_anoms == []
    assert st_ok[0].fees_minor == -290


def test_warning1_zero_net_payout_does_not_match_unrelated_bank_deposit() -> None:
    """$0.00 net payout must never fuzzy-match an unrelated $500 bank deposit."""
    zero_payout = PayoutRecord(
        channel="shopify",
        payout_id="SHP-ZERO",
        payout_date="2026-09-01",
        currency="USD",
        gross_minor=10000,
        refunds_minor=-10000,
        fees_minor=0,
        adjustments_minor=0,
        reserve_minor=0,
        tax_minor=0,
        net_minor=0,
    )
    unrelated_dep = BankDeposit("BNK-500", "2026-09-02", "USD", 50000, "SHOPIFY DEPOSIT OTHER", "OTHER-REF")
    res = reconcile_payouts([zero_payout], [unrelated_dep])

    assert len(res.matches) == 1
    assert res.matches[0].match_type == "zero_net_no_bank_transfer"
    assert res.matches[0].variance_minor == 0
    assert not any(a.code in ("OVER_BANK_DEPOSIT", "MISSING_BANK_DEPOSIT") for a in res.anomalies)
    # The unrelated $500 Shopify deposit is cleanly surfaced as UNMATCHED_BANK_DEPOSIT
    assert any(a.code == "UNMATCHED_BANK_DEPOSIT" and a.reference_id == "BNK-500" for a in res.anomalies)
    assert res.clearing_rollforward[0].variance_minor == -50000


def test_warning2_isk_leading_dot_and_double_negative_rejection() -> None:
    """ISO-4217 ISK is 0-decimal, .50 parses cleanly, and (-12.34) is rejected."""
    assert currency_exponent("ISK") == 0
    assert parse_minor_units("1500", "ISK") == 1500
    assert parse_minor_units(".50", "USD") == 50
    assert parse_minor_units("-.50", "USD") == -50
    assert parse_minor_units("(.50)", "USD") == -50

    with pytest.raises(ValueError):
        parse_minor_units("(-12.34)", "USD")
    with pytest.raises(ValueError):
        parse_minor_units("(-$12.34)", "USD")

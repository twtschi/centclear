"""End-to-end reconciliation, anomaly recall, CLI, and 50k-row performance tests."""
from __future__ import annotations

import json
import time
from pathlib import Path

from centclear.cli import main as cli_main
from centclear.parsers.bank import parse_bank_csv
from centclear.parsers.shopify import parse_shopify_dual_csv
from centclear.parsers.stripe import parse_stripe_balance_csv
from centclear.reconcile import reconcile_payouts
from centclear.schema import BankDeposit, PayoutRecord

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_e2e_reconcile_and_anomaly_recall(tmp_path: Path) -> None:
    rc = cli_main([
        "reconcile",
        "--shopify-payouts", str(FIXTURES / "shopify_payouts_export.csv"),
        "--shopify-transactions", str(FIXTURES / "shopify_payout_transactions_export.csv"),
        "--stripe", str(FIXTURES / "stripe_balance_change.csv"),
        "--bank", str(FIXTURES / "bank_statement.csv"),
        "--out-dir", str(tmp_path),
    ])
    assert rc == 0
    report_json = json.loads((tmp_path / "reconciliation_report.json").read_text(encoding="utf-8"))
    assert (tmp_path / "reconciliation_report.md").exists()
    assert (tmp_path / "payout_summary.csv").exists()

    codes = {a["code"] for a in report_json["anomalies"]}
    assert "SHORT_BANK_DEPOSIT" in codes
    assert "MISSING_BANK_DEPOSIT" in codes
    assert "FEE_RATE_DRIFT" in codes
    assert "DISPUTE_CHARGEBACK" in codes

    # Clearing roll-forward proof variance must be exact 0 cents for every channel
    for cf in report_json["clearing_rollforward"]:
        assert cf["variance_minor"] == 0


def test_many_to_one_batch_deposit_match() -> None:
    payouts = [
        PayoutRecord("shopify", "P1", "2026-08-25", "USD", 10000, 0, -300, 0, 0, 0, 9700),
        PayoutRecord("shopify", "P2", "2026-08-25", "USD", 20000, 0, -600, 0, 0, 0, 19400),
    ]
    deposits = [
        BankDeposit("D1", "2026-08-26", "USD", 29100, "SHOPIFY BATCH DEPOSIT", "BATCH-1"),
    ]
    res = reconcile_payouts(payouts, deposits)
    assert len(res.matches) == 1
    assert res.matches[0].match_type == "exact_many_to_1"
    assert res.matches[0].variance_minor == 0
    assert res.clearing_rollforward[0].variance_minor == 0


def test_50k_rows_performance_under_five_seconds(tmp_path: Path) -> None:
    # Build 50,000 Stripe balance lines grouped into 250 payouts + 250 matching bank deposits
    stripe_path = tmp_path / "stripe_50k.csv"
    bank_path = tmp_path / "bank_250.csv"

    stripe_lines = [
        "balance_transaction_id,created,available_on,currency,gross,fee,net,reporting_category,source_id,description,payout_id,payout_expected_arrival_date,payout_status"
    ]
    bank_lines = ["Date,Description,Amount,Currency,Reference,Deposit ID"]

    for p_idx in range(250):
        pid = f"po_perf_{p_idx:04d}"
        day = (p_idx % 28) + 1
        pdate = f"2026-08-{day:02d}"
        for t_idx in range(200):
            tid = f"txn_{p_idx:04d}_{t_idx:03d}"
            stripe_lines.append(
                f"{tid},{pdate} 10:00:00,{pdate},usd,10.00,0.30,9.70,charge,ch_{tid},Order,{pid},{pdate},paid"
            )
        bank_lines.append(f"{pdate},STRIPE {pid},1940.00,USD,{pid},BNK-{p_idx:04d}")

    stripe_path.write_text("\n".join(stripe_lines) + "\n", encoding="utf-8")
    bank_path.write_text("\n".join(bank_lines) + "\n", encoding="utf-8")

    t0 = time.perf_counter()
    payouts, p_anoms = parse_stripe_balance_csv(stripe_path)
    deposits = parse_bank_csv(bank_path)
    result = reconcile_payouts(payouts, deposits, parser_anomalies=p_anoms)
    elapsed = time.perf_counter() - t0

    assert len(payouts) == 250
    assert sum(len(p.lines) for p in payouts) == 50_000
    assert len(result.anomalies) == 0
    assert all(m.match_type == "exact_1to1" and m.variance_minor == 0 for m in result.matches)
    assert elapsed < 5.0, f"50k reconciliation took {elapsed:.2f}s (limit < 5.0s)"

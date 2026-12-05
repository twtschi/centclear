"""Command-line interface for CentClear."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from centclear import __version__
from centclear.parsers.bank import parse_bank_csv
from centclear.parsers.shopify import parse_shopify_dual_csv
from centclear.parsers.stripe import parse_stripe_balance_csv
from centclear.reconcile import reconcile_payouts
from centclear.report import write_reports
from centclear.schema import Anomaly, PayoutRecord


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="centclear",
        description="Deterministic integer-cent ecommerce payout reconciliation CLI.",
    )
    parser.add_argument("--version", action="version", version=f"centclear {__version__}")

    sub = parser.add_subparsers(dest="command", required=True)
    rec = sub.add_parser("reconcile", help="Reconcile gateway payout CSVs against bank CSV.")
    rec.add_argument("--shopify-payouts", type=Path, default=None, help="Shopify payouts_export.csv path")
    rec.add_argument(
        "--shopify-transactions",
        type=Path,
        default=None,
        help="Shopify payout_transactions_export.csv path",
    )
    rec.add_argument("--stripe", type=Path, default=None, help="Stripe Balance Change / Payout CSV path")
    rec.add_argument("--bank", type=Path, required=True, help="Bank statement CSV path")
    rec.add_argument("--currency", type=str, default="USD", help="Default ISO-4217 currency code")
    rec.add_argument("--max-lag-days", type=int, default=5, help="Max business-day bank settlement lag")
    rec.add_argument("--max-fee-bps", type=int, default=400, help="Fee-rate anomaly threshold in basis points")
    rec.add_argument("--out-dir", type=Path, default=Path("./centclear_out"), help="Output directory")
    rec.add_argument(
        "--strict",
        action="store_true",
        help="Exit with non-zero code if any critical anomaly is detected",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "reconcile":
        payouts: list[PayoutRecord] = []
        parser_anoms: list[Anomaly] = []

        if args.shopify_payouts or args.shopify_transactions:
            sp, sa = parse_shopify_dual_csv(
                transactions_source=args.shopify_transactions,
                payouts_source=args.shopify_payouts,
                default_currency=args.currency,
            )
            payouts.extend(sp)
            parser_anoms.extend(sa)

        if args.stripe:
            stp, sta = parse_stripe_balance_csv(args.stripe, default_currency=args.currency)
            payouts.extend(stp)
            parser_anoms.extend(sta)

        if not payouts:
            print("Error: provide at least one gateway CSV (--shopify-payouts, --shopify-transactions, or --stripe).", file=sys.stderr)
            return 2

        deposits = parse_bank_csv(args.bank, default_currency=args.currency)
        result = reconcile_payouts(
            payouts=payouts,
            bank_deposits=deposits,
            parser_anomalies=parser_anoms,
            max_lag_business_days=args.max_lag_days,
            max_fee_bps=args.max_fee_bps,
        )
        outputs = write_reports(result, args.out_dir)
        crit = sum(1 for a in result.anomalies if a.severity == "critical")
        print(
            f"Reconciled {len(result.payouts)} payout(s) against {len(result.bank_deposits)} bank deposit(s). "
            f"Anomalies: {len(result.anomalies)} (critical: {crit})."
        )
        print(f"Reports written to: {outputs['json'].parent}")
        if args.strict and crit > 0:
            return 1
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())

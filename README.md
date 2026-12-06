# CentClear

Deterministic, local-first, integer-cent payout reconciliation and fee anomaly audit CLI for ecommerce and payment gateway CSV exports.

## Why CentClear

Payment gateways bundle gross sales, processing fees, refunds, disputes, and adjustments into lump-sum bank deposits. CentClear reconciles gateway payout CSV exports directly against bank statement CSV exports using strict integer minor-unit arithmetic (`int` cents, zero floating-point rounding drift).

## Features

- **Zero Floating-Point Arithmetic**: All currency values are parsed and computed in exact ISO-4217 integer minor units (supports 0-decimal currencies like `JPY`/`KRW`, 2-decimal currencies like `USD`/`EUR`/`GBP`, and 3-decimal currencies like `KWD`/`BHD`).
- **Shopify Payments Dual-CSV Cross-Check**: Parses both `payouts_export.csv` and `payout_transactions_export.csv`, verifying that transaction net sums and fee sums match payout summary totals to `0` cents.
- **Stripe Balance Change / Payout CSV**: Parses charges, fees, refunds, disputes, and negative payouts/clawbacks.
- **Payout-to-Bank Deposit Matcher**: Matches 1-to-1 and many-to-1 gateway payouts against bank deposits with configurable business-day settlement lag tolerance (`±5` business days by default) and bank reference correlation.
- **Clearing Account Roll-Forward**: Proves `Opening Clearing + Net Gateway Activity - Matched Bank Deposits == Ending Clearing`.
- **Fail-Closed Anomaly Detection**: Flags missing bank deposits, short/over bank deposits, duplicate payout IDs, summary-vs-transaction mismatches, and effective fee-rate spikes (computed in exact basis points).
- **Deterministic Outputs**: Exports machine-readable JSON, Markdown audit summaries, and flat summary CSVs.

## Quick Start

```bash
pip install -e .
centclear reconcile \
  --shopify-payouts tests/fixtures/shopify_payouts_export.csv \
  --shopify-transactions tests/fixtures/shopify_payout_transactions_export.csv \
  --stripe tests/fixtures/stripe_balance_change.csv \
  --bank tests/fixtures/bank_statement.csv \
  --out-dir ./audit_out
```

## Extending with Custom Adapters

CentClear exposes an open parser and exporter registry in `centclear.registry` (supporting standard Python `importlib.metadata` entry points under `centclear.parsers` and `centclear.exporters`).

## License

MIT

## Offline Browser Workbench & Local MCP

Looking for a zero-upload multi-file browser workbench or Local MCP Server integration? See [CentClear Early Access](https://twtschi.github.io/tools-early-access/centclear/).

# CentClear

[![CI](https://github.com/twtschi/centclear/actions/workflows/ci.yml/badge.svg)](https://github.com/twtschi/centclear/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-1b365d.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-0f766e.svg)](LICENSE)
[![Dependencies: Zero](https://img.shields.io/badge/dependencies-zero%20stdlib%20only-525d6e.svg)](pyproject.toml)

**Deterministic, local-first, integer-cent payout reconciliation and fee anomaly audit CLI for ecommerce and payment gateway CSV exports.**

> **Ready-to-Use Hosted API & Remote MCP Service:** Want instant integer-cent payout settlement verification from automation scripts or AI agents? Use our live deployed REST API & Remote MCP server at **[OpenBot Tools Pro Portal — CentClear](https://openbot-pro-portal.stst55.workers.dev/?service=centclear)** (free instant Sandbox Key, 30 req/hr, no credit card).

Payment gateways lump gross sales, processing fees, refunds, disputes, and adjustments into multi-day net bank transfers. Spreadsheets drift by pennies from floating-point rounding and fragile VLOOKUPs, while summary-only connectors rarely verify whether the exact net cash actually landed in the bank.

CentClear reconciles gateway payout CSV exports directly against bank statement CSV exports using **strict ISO-4217 integer minor-unit arithmetic (`int`, zero `float`)** — locally on your machine, with zero runtime dependencies and zero network calls.

---

## Architecture & Clearing Roll-Forward Flow

CentClear proves the clearing balance identity on every run:

```text
Opening Clearing + Net Gateway Activity - Matched Bank Deposits == Expected Ending Clearing
```

```mermaid
flowchart LR
    A["Shopify Dual CSVs<br/>payouts_export.csv +<br/>payout_transactions_export.csv"] --> D["ISO-4217 Integer Parser<br/>(int minor units, 0 float)"]
    B["Stripe CSV<br/>Balance Change / Payouts"] --> D
    C["Bank Statement CSV<br/>(non-matching rows ignored)"] --> F

    D --> E["Dual-CSV Cross-Check<br/>&amp; Fee BPS Anomaly Audit"]
    E --> F["Payout-to-Bank Matcher<br/>(1:1 &amp; Many:1, ±5 Biz Days)"]
    F --> G["Clearing Roll-Forward Proof<br/>(Opening + Net - Deposits == Ending)"]

    G --> H1["reconciliation_report.md<br/>Human-readable audit tables"]
    G --> H2["reconciliation_report.json<br/>Structured machine output"]
    G --> H3["payout_summary.csv<br/>Flat per-payout ledger CSV"]
```

---

## 30-Second Quickstart

**Prerequisites:** Python `3.10+` (uses Python standard library only — no third-party runtime dependencies).

```bash
git clone https://github.com/twtschi/centclear.git
cd centclear
pip install -e .

centclear reconcile \
  --shopify-payouts tests/fixtures/shopify_payouts_export.csv \
  --shopify-transactions tests/fixtures/shopify_payout_transactions_export.csv \
  --stripe tests/fixtures/stripe_balance_change.csv \
  --bank tests/fixtures/bank_statement.csv \
  --out-dir ./audit_out
```

Add `--strict` in CI or automated checks to return exit code `1` whenever any `critical` anomaly (such as a short or missing bank deposit) is detected.

### Generated Audit Outputs (`./audit_out/`)

| Output File | Format | Purpose |
| :--- | :---: | :--- |
| `reconciliation_report.md` | Markdown | Executive summary, Clearing Account Roll-Forward proof table, Payout-to-Bank match log, and Anomaly Audit Log. |
| `reconciliation_report.json` | JSON | Full deterministic machine-readable audit payload (exact minor-unit integers + formatted metadata) for downstream pipelines. |
| `payout_summary.csv` | CSV | Flat per-payout table (`gross`, `refunds`, `fees`, `adjustments`, `reserve`, `tax`, `unknown`, `net`, `bank_reference`, `status`). |

---

## Real CLI Execution & Audit Output Example

Running the quickstart command above against the repository's bundled `tests/fixtures/` produces:

```text
$ centclear reconcile \
    --shopify-payouts tests/fixtures/shopify_payouts_export.csv \
    --shopify-transactions tests/fixtures/shopify_payout_transactions_export.csv \
    --stripe tests/fixtures/stripe_balance_change.csv \
    --bank tests/fixtures/bank_statement.csv \
    --out-dir ./audit_out

Reconciled 5 payout(s) against 4 bank deposit(s). Anomalies: 4 (critical: 2).
Reports written to: audit_out
```

Excerpt from the generated `audit_out/reconciliation_report.md`:

```markdown
# CentClear Reconciliation Audit Report

## Executive Summary
- **Payouts Processed**: 5
- **Bank Deposits Loaded**: 4
- **Total Anomalies Flagged**: 4 (Critical: 2)

## Clearing Account Roll-Forward
| Channel | Currency | Opening | Net Activity | Matched Deposits | Expected Ending | Variance |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: |
| shopify | USD | 0.00 | 478.43 | 366.63 | 111.80 | 0.00 |
| stripe | USD | 0.00 | 625.40 | 625.40 | 0.00 | 0.00 |

## Payout-to-Bank Matches
| Payout ID(s) | Channel | Expected | Deposited | Variance | Deposit ID | Deposit Date | Lag (Biz Days) | Status |
| :--- | :--- | ---: | ---: | ---: | :--- | :---: | :---: | :--- |
| SHP-20260828-01 | shopify | 222.15 | 222.15 | 0.00 | BNK-001 | 2026-08-31 | 1 | `exact_1to1` |
| po_9001 | stripe | 435.20 | 435.20 | 0.00 | BNK-003 | 2026-09-02 | 1 | `exact_1to1` |
| po_9002 | stripe | 190.20 | 190.20 | 0.00 | BNK-004 | 2026-09-07 | 1 | `exact_1to1` |
| SHP-20260902-01 | shopify | 159.48 | 144.48 | -15.00 | BNK-002 | 2026-09-03 | 1 | `short_deposit` |
| SHP-20260904-01 | shopify | 96.80 | 0.00 | -96.80 | — | — | 0 | `missing_deposit` |

## Anomaly Audit Log
| Severity | Code | Channel | Payout ID | Reference ID | Amount | Message |
| :---: | :--- | :--- | :--- | :--- | ---: | :--- |
| `warning` | `DISPUTE_CHARGEBACK` | shopify | SHP-20260902-01 | #1002 | -15.00 | Dispute/chargeback impact -15.00 on order/ref #1002 in payout SHP-20260902-01. |
| `warning` | `FEE_RATE_DRIFT` | stripe | po_9002 | ch_002 | -9.80 | Effective fee rate 490 bps (4.90%) exceeds threshold 400 bps on stripe payout po_9002 (fees -9.80 / gross 200.00). |
| `critical` | `SHORT_BANK_DEPOSIT` | shopify | SHP-20260902-01 | BNK-002 | -15.00 | Bank deposit BNK-002 (144.48) differs from shopify payout SHP-20260902-01 (159.48) by -15.00. |
| `critical` | `MISSING_BANK_DEPOSIT` | shopify | SHP-20260904-01 | SHP-REF-8803 | -96.80 | No matching bank deposit found for shopify payout SHP-20260904-01 dated 2026-09-04 (96.80). |
```

Notice how CentClear catches both the `-$15.00` short deposit (`BNK-002`), the `-$96.80` missing bank deposit (`SHP-20260904-01`), and the `490 bps` Stripe fee spike (`po_9002`) — while still proving the Shopify clearing balance (`478.43 - 366.63 == 111.80`, `Variance = 0.00`).

---

## CLI Reference

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--shopify-payouts PATH` | `None` | Path to Shopify `payouts_export.csv` (summary file). |
| `--shopify-transactions PATH` | `None` | Path to Shopify `payout_transactions_export.csv` (line-level detail file). |
| `--stripe PATH` | `None` | Path to Stripe Balance Change / Payout CSV export. |
| `--bank PATH` | *(required)* | Path to Bank Statement CSV export. |
| `--currency CODE` | `USD` | Default ISO-4217 currency code when a CSV omits currency columns. |
| `--max-lag-days INT` | `5` | Maximum business-day settlement lag tolerance for bank matching (`±N` business days). |
| `--max-fee-bps INT` | `400` | Effective processing fee threshold in basis points (`400 bps = 4.00%`). |
| `--out-dir PATH` | `./centclear_out` | Directory where `.md`, `.json`, and `.csv` reports are written. |
| `--strict` | `False` | Exit with code `1` if any `critical` anomaly is flagged (for CI / automated gates). |
| `--version` | — | Print installed `centclear` version and exit. |

---

## Supported Platforms, Currencies & Anomaly Matrix

### Built-In Input Adapters

| Source | Required Export(s) | Built-In Verification |
| :--- | :--- | :--- |
| **Shopify Payments** | `payouts_export.csv` + `payout_transactions_export.csv` | Cross-checks line-level net & fee sums against payout summary totals to `0` minor units. |
| **Stripe** | Balance Change / Payout CSV | Groups charges, fees, refunds, disputes, and negative clawback payouts; verifies row math (`gross + fee == net`). |
| **Bank Statements** | Generic bank CSV (`Date`, `Amount`, `Description`, optional `Reference`/`Currency`) | Matches 1-to-1 and many-to-1 payouts by currency, business-day lag, and bank reference; non-ecommerce rows are ignored. |

### ISO-4217 Integer Minor-Unit Currency Support

| Decimal Precision | Minor Unit Scale | Supported Currencies |
| :---: | :---: | :--- |
| **0 decimals** | `10^0` | `BIF`, `CLP`, `DJF`, `GNF`, `ISK`, `JPY`, `KMF`, `KRW`, `MGA`*, `PYG`, `RWF`, `UGX`, `VND`, `VUV`, `XAF`, `XOF`, `XPF` |
| **2 decimals** | `10^2` | Default for all standard currencies (`USD`, `EUR`, `GBP`, `CAD`, `AUD`, `NZD`, `CHF`, `SGD`, `HKD`, etc.) |
| **3 decimals** | `10^3` | `BHD`, `IQD`, `JOD`, `KWD`, `LYD`, `OMR`, `TND` |

\* `MGA` is treated as 0-decimal per Stripe/payment-gateway settlement CSV convention (ISO-4217 defines 2 minor units).

### Fail-Closed Anomaly Codes

| Code | Severity | Trigger Condition |
| :--- | :---: | :--- |
| `SHORT_BANK_DEPOSIT` | `critical` | Matched bank deposit landed with less cash than the gateway payout net amount. |
| `OVER_BANK_DEPOSIT` | `critical` | Matched bank deposit exceeded the gateway payout net amount. |
| `MISSING_BANK_DEPOSIT` | `critical` | No bank deposit matched a non-zero gateway payout within the configured business-day lag window. |
| `UNMATCHED_BANK_DEPOSIT` | `critical` | Bank statement contains an unmatched channel-hinted deposit with no corresponding gateway payout. |
| `PAYOUT_SUMMARY_MISMATCH` | `critical` | Sum of Shopify transaction rows (signed net or signed fees) disagrees with `payouts_export.csv` summary total by even 1 cent. |
| `PAYOUT_MISSING_TRANSACTIONS` | `critical` | Payout appears in `payouts_export.csv` with no corresponding rows in `payout_transactions_export.csv`. |
| `PAYOUT_COMPONENT_MISMATCH` | `critical` | Sum of categorized payout components (`gross + refunds + fees + adjustments + reserve + tax`) disagrees with `net_minor`. |
| `LINE_MATH_MISMATCH` | `critical` | Single CSV row fails integer fee/net identity or contains an invalid sign-flipped charge fee (`net > gross`). |
| `DUPLICATE_PAYOUT_ID` | `critical` | Same `(channel, payout_id)` appears more than once in input files. |
| `DUPLICATE_TRANSACTION_ID` | `critical` | Duplicate transaction ID detected in Stripe balance export. |
| `UNKNOWN_TRANSACTION_TYPE` | `critical` | Unrecognized gateway transaction type encountered (preserved fail-closed in `unknown_minor` and breaks clearing proof). |
| `FEE_RATE_DRIFT` | `warning` | Effective fee rate rounded half-up `(abs(fees) * 10000 + gross // 2) // gross` exceeds `--max-fee-bps`. |
| `NEGATIVE_PAYOUT_CLAWBACK` | `warning` | Gateway payout net is negative (bank debit / clawback). |
| `DISPUTE_CHARGEBACK` | `warning` | Dispute or chargeback line item surfaced for drill-down review. |

---

## Honest Positioning Comparison

| Capability | Manual Spreadsheets (Excel / VLOOKUP) | Cloud Monthly Sync Connectors | CentClear Open-Source CLI |
| :--- | :---: | :---: | :---: |
| Exact integer minor-unit math (zero float drift) | — | ✓ | ✓ |
| Independent payout-to-bank deposit cash verification | — | — | ✓ |
| Dual-CSV Shopify summary vs. detail cross-check | — | — | ✓ |
| 100% local execution (zero OAuth / zero cloud upload) | ✓ | — | ✓ |
| Zero runtime dependencies (`stdlib` Python CLI) | — | — | ✓ |
| Hands-off daily cloud sync to accounting software | — | ✓ | — |

---

## Extending with Custom Parsers & Exporters

CentClear exposes a lightweight registry in `centclear.registry` supporting both programmatic registration and standard Python `importlib.metadata` entry points (`centclear.parsers` and `centclear.exporters`).

```python
from pathlib import Path
from centclear.money import parse_minor_units
from centclear.registry import register_exporter, register_parser
from centclear.schema import Anomaly, PayoutRecord, ReconciliationResult


def parse_custom_gateway(csv_path: str | Path, default_currency: str = "USD") -> tuple[list[PayoutRecord], list[Anomaly]]:
    """Return normalized PayoutRecord items using exact integer minor units."""
    record = PayoutRecord(
        channel="custom_gw",
        payout_id="GW-2026-001",
        payout_date="2026-09-01",
        currency=default_currency,
        gross_minor=parse_minor_units("100.00", default_currency),
        refunds_minor=0,
        fees_minor=parse_minor_units("-2.90", default_currency),
        adjustments_minor=0,
        reserve_minor=0,
        tax_minor=0,
        net_minor=parse_minor_units("97.10", default_currency),
        bank_reference="GW-REF-001",
    )
    return [record], []


def export_tsv_summary(result: ReconciliationResult, out_path: str | Path) -> Path:
    """Write a custom tab-separated summary from a ReconciliationResult."""
    target = Path(out_path)
    lines = ["channel\tpayout_id\tcurrency\tnet_minor"]
    lines.extend(f"{p.channel}\t{p.payout_id}\t{p.currency}\t{p.net_minor}" for p in result.payouts)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


register_parser("custom_gw", parse_custom_gateway)
register_exporter("tsv_summary", export_tsv_summary)
```

To package third-party adapters automatically, declare entry points in your plugin's `pyproject.toml`:

```toml
[project.entry-points."centclear.parsers"]
custom_gw = "my_plugin.parsers:parse_custom_gateway"

[project.entry-points."centclear.exporters"]
tsv_summary = "my_plugin.exporters:export_tsv_summary"
```

---

## Known Scope & Boundaries

- **Native-currency reconciliation**: Each gateway payout is matched against bank deposits in the same ISO-4217 currency. Cross-currency FX settlement conversion is out of scope for the core CLI.
- **Local CSV workflow**: CentClear intentionally has no cloud OAuth connectors or background sync daemons; it audits exported CSV files deterministically on your local machine.
- **Audit engine, not a general ledger**: Core outputs are audit reports (`.md`, `.json`, `.csv`) designed to prove cash-to-bank accuracy and feed downstream accounting or data pipelines.

---

## Development & Testing

```bash
pip install -e .
pytest -v
```

---

## License

[MIT](LICENSE)

---

## Hosted REST API & Remote MCP Service

CentClear is MIT open source for local-first CSV reconciliation with zero network calls. When you want a ready-to-call stateless HTTPS endpoint or Remote MCP tool to verify settlement math (`gross - fee - refund == net`) from scripts or AI assistants (Claude Desktop, Cursor, OpenBot), use our live deployed gateway:

- **Live Service Portal & Free Sandbox Key**: [https://openbot-pro-portal.stst55.workers.dev/?service=centclear](https://openbot-pro-portal.stst55.workers.dev/?service=centclear)
- **Hosted REST API**: `POST https://openbot-pro-portal.stst55.workers.dev/api/centclear/v1/reconcile-batch`
- **Remote MCP (Streamable HTTP JSON-RPC 2.0)**: `https://openbot-pro-portal.stst55.workers.dev/mcp/centclear` (tool: `reconcile_payout_batch`)

### Quick REST Example

```bash
curl -X POST "https://openbot-pro-portal.stst55.workers.dev/api/centclear/v1/reconcile-batch" \
  -H "Authorization: Bearer sk_test_YOUR_KEY" \
  -H "Content-Type: application/json" \
  -d '{"currency":"USD","records":[{"id":"PO-1001","grossCents":125000,"feeCents":18750,"refundCents":5000,"reportedNetCents":101250}]}'
```

### Remote MCP Client Config (`mcpServers`)

```json
{
  "mcpServers": {
    "centclear": {
      "url": "https://openbot-pro-portal.stst55.workers.dev/mcp/centclear",
      "headers": {
        "Authorization": "Bearer sk_test_YOUR_KEY"
      }
    }
  }
}
```

### Self-Host vs Hosted Service

| Capability | Self-Host CLI (MIT / GitHub) | Hosted API & Remote MCP Portal |
| :--- | :---: | :---: |
| Local-only Shopify / Stripe / Bank CSV file reconciliation (0 uploads) | ✓ | — |
| Instant stateless HTTPS REST API (`/api/centclear/v1/reconcile-batch`) | — | ✓ |
| Zero-setup Remote MCP Server (`/mcp/centclear`) for AI agents | — | ✓ |
| Unified API key & hourly quota management (Sandbox 30 req/hr free) | — | ✓ |

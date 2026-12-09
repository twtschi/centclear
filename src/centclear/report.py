"""Deterministic JSON, Markdown, and flat CSV report writers."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from centclear.money import format_minor_units
from centclear.schema import ReconciliationResult


def render_json(result: ReconciliationResult) -> str:
    return json.dumps(result.to_dict(), indent=2, sort_keys=False) + "\n"


def render_markdown(result: ReconciliationResult) -> str:
    act_count = sum(1 for p in result.payouts if p.status == "activity_clearing")
    bank_count = len(result.payouts) - act_count
    payouts_label = (
        f"{len(result.payouts)} ({bank_count} bank-settlement payouts + {act_count} activity-clearing ledger)"
        if act_count > 0
        else str(len(result.payouts))
    )
    lines: list[str] = [
        "# CentClear Reconciliation Audit Report",
        "",
        "## Executive Summary",
        f"- **Payouts Processed**: {payouts_label}",
        f"- **Bank Deposits Loaded**: {len(result.bank_deposits)}",
        f"- **Total Anomalies Flagged**: {len(result.anomalies)} "
        f"(Critical: {sum(1 for a in result.anomalies if a.severity == 'critical')})",
        "",
        "## Clearing Account Roll-Forward",
        "| Channel | Currency | Opening | Net Activity | Matched Deposits | Expected Ending | Variance |",
        "| :--- | :---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for c in result.clearing_rollforward:
        lines.append(
            f"| {c.channel} | {c.currency} | "
            f"{format_minor_units(c.opening_minor, c.currency)} | "
            f"{format_minor_units(c.net_activity_minor, c.currency)} | "
            f"{format_minor_units(c.matched_deposits_minor, c.currency)} | "
            f"{format_minor_units(c.expected_ending_minor, c.currency)} | "
            f"{format_minor_units(c.variance_minor, c.currency)} |"
        )

    lines.extend([
        "",
        "## Payout-to-Bank Matches",
        "| Payout ID(s) | Channel | Expected | Deposited | Variance | Deposit ID | Deposit Date | Lag (Biz Days) | Status |",
        "| :--- | :--- | ---: | ---: | ---: | :--- | :---: | :---: | :--- |",
    ])
    for m in result.matches:
        lines.append(
            f"| {', '.join(m.payout_ids)} | {m.channel} | "
            f"{format_minor_units(m.expected_minor, m.currency)} | "
            f"{format_minor_units(m.deposited_minor, m.currency)} | "
            f"{format_minor_units(m.variance_minor, m.currency)} | "
            f"{m.deposit_id or '—'} | {m.deposit_date or '—'} | "
            f"{m.lag_business_days} | `{m.match_type}` |"
        )

    lines.extend(["", "## Anomaly Audit Log"])
    if not result.anomalies:
        lines.append("No anomalies detected.")
    else:
        lines.extend([
            "| Severity | Code | Channel | Payout ID | Reference ID | Amount | Message |",
            "| :---: | :--- | :--- | :--- | :--- | ---: | :--- |",
        ])
        for a in result.anomalies:
            lines.append(
                f"| `{a.severity}` | `{a.code}` | {a.channel} | {a.payout_id} | "
                f"{a.reference_id} | {format_minor_units(a.amount_minor, a.currency)} | {a.message} |"
            )

    lines.append("")
    return "\n".join(lines)


def write_summary_csv(result: ReconciliationResult, path: str | Path) -> None:
    fieldnames = [
        "channel",
        "payout_id",
        "payout_date",
        "currency",
        "gross",
        "refunds",
        "fees",
        "adjustments",
        "reserve",
        "tax",
        "unknown",
        "net",
        "bank_reference",
        "status",
    ]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for p in result.payouts:
            writer.writerow({
                "channel": p.channel,
                "payout_id": p.payout_id,
                "payout_date": p.payout_date,
                "currency": p.currency,
                "gross": format_minor_units(p.gross_minor, p.currency),
                "refunds": format_minor_units(p.refunds_minor, p.currency),
                "fees": format_minor_units(p.fees_minor, p.currency),
                "adjustments": format_minor_units(p.adjustments_minor, p.currency),
                "reserve": format_minor_units(p.reserve_minor, p.currency),
                "tax": format_minor_units(p.tax_minor, p.currency),
                "unknown": format_minor_units(p.unknown_minor, p.currency),
                "net": format_minor_units(p.net_minor, p.currency),
                "bank_reference": p.bank_reference,
                "status": p.status,
            })


def write_reports(result: ReconciliationResult, out_dir: str | Path) -> dict[str, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    json_path = out / "reconciliation_report.json"
    md_path = out / "reconciliation_report.md"
    csv_path = out / "payout_summary.csv"

    json_path.write_text(render_json(result), encoding="utf-8")
    md_path.write_text(render_markdown(result), encoding="utf-8")
    write_summary_csv(result, csv_path)

    return {"json": json_path, "markdown": md_path, "csv": csv_path}

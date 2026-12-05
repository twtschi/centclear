"""Generic bank statement CSV parser (Chase, Mercury, Wise, Revolut, Xero CSV)."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import TextIO

from centclear.money import parse_minor_units
from centclear.parsers.dates import parse_iso_date
from centclear.schema import BankDeposit


def _get(row: dict[str, str], *keys: str, default: str = "") -> str:
    for k in keys:
        if k in row and row[k] is not None and row[k].strip() != "":
            return row[k].strip()
    return default


def parse_bank_csv(
    source: str | Path | TextIO,
    default_currency: str = "USD",
) -> list[BankDeposit]:
    """Parse bank statement CSV into normalized integer-cent BankDeposit rows."""
    should_close = isinstance(source, (str, Path))
    fh = open(source, "r", encoding="utf-8-sig", newline="") if should_close else source
    reader = csv.DictReader(fh)
    deposits: list[BankDeposit] = []
    try:
        for idx, raw in enumerate(reader, start=2):
            if not any((v or "").strip() for v in raw.values()):
                continue
            date_str = _get(raw, "Date", "Posting Date", "Posted Date", "Transaction Date", "date")
            if not date_str:
                continue
            dep_date = parse_iso_date(date_str)
            currency = (_get(raw, "Currency", "currency", default=default_currency)).upper()

            amt_str = _get(raw, "Amount", "amount", "Net Amount")
            if amt_str:
                amount_minor = parse_minor_units(amt_str, currency)
            else:
                credit = parse_minor_units(_get(raw, "Credit", "Deposit", default="0"), currency)
                debit = parse_minor_units(_get(raw, "Debit", "Withdrawal", default="0"), currency)
                amount_minor = credit - abs(debit)

            desc = _get(raw, "Description", "Memo", "Payee", "Name", "description", default="")
            ref = _get(raw, "Reference", "Bank Reference", "Transaction ID", "reference", default="")
            dep_id = _get(raw, "Deposit ID", "ID", "id", default=f"BNK-{idx}")

            deposits.append(
                BankDeposit(
                    deposit_id=dep_id,
                    deposit_date=dep_date,
                    currency=currency,
                    amount_minor=amount_minor,
                    description=desc,
                    reference=ref,
                    row_number=idx,
                )
            )
    finally:
        if should_close:
            fh.close()
    return deposits

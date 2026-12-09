"""Normalized deterministic data models for payout reconciliation."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class PayoutLine:
    channel: str
    payout_id: str
    transaction_id: str
    order_id: str
    tx_date: str  # YYYY-MM-DD
    posted_at: str  # ISO timestamp or YYYY-MM-DD
    tx_type: str  # charge, refund, fee, dispute, adjustment, reserve, tax, other
    category: str  # normalized bucket e.g. gross_sales, processing_fee, refund, dispute, tax, shipping, reserve, unknown
    currency: str
    gross_minor: int
    fee_minor: int
    net_minor: int
    raw_code: str = ""
    marketplace: str = ""
    description: str = ""
    row_number: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PayoutRecord:
    channel: str
    payout_id: str
    payout_date: str  # YYYY-MM-DD
    currency: str
    gross_minor: int
    refunds_minor: int
    fees_minor: int
    adjustments_minor: int
    reserve_minor: int
    tax_minor: int
    net_minor: int
    status: str = "paid"
    bank_reference: str = ""
    period_start: str = ""
    period_end: str = ""
    lines: tuple[PayoutLine, ...] = ()
    unknown_minor: int = 0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["line_count"] = len(self.lines)
        d.pop("lines", None)
        return d


@dataclass(frozen=True)
class BankDeposit:
    deposit_id: str
    deposit_date: str  # YYYY-MM-DD
    currency: str
    amount_minor: int
    description: str
    reference: str = ""
    row_number: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BankMatch:
    payout_ids: tuple[str, ...]
    channel: str
    currency: str
    expected_minor: int
    deposited_minor: int
    variance_minor: int
    deposit_id: str
    deposit_date: str
    lag_business_days: int
    match_type: str  # exact_1to1, exact_many_to_1, short_deposit, over_deposit, missing_deposit
    bank_reference: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["payout_ids"] = list(self.payout_ids)
        return d


@dataclass(frozen=True)
class Anomaly:
    code: str
    severity: str  # critical, warning
    channel: str
    currency: str
    payout_id: str
    reference_id: str  # order_id / transaction_id / deposit_id
    amount_minor: int
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ClearingRollForward:
    channel: str
    currency: str
    opening_minor: int
    net_activity_minor: int
    matched_deposits_minor: int
    expected_ending_minor: int
    unmatched_payouts_minor: int
    variance_minor: int
    component_variance_minor: int = 0
    unmatched_bank_deposits_minor: int = 0
    duplicate_payouts_minor: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ReconciliationResult:
    payouts: tuple[PayoutRecord, ...]
    bank_deposits: tuple[BankDeposit, ...]
    matches: tuple[BankMatch, ...]
    anomalies: tuple[Anomaly, ...]
    clearing_rollforward: tuple[ClearingRollForward, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": {
                "payout_count": len(self.payouts),
                "bank_deposit_count": len(self.bank_deposits),
                "match_count": len(self.matches),
                "anomaly_count": len(self.anomalies),
                "critical_anomalies": sum(1 for a in self.anomalies if a.severity == "critical"),
            },
            "clearing_rollforward": [c.to_dict() for c in self.clearing_rollforward],
            "matches": [m.to_dict() for m in self.matches],
            "anomalies": [a.to_dict() for a in self.anomalies],
            "payouts": [p.to_dict() for p in self.payouts],
        }

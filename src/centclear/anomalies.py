"""Deterministic anomaly detectors using integer minor units and basis points."""
from __future__ import annotations

from centclear.money import fee_rate_bps, format_minor_units
from centclear.schema import Anomaly, PayoutRecord


def detect_payout_anomalies(
    payouts: list[PayoutRecord],
    max_fee_bps: int = 400,  # 4.00% effective fee rate threshold
) -> list[Anomaly]:
    """Run deterministic anomaly checks across normalized payout records."""
    anomalies: list[Anomaly] = []
    seen_keys: set[tuple[str, str]] = set()

    for p in payouts:
        key = (p.channel, p.payout_id)
        if key in seen_keys:
            anomalies.append(
                Anomaly(
                    code="DUPLICATE_PAYOUT_ID",
                    severity="critical",
                    channel=p.channel,
                    currency=p.currency,
                    payout_id=p.payout_id,
                    reference_id=p.bank_reference or p.payout_id,
                    amount_minor=p.net_minor,
                    message=f"Duplicate payout ID {p.payout_id} for channel {p.channel}.",
                )
            )
        seen_keys.add(key)

        # Effective fee-rate drift check on gross sales (exact integer basis points)
        if p.gross_minor > 0 and p.fees_minor != 0:
            bps = fee_rate_bps(p.fees_minor, p.gross_minor)
            if bps > max_fee_bps:
                # Find highest-fee individual line as drill-down reference if available
                ref_id = p.payout_id
                if p.lines:
                    top_line = max(p.lines, key=lambda l: abs(l.fee_minor))
                    ref_id = top_line.order_id or top_line.transaction_id or p.payout_id
                anomalies.append(
                    Anomaly(
                        code="FEE_RATE_DRIFT",
                        severity="warning",
                        channel=p.channel,
                        currency=p.currency,
                        payout_id=p.payout_id,
                        reference_id=ref_id,
                        amount_minor=p.fees_minor,
                        message=(
                            f"Effective fee rate {bps} bps ({bps // 100}.{bps % 100:02d}%) exceeds "
                            f"threshold {max_fee_bps} bps on {p.channel} payout {p.payout_id} "
                            f"(fees {format_minor_units(p.fees_minor, p.currency)} / "
                            f"gross {format_minor_units(p.gross_minor, p.currency)})."
                        ),
                        details={
                            "effective_bps": bps,
                            "threshold_bps": max_fee_bps,
                            "gross_minor": p.gross_minor,
                            "fees_minor": p.fees_minor,
                        },
                    )
                )

        # Negative payout / clawback warning
        if p.net_minor < 0:
            ref_id = p.payout_id
            if p.lines:
                neg_line = min(p.lines, key=lambda l: l.net_minor)
                ref_id = neg_line.order_id or neg_line.transaction_id or p.payout_id
            anomalies.append(
                Anomaly(
                    code="NEGATIVE_PAYOUT_CLAWBACK",
                    severity="warning",
                    channel=p.channel,
                    currency=p.currency,
                    payout_id=p.payout_id,
                    reference_id=ref_id,
                    amount_minor=p.net_minor,
                    message=(
                        f"Negative payout / clawback of {format_minor_units(p.net_minor, p.currency)} "
                        f"on {p.channel} payout {p.payout_id}."
                    ),
                )
            )

        # Flag disputes / chargebacks for CPA drill-down
        for line in p.lines:
            if line.tx_type == "dispute":
                anomalies.append(
                    Anomaly(
                        code="DISPUTE_CHARGEBACK",
                        severity="warning",
                        channel=p.channel,
                        currency=p.currency,
                        payout_id=p.payout_id,
                        reference_id=line.order_id or line.transaction_id,
                        amount_minor=line.net_minor,
                        message=(
                            f"Dispute/chargeback impact {format_minor_units(line.net_minor, p.currency)} "
                            f"on order/ref {line.order_id or line.transaction_id} in payout {p.payout_id}."
                        ),
                    )
                )

    return anomalies

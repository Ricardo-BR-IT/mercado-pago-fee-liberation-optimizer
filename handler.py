"""
handler.py - Mercado Pago Fee Liberation Optimizer
Core logic for fee simulation, split optimization and settlement reconciliation.
"""

from __future__ import annotations
import datetime
import decimal
import hashlib
import hmac
import json
import math
import re
from decimal import Decimal
from typing import Any, Dict, List, Tuple

try:
    import httpx
except ImportError:
    httpx = None

DECIMAL_CTX = decimal.getcontext()
DECIMAL_CTX.prec = 12

FEE_TABLE: Dict[Tuple[str, str], Decimal] = {
    ("checkout_pro", "D+0"): Decimal("0.0500"),
    ("checkout_pro", "D+14"): Decimal("0.0450"),
    ("checkout_pro", "D+30"): Decimal("0.0400"),
    ("checkout_pro", "PIX"): Decimal("0.0099"),
    ("qr_point", "D+0"): Decimal("0.0450"),
    ("qr_point", "D+14"): Decimal("0.0400"),
    ("qr_point", "D+30"): Decimal("0.0350"),
    ("qr_point", "PIX"): Decimal("0.0099"),
    ("checkout_transparent", "D+0"): Decimal("0.0480"),
    ("checkout_transparent", "D+14"): Decimal("0.0430"),
    ("checkout_transparent", "D+30"): Decimal("0.0380"),
    ("checkout_transparent", "PIX"): Decimal("0.0099"),
}

CHARGEBACK_PENALTY = Decimal("0.0250")

def _to_decimal(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=decimal.ROUND_HALF_UP)

def _fee_rate(method: str, liberation: str, pix_enabled: bool) -> Decimal:
    key = (method, "PIX") if pix_enabled else (method, liberation)
    return FEE_TABLE.get(key, Decimal("0.0500"))

def calculate_net_amount(amount: Decimal, method: str, liberation: str, pix_enabled: bool, expected_chargebacks: int) -> Dict[str, Any]:
    fee_rate = _fee_rate(method, liberation, pix_enabled)
    fee = (amount * fee_rate).quantize(Decimal("0.01"), rounding=decimal.ROUND_HALF_UP)
    cb_fee = (amount * CHARGEBACK_PENALTY * Decimal(expected_chargebacks)).quantize(Decimal("0.01"), rounding=decimal.ROUND_HALF_UP)
    net = (amount - fee - cb_fee).quantize(Decimal("0.01"), rounding=decimal.ROUND_HALF_UP)
    return {"gross_amount": str(amount), "fee_amount": str(fee), "chargeback_penalty": str(cb_fee), "net_amount": str(net)}

def split_amounts(net_amount: Decimal, recipients: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    total_pct = sum(Decimal(str(r["percentage"])) for r in recipients)
    if not math.isclose(float(total_pct), 100.0, abs_tol=0.01):
        raise ValueError("Split percentages must sum to 100")
    allocations = []
    running_total = Decimal("0.00")
    for i, rec in enumerate(recipients):
        pct = Decimal(str(rec["percentage"]))
        if i == len(recipients) - 1:
            share = net_amount - running_total
        else:
            share = (net_amount * pct / Decimal("100")).quantize(Decimal("0.01"), rounding=decimal.ROUND_HALF_UP)
            running_total += share
        allocations.append({"id": rec["id"], "net_share": str(share)})
    return allocations

def execute_action(action: str, payload: dict, tenant_ctx: dict) -> dict:
    if action not in ["simulate_fee_liberation", "optimize_split_rules", "reconcile_settlement"]:
        raise ValueError(f"Unsupported action: {action}")
    
    amount = _to_decimal(payload.get("transaction_amount", 0))
    method = payload.get("payment_method", "checkout_pro")
    liberation = payload.get("liberation_rate", "D+14")
    pix = bool(payload.get("pix_enabled", False))
    cb = int(payload.get("expected_chargebacks", 0))

    if action == "simulate_fee_liberation":
        res = calculate_net_amount(amount, method, liberation, pix, cb)
        if "split_recipients" in payload:
            res["split_allocation"] = split_amounts(Decimal(res["net_amount"]), payload["split_recipients"])
        return {"action": action, "result": res}

    if action == "optimize_split_rules":
        net = Decimal(calculate_net_amount(amount, method, liberation, pix, cb)["net_amount"])
        target = Decimal(str(payload.get("target_seller_pct", 70)))
        seller_share = (net * target / Decimal("100")).quantize(Decimal("0.01"), rounding=decimal.ROUND_HALF_UP)
        return {"action": action, "result": {"new_split": [{"id": "seller", "net_share": str(seller_share)}, {"id": "partner", "net_share": str(net - seller_share)}]}}

    if action == "reconcile_settlement":
        txs = payload.get("transactions", [])
        total_net = sum((Decimal(calculate_net_amount(_to_decimal(t["amount"]), method, t.get("liberation", "D+14"), pix, int(t.get("chargebacks", 0)))["net_amount"]) for t in txs), Decimal("0.00"))
        return {"action": action, "result": {"net_settlement": str(total_net.quantize(Decimal("0.01")))}}
    return {}

def handle_webhook(event_type: str, payload: dict, tenant_ctx: dict) -> dict:
    if event_type in ["payment.created", "order.paid", "order.created", "payment.failed", "settlement.reconcile"]:
        return {"handled": True, "event_type": event_type, "action_result": execute_action("simulate_fee_liberation" if "payment" in event_type else "reconcile_settlement", payload, tenant_ctx)}
    return {"handled": False}
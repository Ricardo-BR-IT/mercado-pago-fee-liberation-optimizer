import pytest
from decimal import Decimal
from handler import execute_action, handle_webhook

def test_simulate_fee_liberation_full_payload():
    """Test primary simulation logic with provided sample payload."""
    payload = {
        "transaction_amount": 12000.0,
        "payment_method": "checkout_pro",
        "split_recipients": [
            {"id": "seller_123", "percentage": 70},
            {"id": "partner_456", "percentage": 30}
        ],
        "liberation_rate": "D+14",
        "pix_enabled": True,
        "expected_chargebacks": 2
    }
    result = execute_action("simulate_fee_liberation", payload, {})
    
    res = result["result"]
    # PIX fee is 0.0099. 12000 * 0.0099 = 118.80
    # Chargeback penalty: 12000 * 0.025 * 2 = 600.00
    # Net: 12000 - 118.80 - 600.00 = 11281.20
    assert res["net_amount"] == "11281.20"
    assert res["fee_amount"] == "118.80"
    assert res["chargeback_penalty"] == "600.00"
    assert len(res["split_allocation"]) == 2
    assert res["split_allocation"][0]["id"] == "seller_123"
    assert res["split_allocation"][0]["net_share"] == "7896.84" # 11281.20 * 0.7

def test_optimize_split_rules_edge_case():
    """Test split optimization with high volume and specific target."""
    payload = {
        "transaction_amount": 50000.0,
        "payment_method": "qr_point",
        "liberation_rate": "D+30",
        "target_seller_pct": 85
    }
    result = execute_action("optimize_split_rules", payload, {})
    
    new_split = result["result"]["new_split"]
    assert new_split[0]["id"] == "seller"
    # Fee: 50000 * 0.035 = 1750.00. Net: 48250.00
    # Seller: 48250 * 0.85 = 41012.50
    assert new_split[0]["net_share"] == "41012.50"
    assert new_split[1]["net_share"] == "7237.50"

def test_reconcile_settlement_multiple_transactions():
    """Test reconciliation of multiple transactions."""
    payload = {
        "transactions": [
            {"amount": 1000.0, "liberation": "D+0", "chargebacks": 0},
            {"amount": 2000.0, "liberation": "D+0", "chargebacks": 1}
        ],
        "payment_method": "checkout_pro"
    }
    # D+0 fee: 0.05. CB penalty: 0.025
    # Tx1: 1000 - 50 = 950.00
    # Tx2: 2000 - 100 - 50 = 1850.00
    # Total: 2800.00
    result = execute_action("reconcile_settlement", payload, {})
    assert result["result"]["net_settlement"] == "2800.00"

def test_handle_webhook_integration():
    """Verify webhook routing logic."""
    payload = {"transaction_amount": 100.0}
    response = handle_webhook("payment.created", payload, {})
    assert response["handled"] is True
    assert response["event_type"] == "payment.created"
    assert "action_result" in response
    
    invalid_response = handle_webhook("unknown.event", {}, {})
    assert invalid_response["handled"] is False

def test_boundary_and_invalid_values():
    """Test resilience against zero values and invalid inputs."""
    # Zero amount
    res = execute_action("simulate_fee_liberation", {"transaction_amount": 0}, {})
    assert res["result"]["net_amount"] == "0.00"
    
    # Invalid split percentages
    with pytest.raises(ValueError, match="Split percentages must sum to 100"):
        execute_action("simulate_fee_liberation", {
            "transaction_amount": 100, 
            "split_recipients": [{"id": "a", "percentage": 10}]
        }, {})
        
    # Unsupported action
    with pytest.raises(ValueError, match="Unsupported action"):
        execute_action("delete_all_data", {}, {})
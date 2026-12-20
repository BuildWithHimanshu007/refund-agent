from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
import mongomock
from pymongo.errors import ServerSelectionTimeoutError
from refund_agent import tools, adk_tools

@pytest.fixture
def db(monkeypatch):
    db = mongomock.MongoClient(tz_aware=True).db
    monkeypatch.setattr(tools, "db", db)
    db.customers.insert_one({"_id": "C1", "name": "Example"})
    db.orders.insert_one({"_id": "O1", "customer_id": "C1", "category": "books"})
    db.payments.insert_one({"_id": "P1", "order_id": "O1", "status": "completed", "amount": 25})
    db.shipments.insert_one({"_id": "S1", "order_id": "O1", "status": "delivered", "delivered_at": datetime.now(timezone.utc)-timedelta(days=2)})
    db.refund_policies.insert_one({"category": "books", "return_window_days": 30})
    return db

@pytest.mark.parametrize("value", ["", "  ", {"$ne": None}, None, 123, "a"*201])
def test_invalid_input(db, value):
    assert tools.get_order_details(value, "C1")["status"] == "error"

@pytest.mark.parametrize("name", ["get_order_details", "get_payment_details", "get_shipment_details"])
def test_ownership(db, name):
    assert getattr(tools, name)("O1", "OTHER")["status"] == "error"

@pytest.mark.parametrize("collection", ["orders", "payments", "shipments", "refund_policies"])
def test_missing_data_fails_closed(db, collection):
    db[collection].delete_many({})
    assert not tools.check_refund_eligibility("O1", "C1").get("eligible", False)

@pytest.mark.parametrize("date", [None, "bad", datetime.now(timezone.utc)+timedelta(days=1), datetime.now(timezone.utc)-timedelta(days=31)])
def test_bad_delivery(db, date):
    db.shipments.update_one({}, {"$set": {"delivered_at": date}})
    assert not tools.check_refund_eligibility("O1", "C1").get("eligible", False)

@pytest.mark.parametrize("window", [None, "30", -1, True, 5000])
def test_bad_policy(db, window):
    db.refund_policies.update_one({}, {"$set": {"return_window_days": window}})
    assert tools.check_refund_eligibility("O1", "C1")["status"] == "error"

@pytest.mark.parametrize("amount", [None, -1, 0, True, float("nan"), float("inf")])
def test_bad_amount(db, amount):
    db.payments.update_one({}, {"$set": {"amount": amount}})
    assert tools.check_refund_eligibility("O1", "C1")["status"] == "error"

def test_outage_is_redacted(monkeypatch):
    db=Mock()
    db.orders.find_one.side_effect=ServerSelectionTimeoutError("secret connection details")
    monkeypatch.setattr(tools, "db", db)
    result=tools.get_order_details("O1", "C1")
    assert result["status"] == "error"
    assert "secret" not in str(result)

def test_success_and_duplicate(db):
    assert tools.check_refund_eligibility("O1", "C1")["eligible"]
    result=tools.create_refund_request("O1", "C1")
    assert result["status"] == "success"
    assert tools.create_refund_request("O1", "C1")["status"] == "error"
    assert db.refund_requests.count_documents({}) == 1
    assert tools.get_refund_status(result["refund_id"], "OTHER")["status"] == "error"

def test_atomic_duplicate_guard(db, monkeypatch):
    monkeypatch.setattr(tools,"check_refund_eligibility",lambda *a: {"status":"success","eligible":True,"refund_amount":25})
    assert tools.create_refund_request("O1","C1")["status"] == "success"
    assert tools.create_refund_request("O1","C1")["status"] == "error"
    assert db.refund_requests.count_documents({}) == 1

def test_auth_confirmation(db):
    ctx=SimpleNamespace(state={})
    assert adk_tools.get_customer(ctx)["status"] == "error"
    ctx.state["authenticated_customer_id"]="C1"
    assert adk_tools.create_refund_request("O1",ctx)["status"] == "error"
    ctx.state["confirmed_refund"]={"order_id":"O1","customer_id":"OTHER"}
    assert adk_tools.create_refund_request("O1",ctx)["status"] == "error"
    ctx.state["confirmed_refund"]={"order_id":"O1","customer_id":"C1"}
    assert adk_tools.create_refund_request("O1",ctx)["status"] == "success"
    assert ctx.state["confirmed_refund"] is None

def test_adk_schemas():
    from google.adk.tools import FunctionTool
    from refund_agent.agent import root_agent
    assert len(root_agent.tools) == 7
    for func in root_agent.tools:
        declaration=FunctionTool(func)._get_declaration()
        assert "customer_id" not in str(declaration.parameters)
        assert "tool_context" not in str(declaration.parameters)

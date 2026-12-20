
from datetime import datetime, timezone, timedelta
import math
import inspect
from functools import wraps
from pymongo.errors import PyMongoError, DuplicateKeyError
from uuid import uuid4

from .database.connection import db


def guarded(func):
    @wraps(func)
    def call(*args, **kwargs):
        values = inspect.signature(func).bind(*args, **kwargs).arguments
        for key, value in values.items():
            if not isinstance(value, str) or not value.strip() or len(value) > 200:
                return {"status": "error", "message": "Invalid lookup input."}
        try:
            return func(*args, **kwargs)
        except DuplicateKeyError:
            return {"status": "error", "message": "A refund request already exists."}
        except (PyMongoError, ValueError, TypeError, KeyError):
            return {"status": "error", "message": "Data unavailable or invalid. Please try again later."}
    return call

# ---------------------------------------
# 1. GET CUSTOMER
# ---------------------------------------


@guarded
def get_customer(customer_id: str) -> dict:
    """Retrieve only the authenticated customer's profile."""
    customer = db.customers.find_one({"_id": customer_id})
    if not customer:
        return {"status": "error", "message": "Customer not found."}
    return {"status": "success", "customer": {
        "customer_id": str(customer["_id"]), "name": customer.get("name")}}


# ---------------------------------------
# 2. GET ORDER DETAILS
# ---------------------------------------

@guarded
def get_order_details(order_id: str, customer_id: str) -> dict:
    """Retrieve an order only if it belongs to the given customer.

    Args:
        order_id: The unique order ID.
        customer_id: The authenticated customer's ID.
    """
    order = db.orders.find_one({
        "_id": order_id,
        "customer_id": customer_id
    })

    if not order:
        return {
            "status": "error",
            "message": "Order not found or does not belong to this customer."
        }

    return {
        "status": "success",
        "order": {
            "order_id": order["_id"],
            "customer_id": order.get("customer_id"),
            "product_name": order.get("product_name"),
            "category": order.get("category"),
            "total_amount": order.get("total_amount"),
            "status": order.get("status", order.get("order_status"))
        }
    }


# ---------------------------------------
# 3. GET PAYMENT DETAILS
# ---------------------------------------

@guarded
def get_payment_details(order_id: str, customer_id: str) -> dict:
    """Retrieve payment information associated with an order.

    Args:
        order_id: The unique order ID.
    """
    if not db.orders.find_one({"_id": order_id, "customer_id": customer_id}):
        return {"status": "error", "message": "Order not found."}

    payment = db.payments.find_one({"order_id": order_id})

    if not payment:
        return {"status": "error", "message": "Payment not found."}

    return {
        "status": "success",
        "payment": {
            "payment_id": payment["_id"],
            "order_id": payment.get("order_id"),
            "amount": payment.get("amount"),
            "status": payment.get("status", payment.get("payment_status")),
            "payment_method": payment.get("payment_method")
        }
    }


# ---------------------------------------
# 4. GET SHIPMENT DETAILS
# ---------------------------------------

@guarded
def get_shipment_details(order_id: str, customer_id: str) -> dict:
    """Retrieve shipment and delivery information for an order.

    Args:
        order_id: The unique order ID.
    """
    if not db.orders.find_one({"_id": order_id, "customer_id": customer_id}):
        return {"status": "error", "message": "Order not found."}

    shipment = db.shipments.find_one({"order_id": order_id})

    if not shipment:
        return {"status": "error", "message": "Shipment not found."}

    delivered_at = shipment.get("delivered_at", shipment.get("delivery_date"))
    if isinstance(delivered_at, str):
        try:
            delivered_at = datetime.fromisoformat(delivered_at)
        except ValueError:
            delivered_at = None

    return {
        "status": "success",
        "shipment": {
            "shipment_id": shipment["_id"],
            "order_id": shipment.get("order_id"),
            "status": shipment.get("status", shipment.get("shipment_status")),
            "delivered_at": (
                delivered_at.isoformat()
                if isinstance(delivered_at, datetime)
                else delivered_at
            )
        }
    }


# ---------------------------------------
# 5. CHECK REFUND ELIGIBILITY
# ---------------------------------------

@guarded
def check_refund_eligibility(
    order_id: str,
    customer_id: str
) -> dict:
    """Check refund eligibility using order, payment, shipment and policy data.

    The tool checks ownership, payment status, delivery status,
    return-window limits and existing refund requests.

    Args:
        order_id: The order the customer wants to refund.
        customer_id: The customer's ID.
    """

    # Step 1: Verify order ownership
    order = db.orders.find_one({
        "_id": order_id,
        "customer_id": customer_id
    })

    if not order:
        return {
            "status": "success",
            "eligible": False,
            "reason": "Order not found or does not belong to this customer."
        }

    # Step 2: Check payment
    payment = db.payments.find_one({"order_id": order_id})

    payment_status = payment.get("status", payment.get("payment_status")) if payment else None
    if not payment or payment_status != "completed":
        return {
            "status": "success",
            "eligible": False,
            "reason": "A completed payment was not found."
        }

    # Step 3: Check shipment
    shipment = db.shipments.find_one({"order_id": order_id})

    shipment_status = shipment.get("status", shipment.get("shipment_status")) if shipment else None
    if not shipment or shipment_status != "delivered":
        return {
            "status": "success",
            "eligible": False,
            "reason": "The order has not been delivered."
        }

    delivered_at = shipment.get("delivered_at", shipment.get("delivery_date"))
    if isinstance(delivered_at, str):
        try:
            delivered_at = datetime.fromisoformat(delivered_at)
        except ValueError:
            delivered_at = None

    if not isinstance(delivered_at, datetime):
        return {
            "status": "error",
            "message": "Delivery date is missing or invalid."
        }

    # Step 4: Find refund policy
    policy = db.refund_policies.find_one({
        "category": order.get("category")
    })

    if not policy:
        return {
            "status": "success",
            "eligible": False,
            "reason": "No refund policy found for this category."
        }

    # Step 5: Calculate return window
    now = datetime.now(timezone.utc)

    if delivered_at.tzinfo is None:
        delivered_at = delivered_at.replace(tzinfo=timezone.utc)

    days_since_delivery = (now - delivered_at).days
    return_window = policy.get("return_window_days", 0)

    if isinstance(return_window, bool) or not isinstance(return_window, int) or not 0 <= return_window <= 3650:
        return {"status": "error", "message": "Invalid refund policy."}
    amount = payment.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount <= 0:
        return {"status": "error", "message": "Invalid payment amount."}
    if delivered_at > now:
        return {"status": "error", "message": "Delivery date is in the future."}
    if now > delivered_at + timedelta(days=return_window):
        return {
            "status": "success",
            "eligible": False,
            "reason": "The refund window has expired.",
            "days_since_delivery": days_since_delivery,
            "return_window_days": return_window
        }

    # Step 6: Prevent duplicate active refund requests
    existing_refund = db.refund_requests.find_one({
        "order_id": order_id,
        "customer_id": customer_id,
        "$or": [
            {"status": {"$in": ["pending", "processing", "approved", "completed", "refunded"]}},
            {"refund_status": {"$in": ["pending", "processing", "approved", "completed", "refunded"]}}
        ]
    })

    if existing_refund:
        return {
            "status": "success",
            "eligible": False,
            "reason": "A refund request already exists.",
            "refund_id": existing_refund["_id"]
        }

    return {
        "status": "success",
        "eligible": True,
        "reason": "Order satisfies the refund policy.",
        "refund_amount": payment.get("amount"),
        "days_since_delivery": days_since_delivery,
        "return_window_days": return_window
    }


# ---------------------------------------
# 6. CREATE REFUND REQUEST
# ---------------------------------------

@guarded
def create_refund_request(
    order_id: str,
    customer_id: str
) -> dict:
    """Create a refund request after rechecking eligibility.

    This creates a refund request only. It does not transfer money.

    Args:
        order_id: The order for which a refund is requested.
        customer_id: The customer's ID.
    """

    # Always recheck eligibility before writing to the database.
    eligibility = check_refund_eligibility(order_id, customer_id)

    if eligibility.get("status") != "success":
        return eligibility

    if not eligibility.get("eligible"):
        return {
            "status": "error",
            "message": eligibility.get("reason")
        }

    refund_id = "REF" + uuid4().hex[:8].upper()

    refund_document = {
        "_id": refund_id,
        "order_id": order_id,
        "customer_id": customer_id,
        "refund_amount": eligibility["refund_amount"],
        "status": "pending",
        "reason": "Customer requested refund",
        "created_at": datetime.now(timezone.utc)
    }

    # Conservative policy: at most one request per order, including rejected requests.
    # The database index, rather than a read-then-write check, prevents concurrent duplicates.
    db.refund_requests.create_index("order_id", unique=True)
    db.refund_requests.insert_one(refund_document)

    return {
        "status": "success",
        "message": "Refund request created successfully.",
        "refund_id": refund_id,
        "order_id": order_id,
        "refund_amount": eligibility["refund_amount"],
        "status_of_request": "pending"
    }


# ---------------------------------------
# 7. GET REFUND STATUS
# ---------------------------------------

@guarded
def get_refund_status(
    refund_id: str,
    customer_id: str
) -> dict:
    """Retrieve a refund request belonging to the given customer.

    Args:
        refund_id: The unique refund request ID.
        customer_id: The customer's ID.
    """

    refund = db.refund_requests.find_one({
        "_id": refund_id,
        "customer_id": customer_id
    })

    if not refund:
        return {
            "status": "error",
            "message": "Refund request not found."
        }

    return {
        "status": "success",
        "refund": {
            "refund_id": refund["_id"],
            "order_id": refund.get("order_id"),
            "refund_amount": refund.get("refund_amount"),
            "status": refund.get("status", refund.get("refund_status")),
            "created_at": (
                refund["created_at"].isoformat()
                if isinstance(refund.get("created_at"), datetime)
                else refund.get("created_at")
            )
        }
    }

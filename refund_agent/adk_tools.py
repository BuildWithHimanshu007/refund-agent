"""ADK boundary: identity and confirmation come only from trusted host state."""
from google.adk.tools import ToolContext
from . import tools


def _call(name, context, **kwargs):
    identity = context.state.get("authenticated_customer_id")
    if not isinstance(identity, str) or not identity.strip():
        return {"status": "error", "message": "Sign in before accessing customer data."}
    return getattr(tools, name)(customer_id=identity, **kwargs)


def get_customer(tool_context: ToolContext) -> dict:
    """Get the authenticated customer's profile."""
    return _call("get_customer", tool_context)


def get_order_details(order_id: str, tool_context: ToolContext) -> dict:
    """Get an order owned by the authenticated customer."""
    return _call("get_order_details", tool_context, order_id=order_id)


def get_payment_details(order_id: str, tool_context: ToolContext) -> dict:
    """Get payment details for an owned order."""
    return _call("get_payment_details", tool_context, order_id=order_id)


def get_shipment_details(order_id: str, tool_context: ToolContext) -> dict:
    """Get shipment details for an owned order."""
    return _call("get_shipment_details", tool_context, order_id=order_id)


def check_refund_eligibility(order_id: str, tool_context: ToolContext) -> dict:
    """Check policy eligibility for an owned order."""
    return _call("check_refund_eligibility", tool_context, order_id=order_id)


def create_refund_request(order_id: str, tool_context: ToolContext) -> dict:
    """Create a request only after the host records explicit confirmation for this order."""
    identity = tool_context.state.get("authenticated_customer_id")
    confirmation = tool_context.state.get("confirmed_refund")
    if not identity or confirmation != {"order_id": order_id, "customer_id": identity}:
        return {"status": "error", "message": "Explicit customer confirmation is required."}
    tool_context.state["confirmed_refund"] = None
    return _call("create_refund_request", tool_context, order_id=order_id)


def get_refund_status(refund_id: str, tool_context: ToolContext) -> dict:
    """Get the status of an owned refund request."""
    return _call("get_refund_status", tool_context, refund_id=refund_id)

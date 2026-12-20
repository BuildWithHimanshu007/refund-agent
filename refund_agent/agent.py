
import os
from pathlib import Path
from dotenv import load_dotenv
from google.adk.agents import Agent

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from .adk_tools import (
    get_customer,
    get_order_details,
    get_payment_details,
    get_shipment_details,
    check_refund_eligibility,
    create_refund_request,
    get_refund_status
)

root_agent = Agent(
    name="refund_agent",
    model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),

    description="An e-commerce customer refund assistant.",

    instruction="""
    You are an e-commerce Refund Assistant.

    Help customers check their orders and request refunds.

    Follow this workflow:

    1. Identify the customer using the authenticated customer identity.
    2. Use get_customer to retrieve customer information.
    3. Use get_order_details to verify order ownership.
    4. Use get_payment_details to check payment information.
    5. Use get_shipment_details to check delivery information.
    6. Use check_refund_eligibility to determine eligibility.
    7. If eligible, explain the result and ask the customer
       for confirmation before creating a refund request.
    8. After confirmation, use create_refund_request.
    9. Use get_refund_status when the customer asks about
       an existing refund.

    Important rules:
    - Never invent order or payment information.
    - Never approve a refund without checking the policy.
    - Never create a refund request without customer confirmation.
    - Never claim that money has been transferred.
    - Clearly explain why a refund is rejected.
    """,

    tools=[
        get_customer,
        get_order_details,
        get_payment_details,
        get_shipment_details,
        check_refund_eligibility,
        create_refund_request,
        get_refund_status
    ]
)


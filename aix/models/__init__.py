"""Load every mapping on one SQLAlchemy registry for the application and Alembic."""

from ..db import Base
from .identity import LoginSession, Membership, Organization, OrganizationInvitation, User
from .catalog import MarketIntake, PilotIntake, Product, Supplier, SupplierEvidence
from .trade import Contract, Dispute, Order, Payment, PaymentReceipt, ProcurementBudget, Quote, RFQ, Refund
from .fulfillment import Provision, Reservation, Resource, SLAEvent, Usage
from .records import Attachment, AuditLog, ExceptionFollowup, InboxRead, MAX_BYTES, REF_PREFIX, RFQMessage

__all__ = (
    "Base", "Attachment", "AuditLog", "Contract", "Dispute", "ExceptionFollowup", "InboxRead", "LoginSession", "MAX_BYTES",
    "MarketIntake", "Membership", "Order", "Organization", "OrganizationInvitation", "Payment", "PaymentReceipt",
    "PilotIntake", "ProcurementBudget", "Product", "Provision", "Quote", "REF_PREFIX", "RFQ",
    "RFQMessage", "Refund", "Reservation", "Resource", "SLAEvent", "Supplier", "SupplierEvidence",
    "Usage", "User",
)

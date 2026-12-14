"""Canonical platform constants: roles, permissions, statuses, state machines.

This module is the single source of truth shared by the API, agents, seed data
and tests. Do not duplicate these string literals elsewhere.
"""
from __future__ import annotations

# --------------------------------------------------------------------------- #
# Roles & permissions
# --------------------------------------------------------------------------- #
ROLE_FARMER = "farmer"
ROLE_COOPERATIVE_MANAGER = "cooperative_manager"
ROLE_BUYER = "buyer"
ROLE_WHOLESALER = "wholesaler"
ROLE_RETAILER = "retailer"
ROLE_RESTAURANT = "restaurant"
ROLE_TRANSPORTER = "transporter"
ROLE_STORAGE_PROVIDER = "storage_provider"
ROLE_ADMIN = "admin"
ROLE_SUPPORT = "support_officer"

ALL_ROLES = [
    ROLE_FARMER,
    ROLE_COOPERATIVE_MANAGER,
    ROLE_BUYER,
    ROLE_WHOLESALER,
    ROLE_RETAILER,
    ROLE_RESTAURANT,
    ROLE_TRANSPORTER,
    ROLE_STORAGE_PROVIDER,
    ROLE_ADMIN,
    ROLE_SUPPORT,
]

SELLER_ROLES = [ROLE_FARMER, ROLE_COOPERATIVE_MANAGER]
BUYER_ROLES = [ROLE_BUYER, ROLE_WHOLESALER, ROLE_RETAILER, ROLE_RESTAURANT, ROLE_COOPERATIVE_MANAGER]
STAFF_ROLES = [ROLE_ADMIN, ROLE_SUPPORT]

# permission codes: <domain>:<action>
PERMISSIONS: dict[str, str] = {
    "listing:create": "Create produce listings",
    "listing:read": "Read produce listings",
    "listing:update": "Update own produce listings",
    "listing:moderate": "Moderate / approve any listing",
    "listing:delete": "Delete own produce listings",
    "demand:create": "Create buyer demand requests",
    "demand:read": "Read demand requests",
    "demand:update": "Update own demand requests",
    "demand:read_all": "Read all demand requests across buyers",
    "match:read": "View matching results",
    "match:run": "Trigger matching runs",
    "quote:create": "Create quotations",
    "quote:respond": "Accept, reject or counter quotations",
    "order:create": "Create orders",
    "order:read": "Read own orders",
    "order:read_all": "Read every order on the platform",
    "order:update": "Advance order state",
    "order:cancel": "Cancel orders",
    "payment:initiate": "Initiate payments",
    "payment:verify": "Verify payments / process webhooks",
    "payment:refund": "Refund payments",
    "logistics:manage": "Register vehicles and availability",
    "logistics:assign": "Assign transport to orders",
    "logistics:read": "View logistics records",
    "delivery:update": "Advance delivery state / proof of delivery",
    "storage:manage": "Manage storage provider profile and capacity",
    "market:read": "Read market price intelligence",
    "market:write": "Record market price observations",
    "forecast:read": "Read forecasts",
    "forecast:run": "Run forecast pipelines",
    "ai:run": "Start AI orchestration tasks",
    "ai:read": "Read AI task and agent executions",
    "ai:approve": "Approve / reject / modify AI proposals",
    "ai:observe": "Read the AI command centre across all users",
    "risk:read": "Read risk alerts",
    "risk:review": "Review and dismiss risk alerts",
    "admin:users": "Manage users, roles and suspensions",
    "admin:verify": "Verify farmers, buyers, transporters",
    "admin:moderate": "Moderate listings and content",
    "admin:disputes": "Resolve disputes and support tickets",
    "admin:config": "Edit platform configuration",
    "admin:audit": "Read audit logs",
    "analytics:read": "Read impact analytics",
    "analytics:write": "Record impact records",
    "notification:read": "Read own notifications",
}

_COMMON = ["listing:read", "demand:read", "match:read", "order:read", "market:read", "forecast:read", "notification:read", "ai:run", "ai:read", "ai:approve"]

ROLE_PERMISSIONS: dict[str, list[str]] = {
    ROLE_FARMER: _COMMON + [
        "listing:create", "listing:update", "listing:delete", "quote:create", "quote:respond",
        "order:create", "order:update", "order:cancel", "payment:initiate", "ai:approve",
        "match:run",
    ],
    ROLE_COOPERATIVE_MANAGER: _COMMON + [
        "listing:create", "listing:update", "listing:moderate", "demand:create", "demand:update",
        "demand:read_all", "quote:create", "quote:respond", "order:create", "order:read_all",
        "order:update", "payment:initiate", "match:run", "analytics:read", "logistics:read",
    ],
    ROLE_BUYER: _COMMON + [
        "demand:create", "demand:update", "quote:create", "quote:respond", "order:create",
        "order:update", "order:cancel", "payment:initiate", "match:run",
    ],
    ROLE_WHOLESALER: _COMMON + [
        "demand:create", "demand:update", "demand:read_all", "quote:create", "quote:respond",
        "order:create", "order:update", "order:cancel", "payment:initiate", "match:run",
    ],
    ROLE_RETAILER: ["listing:read", "demand:read", "match:read", "order:read", "market:read", "notification:read", "ai:run", "ai:read", "ai:approve", "demand:create", "demand:update", "quote:create", "quote:respond", "order:create", "order:update", "payment:initiate", "match:run"],
    ROLE_RESTAURANT: ["listing:read", "demand:read", "match:read", "order:read", "market:read", "notification:read", "ai:run", "ai:read", "ai:approve", "demand:create", "demand:update", "quote:create", "quote:respond", "order:create", "order:update", "payment:initiate", "match:run"],
    ROLE_TRANSPORTER: ["logistics:manage", "logistics:read", "delivery:update", "order:read", "notification:read", "market:read"],
    ROLE_STORAGE_PROVIDER: ["storage:manage", "order:read", "notification:read", "market:read"],
    ROLE_ADMIN: sorted(PERMISSIONS.keys()),
    ROLE_SUPPORT: [
        "listing:read", "listing:moderate", "demand:read", "demand:read_all", "match:read", "order:read",
        "order:read_all", "payment:verify", "logistics:read", "market:read", "forecast:read", "risk:read",
        "risk:review", "admin:disputes", "admin:moderate", "analytics:read", "notification:read",
        "ai:read", "ai:observe", "admin:audit", "ai:approve",
    ],
}

# --------------------------------------------------------------------------- #
# Listing lifecycle
# --------------------------------------------------------------------------- #
LISTING_DRAFT = "draft"
LISTING_PENDING = "pending_review"
LISTING_ACTIVE = "active"
LISTING_PARTIALLY_RESERVED = "partially_reserved"
LISTING_RESERVED = "reserved"
LISTING_SOLD = "sold"
LISTING_EXPIRED = "expired"
LISTING_REJECTED = "rejected"
LISTING_STATUSES = [
    LISTING_DRAFT, LISTING_PENDING, LISTING_ACTIVE, LISTING_PARTIALLY_RESERVED,
    LISTING_RESERVED, LISTING_SOLD, LISTING_EXPIRED, LISTING_REJECTED,
]
LISTING_SELLABLE = [LISTING_ACTIVE, LISTING_PARTIALLY_RESERVED]

DEMAND_OPEN = "open"
DEMAND_MATCHED = "matched"
DEMAND_FULFILLED = "fulfilled"
DEMAND_EXPIRED = "expired"
DEMAND_CANCELLED = "cancelled"
DEMAND_STATUSES = [DEMAND_OPEN, DEMAND_MATCHED, DEMAND_FULFILLED, DEMAND_EXPIRED, DEMAND_CANCELLED]

MATCH_PROPOSED = "proposed"
MATCH_ACCEPTED = "accepted"
MATCH_REJECTED = "rejected"
MATCH_EXPIRED = "expired"

QUOTE_DRAFT = "draft"
QUOTE_SENT = "sent"
QUOTE_COUNTERED = "countered"
QUOTE_ACCEPTED = "accepted"
QUOTE_REJECTED = "rejected"
QUOTE_EXPIRED = "expired"
QUOTE_STATUSES = [QUOTE_DRAFT, QUOTE_SENT, QUOTE_COUNTERED, QUOTE_ACCEPTED, QUOTE_REJECTED, QUOTE_EXPIRED]

# Order lifecycle (spec section 12) + legal transitions
ORDER_DRAFT = "draft"
ORDER_AWAITING_APPROVAL = "awaiting_approval"
ORDER_QUOTED = "quoted"
ORDER_ACCEPTED = "accepted"
ORDER_RESERVED = "reserved"
ORDER_AWAITING_PAYMENT = "awaiting_payment"
ORDER_PAID = "paid"
ORDER_AWAITING_PICKUP = "awaiting_pickup"
ORDER_IN_TRANSIT = "in_transit"
ORDER_DELIVERED = "delivered"
ORDER_COMPLETED = "completed"
ORDER_DISPUTED = "disputed"
ORDER_CANCELLED = "cancelled"
ORDER_REFUNDED = "refunded"
ORDER_STATUSES = [
    ORDER_DRAFT, ORDER_AWAITING_APPROVAL, ORDER_QUOTED, ORDER_ACCEPTED, ORDER_RESERVED,
    ORDER_AWAITING_PAYMENT, ORDER_PAID, ORDER_AWAITING_PICKUP, ORDER_IN_TRANSIT,
    ORDER_DELIVERED, ORDER_COMPLETED, ORDER_DISPUTED, ORDER_CANCELLED, ORDER_REFUNDED,
]
ORDER_TRANSITIONS: dict[str, list[str]] = {
    ORDER_DRAFT: [ORDER_AWAITING_APPROVAL, ORDER_QUOTED, ORDER_CANCELLED],
    ORDER_AWAITING_APPROVAL: [ORDER_QUOTED, ORDER_ACCEPTED, ORDER_CANCELLED],
    ORDER_QUOTED: [ORDER_ACCEPTED, ORDER_CANCELLED],
    ORDER_ACCEPTED: [ORDER_RESERVED, ORDER_AWAITING_PAYMENT, ORDER_CANCELLED],
    ORDER_RESERVED: [ORDER_AWAITING_PAYMENT, ORDER_CANCELLED],
    ORDER_AWAITING_PAYMENT: [ORDER_PAID, ORDER_CANCELLED],
    ORDER_PAID: [ORDER_AWAITING_PICKUP, ORDER_REFUNDED, ORDER_DISPUTED],
    ORDER_AWAITING_PICKUP: [ORDER_IN_TRANSIT, ORDER_CANCELLED, ORDER_REFUNDED],
    ORDER_IN_TRANSIT: [ORDER_DELIVERED, ORDER_DISPUTED],
    ORDER_DELIVERED: [ORDER_COMPLETED, ORDER_DISPUTED],
    ORDER_COMPLETED: [ORDER_DISPUTED, ORDER_REFUNDED],
    ORDER_DISPUTED: [ORDER_COMPLETED, ORDER_REFUNDED, ORDER_CANCELLED],
    ORDER_CANCELLED: [],
    ORDER_REFUNDED: [],
}

PAYMENT_INITIATED = "initiated"
PAYMENT_PENDING = "pending"
PAYMENT_PAID = "paid"
PAYMENT_FAILED = "failed"
PAYMENT_REFUNDED = "refunded"
PAYMENT_STATUSES = [PAYMENT_INITIATED, PAYMENT_PENDING, PAYMENT_PAID, PAYMENT_FAILED, PAYMENT_REFUNDED]

DELIVERY_ASSIGNED = "assigned"
DELIVERY_EN_ROUTE = "en_route"
DELIVERY_PICKED_UP = "picked_up"
DELIVERY_IN_TRANSIT = "in_transit"
DELIVERY_DELIVERED = "delivered"
DELIVERY_FAILED = "failed"
DELIVERY_DISPUTED = "disputed"
DELIVERY_CANCELLED = "cancelled"
DELIVERY_STATUSES = [
    DELIVERY_ASSIGNED, DELIVERY_EN_ROUTE, DELIVERY_PICKED_UP, DELIVERY_IN_TRANSIT,
    DELIVERY_DELIVERED, DELIVERY_FAILED, DELIVERY_DISPUTED, DELIVERY_CANCELLED,
]

AI_PENDING = "pending"
AI_RUNNING = "running"
AI_AWAITING_APPROVAL = "awaiting_approval"
AI_APPROVED = "approved"
AI_REJECTED = "rejected"
AI_COMPLETED = "completed"
AI_FAILED = "failed"
AI_CANCELLED = "cancelled"
AI_PAUSED = "paused"
AI_STATUSES = [AI_PENDING, AI_RUNNING, AI_AWAITING_APPROVAL, AI_APPROVED, AI_REJECTED, AI_COMPLETED, AI_FAILED, AI_CANCELLED, AI_PAUSED]

APPROVAL_PENDING = "pending"
APPROVAL_APPROVED = "approved"
APPROVAL_REJECTED = "rejected"
APPROVAL_MODIFIED = "modified"
APPROVAL_ESCALATED = "escalated"
APPROVAL_PAUSED = "paused"
APPROVAL_STATUSES = [APPROVAL_PENDING, APPROVAL_APPROVED, APPROVAL_REJECTED, APPROVAL_MODIFIED, APPROVAL_ESCALATED, APPROVAL_PAUSED]

VERIFICATION_PENDING = "pending"
VERIFICATION_VERIFIED = "verified"
VERIFICATION_REJECTED = "rejected"
VERIFICATION_STATUSES = [VERIFICATION_PENDING, VERIFICATION_VERIFIED, VERIFICATION_REJECTED]

DISPUTE_OPEN = "open"
DISPUTE_UNDER_REVIEW = "under_review"
DISPUTE_RESOLVED = "resolved"
DISPUTE_REJECTED = "rejected"
DISPUTE_STATUSES = [DISPUTE_OPEN, DISPUTE_UNDER_REVIEW, DISPUTE_RESOLVED, DISPUTE_REJECTED]

ALERT_OPEN = "open"
ALERT_REVIEWED = "reviewed"
ALERT_DISMISSED = "dismissed"
ALERT_ESCALATED = "escalated"
ALERT_STATUSES = [ALERT_OPEN, ALERT_REVIEWED, ALERT_DISMISSED, ALERT_ESCALATED]

CONVERSATION_OPEN = "open"
CONVERSATION_HANDOVER = "human_handover"
CONVERSATION_CLOSED = "closed"

CHANNEL_WEB = "web"
CHANNEL_WHATSAPP = "whatsapp"
CHANNEL_VOICE = "voice"
CHANNEL_SMS = "sms"
CHANNEL_EMAIL = "email"
CHANNEL_PUSH = "push"
CHANNEL_IN_APP = "in_app"

QUALITY_GRADES = ["A", "B", "C", "D"]
GRADE_LABELS = {"A": "Premium", "B": "Good", "C": "Fair", "D": "Processing only"}

# Perishability defaults are *platform configuration*, not fabricated market data.
# Shelf life is in days at ambient Kwara conditions unless a cold-chain override applies.
DEFAULT_SHELF_LIFE_DAYS = {
    "tomato": 4,
    "pepper": 7,
    "onion": 21,
    "okra": 3,
    "leafy greens": 2,
    "maize": 90,
    "rice": 180,
    "yam": 45,
    "cassava": 3,
    "soybean": 120,
    "groundnut": 90,
    "plantain": 6,
    "banana": 6,
    "mango": 5,
    "cowpea": 120,
    "sorghum": 120,
    "sesame": 150,
    "ginger": 60,
}

PLATFORM_FEE_RATE = 0.015  # 1.5% coordination fee, recorded on every order
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
CURRENCY = "NGN"

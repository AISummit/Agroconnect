"""Canonical SQLAlchemy models for AGROCONNECT AI.

All tables for the platform live here so every module, agent, migration and
test shares one contract. Foreign keys are user ids for actors (auth boundary)
and profile ids for profile-owned records.

Money uses Numeric(14, 2, asdecimal=False) so Python values are floats but the
database still stores exact numeric values.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    Boolean, Column, Date, DateTime, Float, ForeignKey, Index, Integer, JSON,
    Numeric, String, Text, UniqueConstraint,
)

from app.core.db import Base


def new_id() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


MONEY = Numeric(14, 2, asdecimal=False)
QTY = Numeric(14, 3, asdecimal=False)


class TimestampMixin:
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


# --------------------------------------------------------------------------- #
# Identity, access, audit
# --------------------------------------------------------------------------- #
class User(Base, TimestampMixin):
    __tablename__ = "users"

    id = Column(String(36), primary_key=True, default=new_id)
    email = Column(String(255), unique=True, nullable=True, index=True)
    phone = Column(String(32), unique=True, nullable=True, index=True)
    password_hash = Column(String(255), nullable=False)
    full_name = Column(String(160), nullable=False)
    role = Column(String(40), nullable=False, default="farmer", index=True)
    is_active = Column(Boolean, nullable=False, default=True)
    is_verified = Column(Boolean, nullable=False, default=False)
    verification_status = Column(String(20), nullable=False, default="pending")
    verification_token_hash = Column(String(128), nullable=True)
    reset_token_hash = Column(String(128), nullable=True)
    reset_token_expires_at = Column(DateTime(timezone=True), nullable=True)
    mfa_enabled = Column(Boolean, nullable=False, default=False)
    mfa_secret = Column(String(64), nullable=True)
    locale = Column(String(12), nullable=False, default="en")
    state = Column(String(60), nullable=True)
    lga = Column(String(80), nullable=True)
    avatar_url = Column(String(512), nullable=True)
    last_login_at = Column(DateTime(timezone=True), nullable=True)
    suspended_at = Column(DateTime(timezone=True), nullable=True)
    suspension_reason = Column(Text, nullable=True)
    deleted_at = Column(DateTime(timezone=True), nullable=True)
    preferences = Column(JSON, nullable=False, default=dict)
    extra = Column(JSON, nullable=False, default=dict)

    __table_args__ = (Index("ix_users_role_active", "role", "is_active"),)


class RolePermission(Base):
    __tablename__ = "role_permissions"

    id = Column(String(36), primary_key=True, default=new_id)
    role = Column(String(40), nullable=False, index=True)
    permission = Column(String(80), nullable=False)
    description = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (UniqueConstraint("role", "permission", name="uq_role_permission"),)


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id = Column(String(36), primary_key=True, default=new_id)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(128), nullable=False, unique=True, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    rotated_from = Column(String(36), nullable=True)
    user_agent = Column(String(255), nullable=True)
    ip_address = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class OtpCode(Base):
    __tablename__ = "otp_codes"

    id = Column(String(36), primary_key=True, default=new_id)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    identifier = Column(String(255), nullable=False, index=True)
    purpose = Column(String(40), nullable=False)
    code_hash = Column(String(128), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    consumed_at = Column(DateTime(timezone=True), nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(String(36), primary_key=True, default=new_id)
    actor_id = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    actor_role = Column(String(40), nullable=True)
    action = Column(String(80), nullable=False, index=True)
    entity_type = Column(String(60), nullable=False, index=True)
    entity_id = Column(String(64), nullable=True, index=True)
    before = Column(JSON, nullable=True)
    after = Column(JSON, nullable=True)
    ip_address = Column(String(64), nullable=True)
    user_agent = Column(String(255), nullable=True)
    request_id = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


# --------------------------------------------------------------------------- #
# Agro domain: cooperatives, farmers, farms, crops, listings
# --------------------------------------------------------------------------- #
class Cooperative(Base, TimestampMixin):
    __tablename__ = "cooperatives"

    id = Column(String(36), primary_key=True, default=new_id)
    name = Column(String(160), nullable=False)
    code = Column(String(40), unique=True, nullable=False, index=True)
    state = Column(String(60), nullable=False)
    lga = Column(String(80), nullable=True)
    address = Column(String(255), nullable=True)
    contact_name = Column(String(160), nullable=True)
    contact_phone = Column(String(32), nullable=True)
    contact_email = Column(String(255), nullable=True)
    manager_id = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    member_count = Column(Integer, nullable=False, default=0)
    is_verified = Column(Boolean, nullable=False, default=False)
    notes = Column(Text, nullable=True)


class FarmerProfile(Base, TimestampMixin):
    __tablename__ = "farmer_profiles"

    id = Column(String(36), primary_key=True, default=new_id)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    cooperative_id = Column(String(36), ForeignKey("cooperatives.id", ondelete="SET NULL"), nullable=True, index=True)
    farm_size_ha = Column(Float, nullable=True)
    primary_crops = Column(JSON, nullable=False, default=list)
    years_experience = Column(Integer, nullable=True)
    verification_status = Column(String(20), nullable=False, default="pending", index=True)
    verified_by = Column(String(36), nullable=True)
    verified_at = Column(DateTime(timezone=True), nullable=True)
    reliability_score = Column(Float, nullable=False, default=0.8)
    rating = Column(Float, nullable=True)
    total_listings = Column(Integer, nullable=False, default=0)
    total_completed_orders = Column(Integer, nullable=False, default=0)
    total_volume_kg = Column(QTY, nullable=False, default=0)
    bank_name = Column(String(80), nullable=True)
    account_number = Column(String(32), nullable=True)
    notes = Column(Text, nullable=True)


class Farm(Base, TimestampMixin):
    __tablename__ = "farms"

    id = Column(String(36), primary_key=True, default=new_id)
    farmer_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(160), nullable=False)
    state = Column(String(60), nullable=False, index=True)
    lga = Column(String(80), nullable=True)
    ward = Column(String(80), nullable=True)
    address = Column(String(255), nullable=True)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    size_ha = Column(Float, nullable=True)
    soil_type = Column(String(60), nullable=True)
    irrigation_type = Column(String(60), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)

    __table_args__ = (Index("ix_farms_geo", "latitude", "longitude"),)


class Crop(Base, TimestampMixin):
    __tablename__ = "crops"

    id = Column(String(36), primary_key=True, default=new_id)
    name = Column(String(80), unique=True, nullable=False, index=True)
    category = Column(String(60), nullable=False)
    default_unit = Column(String(20), nullable=False, default="kg")
    default_shelf_life_days = Column(Integer, nullable=False, default=7)
    perishability_hours = Column(Integer, nullable=False, default=96)
    grade_scale = Column(JSON, nullable=False, default=list)
    season_months = Column(JSON, nullable=False, default=list)
    description = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)


class PlantingRecord(Base, TimestampMixin):
    __tablename__ = "planting_records"

    id = Column(String(36), primary_key=True, default=new_id)
    farm_id = Column(String(36), ForeignKey("farms.id", ondelete="CASCADE"), nullable=False, index=True)
    crop_id = Column(String(36), ForeignKey("crops.id", ondelete="RESTRICT"), nullable=False, index=True)
    season = Column(String(40), nullable=True)
    planted_on = Column(Date, nullable=True)
    expected_harvest_on = Column(Date, nullable=True, index=True)
    actual_harvest_on = Column(Date, nullable=True)
    area_ha = Column(Float, nullable=True)
    expected_yield_kg = Column(QTY, nullable=True)
    actual_yield_kg = Column(QTY, nullable=True)
    status = Column(String(30), nullable=False, default="planted")
    notes = Column(Text, nullable=True)


class ProduceListing(Base, TimestampMixin):
    __tablename__ = "produce_listings"

    id = Column(String(36), primary_key=True, default=new_id)
    reference = Column(String(24), unique=True, nullable=False, index=True)
    farmer_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    farm_id = Column(String(36), ForeignKey("farms.id", ondelete="SET NULL"), nullable=True)
    cooperative_id = Column(String(36), ForeignKey("cooperatives.id", ondelete="SET NULL"), nullable=True)
    crop_id = Column(String(36), ForeignKey("crops.id", ondelete="RESTRICT"), nullable=False, index=True)
    crop_name = Column(String(80), nullable=False, index=True)
    crop_variety = Column(String(80), nullable=True)
    quantity = Column(QTY, nullable=False)
    unit = Column(String(20), nullable=False, default="kg")
    quantity_kg = Column(QTY, nullable=False, default=0)
    quantity_reserved = Column(QTY, nullable=False, default=0)
    unit_price = Column(MONEY, nullable=True)
    currency = Column(String(8), nullable=False, default="NGN")
    quality_grade = Column(String(4), nullable=True)
    harvest_date = Column(Date, nullable=True)
    available_from = Column(Date, nullable=True)
    available_until = Column(Date, nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True, index=True)
    status = Column(String(24), nullable=False, default="draft", index=True)
    description = Column(Text, nullable=True)
    photos = Column(JSON, nullable=False, default=list)
    primary_photo_url = Column(String(512), nullable=True)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    state = Column(String(60), nullable=True, index=True)
    lga = Column(String(80), nullable=True)
    source_channel = Column(String(20), nullable=False, default="web")
    views = Column(Integer, nullable=False, default=0)
    moderation_note = Column(Text, nullable=True)
    risk_flags = Column(JSON, nullable=False, default=list)
    is_demo = Column(Boolean, nullable=False, default=False)
    sold_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_listings_search", "crop_id", "status", "state"),
        Index("ix_listings_geo", "latitude", "longitude"),
    )


class ProduceImage(Base):
    __tablename__ = "produce_images"

    id = Column(String(36), primary_key=True, default=new_id)
    listing_id = Column(String(36), ForeignKey("produce_listings.id", ondelete="CASCADE"), nullable=False, index=True)
    url = Column(String(512), nullable=False)
    content_type = Column(String(80), nullable=True)
    size_bytes = Column(Integer, nullable=True)
    uploaded_by = Column(String(36), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


# --------------------------------------------------------------------------- #
# Buyers & demand
# --------------------------------------------------------------------------- #
class BuyerProfile(Base, TimestampMixin):
    __tablename__ = "buyer_profiles"

    id = Column(String(36), primary_key=True, default=new_id)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    business_name = Column(String(160), nullable=False)
    business_type = Column(String(60), nullable=False, default="retailer")
    registration_number = Column(String(80), nullable=True)
    state = Column(String(60), nullable=False, default="Kwara")
    lga = Column(String(80), nullable=True)
    delivery_address = Column(String(255), nullable=True)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    verification_status = Column(String(20), nullable=False, default="pending", index=True)
    verified_by = Column(String(36), nullable=True)
    verified_at = Column(DateTime(timezone=True), nullable=True)
    reliability_score = Column(Float, nullable=False, default=0.8)
    credit_terms = Column(String(80), nullable=True)
    monthly_volume_kg = Column(QTY, nullable=True)


class DemandRequest(Base, TimestampMixin):
    __tablename__ = "demand_requests"

    id = Column(String(36), primary_key=True, default=new_id)
    reference = Column(String(24), unique=True, nullable=False, index=True)
    buyer_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    crop_id = Column(String(36), ForeignKey("crops.id", ondelete="RESTRICT"), nullable=False, index=True)
    crop_name = Column(String(80), nullable=False, index=True)
    crop_variety = Column(String(80), nullable=True)
    quantity = Column(QTY, nullable=False)
    unit = Column(String(20), nullable=False, default="kg")
    quantity_kg = Column(QTY, nullable=False, default=0)
    quantity_fulfilled_kg = Column(QTY, nullable=False, default=0)
    quality_grade_min = Column(String(4), nullable=True)
    max_unit_price = Column(MONEY, nullable=True)
    budget_min = Column(MONEY, nullable=True)
    budget_max = Column(MONEY, nullable=True)
    currency = Column(String(8), nullable=False, default="NGN")
    delivery_address = Column(String(255), nullable=True)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    state = Column(String(60), nullable=True, index=True)
    lga = Column(String(80), nullable=True)
    required_by = Column(Date, nullable=True)
    is_recurring = Column(Boolean, nullable=False, default=False)
    recurrence_rule = Column(String(80), nullable=True)
    status = Column(String(24), nullable=False, default="open", index=True)
    notes = Column(Text, nullable=True)
    is_demo = Column(Boolean, nullable=False, default=False)
    expires_at = Column(DateTime(timezone=True), nullable=True)


class Match(Base, TimestampMixin):
    __tablename__ = "matches"

    id = Column(String(36), primary_key=True, default=new_id)
    listing_id = Column(String(36), ForeignKey("produce_listings.id", ondelete="CASCADE"), nullable=False, index=True)
    demand_id = Column(String(36), ForeignKey("demand_requests.id", ondelete="CASCADE"), nullable=False, index=True)
    score = Column(Float, nullable=False, default=0)
    distance_km = Column(Float, nullable=True)
    breakdown = Column(JSON, nullable=False, default=dict)
    explanation = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="proposed", index=True)
    created_by = Column(String(40), nullable=False, default="agent")
    agent_task_id = Column(String(36), nullable=True)

    __table_args__ = (UniqueConstraint("listing_id", "demand_id", name="uq_match_listing_demand"),)


class Reservation(Base):
    __tablename__ = "reservations"

    id = Column(String(36), primary_key=True, default=new_id)
    listing_id = Column(String(36), ForeignKey("produce_listings.id", ondelete="CASCADE"), nullable=False, index=True)
    demand_id = Column(String(36), ForeignKey("demand_requests.id", ondelete="SET NULL"), nullable=True)
    order_id = Column(String(36), ForeignKey("orders.id", ondelete="SET NULL"), nullable=True, index=True)
    quantity = Column(QTY, nullable=False)
    quantity_kg = Column(QTY, nullable=False, default=0)
    status = Column(String(20), nullable=False, default="active", index=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    released_at = Column(DateTime(timezone=True), nullable=True)


class Quote(Base, TimestampMixin):
    __tablename__ = "quotes"

    id = Column(String(36), primary_key=True, default=new_id)
    reference = Column(String(24), unique=True, nullable=False, index=True)
    demand_id = Column(String(36), ForeignKey("demand_requests.id", ondelete="SET NULL"), nullable=True, index=True)
    listing_id = Column(String(36), ForeignKey("produce_listings.id", ondelete="SET NULL"), nullable=True, index=True)
    buyer_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    farmer_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    crop_id = Column(String(36), nullable=True)
    quantity = Column(QTY, nullable=False)
    unit = Column(String(20), nullable=False, default="kg")
    quantity_kg = Column(QTY, nullable=False, default=0)
    unit_price = Column(MONEY, nullable=False)
    total_amount = Column(MONEY, nullable=False)
    currency = Column(String(8), nullable=False, default="NGN")
    status = Column(String(20), nullable=False, default="draft", index=True)
    valid_until = Column(DateTime(timezone=True), nullable=True)
    terms = Column(Text, nullable=True)
    notes = Column(Text, nullable=True)
    parent_quote_id = Column(String(36), ForeignKey("quotes.id", ondelete="SET NULL"), nullable=True)
    created_by = Column(String(36), nullable=True)
    answered_at = Column(DateTime(timezone=True), nullable=True)


# --------------------------------------------------------------------------- #
# Orders, payments
# --------------------------------------------------------------------------- #
class Order(Base, TimestampMixin):
    __tablename__ = "orders"

    id = Column(String(36), primary_key=True, default=new_id)
    order_number = Column(String(32), unique=True, nullable=False, index=True)
    listing_id = Column(String(36), ForeignKey("produce_listings.id", ondelete="SET NULL"), nullable=True, index=True)
    demand_id = Column(String(36), ForeignKey("demand_requests.id", ondelete="SET NULL"), nullable=True)
    quote_id = Column(String(36), ForeignKey("quotes.id", ondelete="SET NULL"), nullable=True)
    buyer_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    farmer_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    crop_id = Column(String(36), nullable=True)
    crop_name = Column(String(80), nullable=False)
    quantity = Column(QTY, nullable=False)
    unit = Column(String(20), nullable=False, default="kg")
    quantity_kg = Column(QTY, nullable=False, default=0)
    unit_price = Column(MONEY, nullable=False, default=0)
    subtotal = Column(MONEY, nullable=False, default=0)
    logistics_fee = Column(MONEY, nullable=False, default=0)
    platform_fee = Column(MONEY, nullable=False, default=0)
    total_amount = Column(MONEY, nullable=False, default=0)
    currency = Column(String(8), nullable=False, default="NGN")
    status = Column(String(24), nullable=False, default="draft", index=True)
    payment_status = Column(String(20), nullable=False, default="unpaid")
    delivery_address = Column(String(255), nullable=True)
    delivery_latitude = Column(Float, nullable=True)
    delivery_longitude = Column(Float, nullable=True)
    required_by = Column(Date, nullable=True)
    idempotency_key = Column(String(80), unique=True, nullable=True)
    is_demo = Column(Boolean, nullable=False, default=False)
    approval_id = Column(String(36), nullable=True)
    reserved_at = Column(DateTime(timezone=True), nullable=True)
    paid_at = Column(DateTime(timezone=True), nullable=True)
    delivered_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)
    cancel_reason = Column(Text, nullable=True)
    meta = Column("metadata", JSON, nullable=False, default=dict)


class OrderItem(Base):
    __tablename__ = "order_items"

    id = Column(String(36), primary_key=True, default=new_id)
    order_id = Column(String(36), ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True)
    listing_id = Column(String(36), nullable=True)
    crop_id = Column(String(36), nullable=True)
    crop_name = Column(String(80), nullable=False)
    quantity = Column(QTY, nullable=False)
    unit = Column(String(20), nullable=False, default="kg")
    unit_price = Column(MONEY, nullable=False)
    line_total = Column(MONEY, nullable=False)
    quality_grade = Column(String(4), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class Payment(Base):
    __tablename__ = "payments"

    id = Column(String(36), primary_key=True, default=new_id)
    order_id = Column(String(36), ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True)
    provider = Column(String(30), nullable=False, default="demo")
    reference = Column(String(80), unique=True, nullable=False, index=True)
    provider_reference = Column(String(120), nullable=True, index=True)
    amount = Column(MONEY, nullable=False)
    currency = Column(String(8), nullable=False, default="NGN")
    status = Column(String(20), nullable=False, default="initiated", index=True)
    channel = Column(String(40), nullable=True)
    authorization_url = Column(String(512), nullable=True)
    idempotency_key = Column(String(120), unique=True, nullable=True)
    paid_at = Column(DateTime(timezone=True), nullable=True)
    failure_reason = Column(Text, nullable=True)
    raw = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class PaymentEvent(Base):
    __tablename__ = "payment_events"

    id = Column(String(36), primary_key=True, default=new_id)
    provider = Column(String(30), nullable=False)
    event_id = Column(String(160), unique=True, nullable=False, index=True)
    event_type = Column(String(80), nullable=False)
    order_id = Column(String(36), nullable=True, index=True)
    payload = Column(JSON, nullable=False, default=dict)
    signature_valid = Column(Boolean, nullable=False, default=False)
    processed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class Escrow(Base, TimestampMixin):
    """Buyer funds held for an order until delivery is confirmed.

    Lifecycle: pending -> held -> (released | disputed -> refunded) or refunded.
    Goods are held separately by the atomic inventory reservation on the order.
    """
    __tablename__ = "escrows"

    id = Column(String(36), primary_key=True, default=new_id)
    order_id = Column(String(36), ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    reference = Column(String(24), unique=True, nullable=False, index=True)
    payment_id = Column(String(36), ForeignKey("payments.id", ondelete="SET NULL"), nullable=True)
    buyer_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    farmer_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = Column(MONEY, nullable=False, default=0)
    currency = Column(String(8), nullable=False, default="NGN")
    status = Column(String(20), nullable=False, default="pending", index=True)
    held_at = Column(DateTime(timezone=True), nullable=True)
    release_due_at = Column(DateTime(timezone=True), nullable=True)
    released_at = Column(DateTime(timezone=True), nullable=True)
    released_by = Column(String(36), nullable=True)
    refunded_at = Column(DateTime(timezone=True), nullable=True)
    release_basis = Column(String(80), nullable=True)
    notes = Column(Text, nullable=True)


# --------------------------------------------------------------------------- #
# Logistics & storage
# --------------------------------------------------------------------------- #
class Transporter(Base, TimestampMixin):
    __tablename__ = "transporters"

    id = Column(String(36), primary_key=True, default=new_id)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    company_name = Column(String(160), nullable=False)
    state = Column(String(60), nullable=False, default="Kwara")
    lga = Column(String(80), nullable=True)
    verification_status = Column(String(20), nullable=False, default="pending")
    rating = Column(Float, nullable=True)
    completed_deliveries = Column(Integer, nullable=False, default=0)
    bank_name = Column(String(80), nullable=True)
    account_number = Column(String(32), nullable=True)


class Vehicle(Base, TimestampMixin):
    __tablename__ = "vehicles"

    id = Column(String(36), primary_key=True, default=new_id)
    transporter_id = Column(String(36), ForeignKey("transporters.id", ondelete="CASCADE"), nullable=False, index=True)
    plate_number = Column(String(24), unique=True, nullable=False)
    vehicle_type = Column(String(60), nullable=False, default="pickup")
    capacity_kg = Column(QTY, nullable=False)
    capacity_crates = Column(Integer, nullable=True)
    refrigerated = Column(Boolean, nullable=False, default=False)
    length_m = Column(Float, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)


class VehicleAvailability(Base):
    __tablename__ = "vehicle_availability"

    id = Column(String(36), primary_key=True, default=new_id)
    vehicle_id = Column(String(36), ForeignKey("vehicles.id", ondelete="CASCADE"), nullable=False, index=True)
    available_from = Column(DateTime(timezone=True), nullable=False)
    available_to = Column(DateTime(timezone=True), nullable=True)
    origin_state = Column(String(60), nullable=True)
    destination_states = Column(JSON, nullable=False, default=list)
    rate_per_km = Column(MONEY, nullable=True)
    rate_per_trip = Column(MONEY, nullable=True)
    status = Column(String(20), nullable=False, default="available", index=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class Delivery(Base, TimestampMixin):
    __tablename__ = "deliveries"

    id = Column(String(36), primary_key=True, default=new_id)
    order_id = Column(String(36), ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True)
    transporter_id = Column(String(36), ForeignKey("transporters.id", ondelete="SET NULL"), nullable=True, index=True)
    vehicle_id = Column(String(36), ForeignKey("vehicles.id", ondelete="SET NULL"), nullable=True)
    pickup_address = Column(String(255), nullable=True)
    pickup_latitude = Column(Float, nullable=True)
    pickup_longitude = Column(Float, nullable=True)
    dropoff_address = Column(String(255), nullable=True)
    dropoff_latitude = Column(Float, nullable=True)
    dropoff_longitude = Column(Float, nullable=True)
    distance_km = Column(Float, nullable=True)
    cost = Column(MONEY, nullable=True)
    currency = Column(String(8), nullable=False, default="NGN")
    cost_breakdown = Column(JSON, nullable=False, default=dict)
    status = Column(String(24), nullable=False, default="assigned", index=True)
    consolidation_group = Column(String(40), nullable=True, index=True)
    assigned_at = Column(DateTime(timezone=True), nullable=True)
    picked_up_at = Column(DateTime(timezone=True), nullable=True)
    delivered_at = Column(DateTime(timezone=True), nullable=True)
    eta = Column(DateTime(timezone=True), nullable=True)
    tracking = Column(JSON, nullable=False, default=list)
    proof_url = Column(String(512), nullable=True)
    proof_notes = Column(Text, nullable=True)
    signature_name = Column(String(160), nullable=True)


class StorageProvider(Base, TimestampMixin):
    __tablename__ = "storage_providers"

    id = Column(String(36), primary_key=True, default=new_id)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    name = Column(String(160), nullable=False)
    state = Column(String(60), nullable=False, default="Kwara")
    lga = Column(String(80), nullable=True)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    capacity_kg = Column(QTY, nullable=False, default=0)
    available_capacity_kg = Column(QTY, nullable=False, default=0)
    temperature_controlled = Column(Boolean, nullable=False, default=False)
    temperature_range = Column(String(40), nullable=True)
    price_per_kg_day = Column(MONEY, nullable=True)
    verified = Column(Boolean, nullable=False, default=False)


# --------------------------------------------------------------------------- #
# Market intelligence & forecasting
# --------------------------------------------------------------------------- #
class MarketPriceObservation(Base):
    __tablename__ = "market_price_observations"

    id = Column(String(36), primary_key=True, default=new_id)
    crop_id = Column(String(36), ForeignKey("crops.id", ondelete="CASCADE"), nullable=False, index=True)
    crop_name = Column(String(80), nullable=False, index=True)
    market_name = Column(String(120), nullable=False)
    state = Column(String(60), nullable=False, index=True)
    lga = Column(String(80), nullable=True)
    unit = Column(String(20), nullable=False, default="kg")
    price_per_unit = Column(MONEY, nullable=False)
    min_price = Column(MONEY, nullable=True)
    max_price = Column(MONEY, nullable=True)
    currency = Column(String(8), nullable=False, default="NGN")
    source = Column(String(120), nullable=False)
    source_url = Column(String(512), nullable=True)
    observed_at = Column(DateTime(timezone=True), nullable=False, index=True)
    collected_by = Column(String(36), nullable=True)
    confidence = Column(Float, nullable=False, default=0.6)
    is_demo = Column(Boolean, nullable=False, default=False)
    verified = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (Index("ix_market_crop_observed", "crop_id", "observed_at"),)


class Forecast(Base):
    __tablename__ = "forecasts"

    id = Column(String(36), primary_key=True, default=new_id)
    kind = Column(String(30), nullable=False, index=True)  # supply|demand|price|food_loss|surplus
    crop_id = Column(String(36), nullable=True, index=True)
    crop_name = Column(String(80), nullable=True)
    state = Column(String(60), nullable=True, index=True)
    horizon_days = Column(Integer, nullable=False, default=7)
    target_date = Column(Date, nullable=True)
    value = Column(Float, nullable=False)
    unit = Column(String(20), nullable=True)
    lower_bound = Column(Float, nullable=True)
    upper_bound = Column(Float, nullable=True)
    confidence = Column(Float, nullable=False, default=0.5)
    model_name = Column(String(80), nullable=False, default="rule_based")
    model_version = Column(String(40), nullable=False, default="1.0")
    metrics = Column(JSON, nullable=False, default=dict)
    features = Column(JSON, nullable=False, default=dict)
    generated_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    is_demo = Column(Boolean, nullable=False, default=False)
    notes = Column(Text, nullable=True)


class ModelRegistry(Base):
    __tablename__ = "model_registry"

    id = Column(String(36), primary_key=True, default=new_id)
    name = Column(String(80), nullable=False)
    version = Column(String(40), nullable=False)
    algorithm = Column(String(80), nullable=False)
    trained_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    metrics = Column(JSON, nullable=False, default=dict)
    artifact_path = Column(String(512), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    notes = Column(Text, nullable=True)

    __table_args__ = (UniqueConstraint("name", "version", name="uq_model_version"),)


# --------------------------------------------------------------------------- #
# Quality, risk
# --------------------------------------------------------------------------- #
class QualityAssessment(Base):
    __tablename__ = "quality_assessments"

    id = Column(String(36), primary_key=True, default=new_id)
    listing_id = Column(String(36), ForeignKey("produce_listings.id", ondelete="CASCADE"), nullable=False, index=True)
    image_url = Column(String(512), nullable=True)
    agent_execution_id = Column(String(36), nullable=True)
    grade_suggestion = Column(String(4), nullable=True)
    confidence = Column(Float, nullable=False, default=0.5)
    visible_indicators = Column(JSON, nullable=False, default=dict)
    damage_detected = Column(Boolean, nullable=False, default=False)
    damage_notes = Column(Text, nullable=True)
    shelf_life_estimate_days = Column(Float, nullable=True)
    method = Column(String(60), nullable=False, default="visual_estimate")
    assessed_by = Column(String(40), nullable=False, default="agent")
    is_demo = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class RiskAlert(Base):
    __tablename__ = "risk_alerts"

    id = Column(String(36), primary_key=True, default=new_id)
    entity_type = Column(String(40), nullable=False, index=True)
    entity_id = Column(String(64), nullable=False, index=True)
    risk_type = Column(String(60), nullable=False, index=True)
    score = Column(Float, nullable=False, default=0)
    level = Column(String(20), nullable=False, default="low")
    signals = Column(JSON, nullable=False, default=dict)
    recommendation = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="open", index=True)
    reviewed_by = Column(String(36), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    review_note = Column(Text, nullable=True)
    agent_execution_id = Column(String(36), nullable=True)
    is_demo = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


# --------------------------------------------------------------------------- #
# Notifications, conversations
# --------------------------------------------------------------------------- #
class Notification(Base):
    __tablename__ = "notifications"

    id = Column(String(36), primary_key=True, default=new_id)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    channel = Column(String(20), nullable=False, default="in_app")
    category = Column(String(40), nullable=False, default="general")
    template = Column(String(80), nullable=True)
    title = Column(String(200), nullable=False)
    body = Column(Text, nullable=False)
    payload = Column(JSON, nullable=False, default=dict)
    status = Column(String(20), nullable=False, default="queued", index=True)
    sent_at = Column(DateTime(timezone=True), nullable=True)
    read_at = Column(DateTime(timezone=True), nullable=True)
    retries = Column(Integer, nullable=False, default=0)
    error = Column(Text, nullable=True)
    dedupe_key = Column(String(160), unique=True, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class NotificationPreference(Base):
    __tablename__ = "notification_preferences"

    id = Column(String(36), primary_key=True, default=new_id)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    channel = Column(String(20), nullable=False)
    category = Column(String(40), nullable=False)
    enabled = Column(Boolean, nullable=False, default=True)

    __table_args__ = (UniqueConstraint("user_id", "channel", "category", name="uq_notification_pref"),)


class Conversation(Base):
    __tablename__ = "conversations"

    id = Column(String(36), primary_key=True, default=new_id)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    channel = Column(String(20), nullable=False, default="web", index=True)
    external_id = Column(String(120), nullable=True, index=True)
    external_thread_id = Column(String(160), nullable=True)
    language = Column(String(12), nullable=False, default="en")
    state = Column(JSON, nullable=False, default=dict)
    status = Column(String(24), nullable=False, default="open", index=True)
    handover_reason = Column(Text, nullable=True)
    last_message_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (UniqueConstraint("channel", "external_thread_id", name="uq_conversation_thread"),)


class Message(Base):
    __tablename__ = "messages"

    id = Column(String(36), primary_key=True, default=new_id)
    conversation_id = Column(String(36), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True)
    direction = Column(String(12), nullable=False, default="inbound")
    channel = Column(String(20), nullable=False, default="web")
    body = Column(Text, nullable=True)
    media_url = Column(String(512), nullable=True)
    media_type = Column(String(60), nullable=True)
    transcription = Column(Text, nullable=True)
    language = Column(String(12), nullable=True)
    intent = Column(String(60), nullable=True)
    payload = Column(JSON, nullable=False, default=dict)
    external_message_id = Column(String(160), unique=True, nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


# --------------------------------------------------------------------------- #
# AI orchestration & observability
# --------------------------------------------------------------------------- #
class AiTask(Base):
    __tablename__ = "ai_tasks"

    id = Column(String(36), primary_key=True, default=new_id)
    task_id = Column(String(40), unique=True, nullable=False, index=True)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    conversation_id = Column(String(36), ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True)
    intent = Column(String(60), nullable=False, default="general", index=True)
    channel = Column(String(20), nullable=False, default="web")
    status = Column(String(24), nullable=False, default="pending", index=True)
    request = Column(JSON, nullable=False, default=dict)
    plan = Column(JSON, nullable=False, default=dict)
    result = Column(JSON, nullable=False, default=dict)
    error = Column(Text, nullable=True)
    approval_required = Column(Boolean, nullable=False, default=False)
    approval_id = Column(String(36), nullable=True)
    tokens_in = Column(Integer, nullable=False, default=0)
    tokens_out = Column(Integer, nullable=False, default=0)
    cost_usd = Column(Float, nullable=False, default=0)
    duration_ms = Column(Integer, nullable=True)
    checkpoint = Column(JSON, nullable=False, default=dict)
    parent_task_id = Column(String(36), nullable=True)
    is_demo = Column(Boolean, nullable=False, default=False)
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class AgentExecution(Base):
    __tablename__ = "agent_executions"

    id = Column(String(36), primary_key=True, default=new_id)
    task_pk = Column(String(36), ForeignKey("ai_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    task_id = Column(String(40), nullable=False, index=True)
    agent_name = Column(String(60), nullable=False, index=True)
    step_index = Column(Integer, nullable=False, default=0)
    status = Column(String(20), nullable=False, default="running", index=True)
    input = Column(JSON, nullable=False, default=dict)
    output = Column(JSON, nullable=False, default=dict)
    tool_calls = Column(JSON, nullable=False, default=list)
    duration_ms = Column(Integer, nullable=True)
    retries = Column(Integer, nullable=False, default=0)
    error = Column(Text, nullable=True)
    tokens_in = Column(Integer, nullable=False, default=0)
    tokens_out = Column(Integer, nullable=False, default=0)
    cost_usd = Column(Float, nullable=False, default=0)
    started_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class ToolInvocation(Base):
    __tablename__ = "tool_invocations"

    id = Column(String(36), primary_key=True, default=new_id)
    agent_execution_id = Column(String(36), ForeignKey("agent_executions.id", ondelete="CASCADE"), nullable=False, index=True)
    tool_name = Column(String(80), nullable=False, index=True)
    arguments = Column(JSON, nullable=False, default=dict)
    result = Column(JSON, nullable=False, default=dict)
    status = Column(String(20), nullable=False, default="success")
    duration_ms = Column(Integer, nullable=True)
    error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class HumanApproval(Base):
    __tablename__ = "human_approvals"

    id = Column(String(36), primary_key=True, default=new_id)
    task_pk = Column(String(36), ForeignKey("ai_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    task_id = Column(String(40), nullable=False, index=True)
    kind = Column(String(60), nullable=False, default="order_creation")
    title = Column(String(200), nullable=False)
    summary = Column(Text, nullable=True)
    proposed_action = Column(JSON, nullable=False, default=dict)
    alternatives = Column(JSON, nullable=False, default=list)
    status = Column(String(20), nullable=False, default="pending", index=True)
    required_roles = Column(JSON, nullable=False, default=list)
    requested_by = Column(String(40), nullable=False, default="agent")
    decided_by = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    decision_note = Column(Text, nullable=True)
    modifications = Column(JSON, nullable=False, default=dict)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


# --------------------------------------------------------------------------- #
# Impact, disputes, support, config, jobs
# --------------------------------------------------------------------------- #
class ImpactRecord(Base):
    __tablename__ = "impact_records"

    id = Column(String(36), primary_key=True, default=new_id)
    kind = Column(String(60), nullable=False, index=True)
    value = Column(Float, nullable=False)
    unit = Column(String(24), nullable=True)
    period_start = Column(Date, nullable=True)
    period_end = Column(Date, nullable=True)
    state = Column(String(60), nullable=True)
    source = Column(String(120), nullable=False, default="system")
    computation = Column(Text, nullable=True)
    is_estimate = Column(Boolean, nullable=False, default=False)
    verified = Column(Boolean, nullable=False, default=False)
    meta = Column("metadata", JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class ImpactEvent(Base):
    __tablename__ = "impact_events"

    id = Column(String(36), primary_key=True, default=new_id)
    kind = Column(String(60), nullable=False, index=True)
    entity_type = Column(String(40), nullable=False)
    entity_id = Column(String(64), nullable=False, index=True)
    quantity_kg = Column(QTY, nullable=True)
    value = Column(Float, nullable=True)
    verified_at = Column(DateTime(timezone=True), nullable=True)
    meta = Column("metadata", JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class Dispute(Base, TimestampMixin):
    __tablename__ = "disputes"

    id = Column(String(36), primary_key=True, default=new_id)
    order_id = Column(String(36), ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True)
    raised_by = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    against_id = Column(String(36), nullable=True)
    reason = Column(String(120), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(24), nullable=False, default="open", index=True)
    resolution = Column(Text, nullable=True)
    resolved_by = Column(String(36), nullable=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    evidence = Column(JSON, nullable=False, default=list)


class SupportTicket(Base, TimestampMixin):
    __tablename__ = "support_tickets"

    id = Column(String(36), primary_key=True, default=new_id)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    subject = Column(String(200), nullable=False)
    body = Column(Text, nullable=False)
    category = Column(String(60), nullable=False, default="general")
    priority = Column(String(20), nullable=False, default="normal")
    status = Column(String(24), nullable=False, default="open", index=True)
    assigned_to = Column(String(36), nullable=True)
    resolution = Column(Text, nullable=True)


class PlatformConfig(Base):
    __tablename__ = "platform_config"

    id = Column(String(36), primary_key=True, default=new_id)
    key = Column(String(120), unique=True, nullable=False, index=True)
    value = Column(JSON, nullable=False, default=dict)
    description = Column(String(255), nullable=True)
    updated_by = Column(String(36), nullable=True)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class JobRun(Base):
    __tablename__ = "job_runs"

    id = Column(String(36), primary_key=True, default=new_id)
    task_name = Column(String(120), nullable=False, index=True)
    queue = Column(String(60), nullable=True)
    status = Column(String(20), nullable=False, default="queued", index=True)
    payload = Column(JSON, nullable=False, default=dict)
    result = Column(JSON, nullable=False, default=dict)
    error = Column(Text, nullable=True)
    retries = Column(Integer, nullable=False, default=0)
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


# --------------------------------------------------------------------------- #
# Units & conversion rules (Nigerian conventions are configuration, not code)
# --------------------------------------------------------------------------- #
class Unit(Base):
    __tablename__ = "units"

    id = Column(String(36), primary_key=True, default=new_id)
    code = Column(String(20), unique=True, nullable=False, index=True)
    label = Column(String(60), nullable=False)
    category = Column(String(20), nullable=False, default="weight")
    kilograms = Column(QTY, nullable=False, default=1)
    is_standard = Column(Boolean, nullable=False, default=False)


class CropUnit(Base):
    __tablename__ = "crop_units"

    id = Column(String(36), primary_key=True, default=new_id)
    crop_id = Column(String(36), ForeignKey("crops.id", ondelete="CASCADE"), nullable=False, index=True)
    unit_code = Column(String(20), nullable=False)
    kg_per_unit = Column(QTY, nullable=False)
    source_note = Column(String(255), nullable=True)
    effective_from = Column(Date, nullable=True)

    __table_args__ = (UniqueConstraint("crop_id", "unit_code", name="uq_crop_unit"),)

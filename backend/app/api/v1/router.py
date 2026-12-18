"""Versioned API router: every domain module is included exactly once."""
from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.routers import (
    admin,
    ai,
    analytics,
    auth,
    buyers,
    conversations,
    crops,
    deliveries,
    demand,
    disputes,
    escrow,
    farmers,
    foodloss,
    forecasting,
    listings,
    logistics,
    market,
    matching,
    notifications,
    orders,
    payments,
    quality,
    quotes,
    risk,
    storage,
    uploads,
    users,
    whatsapp,
)

api_router = APIRouter()

_MODULES = [
    (auth, "/auth", ["auth"]),
    (users, "/users", ["users"]),
    (farmers, "/farmers", ["farmers"]),
    (crops, "/crops", ["crops"]),
    (listings, "/listings", ["listings"]),
    (buyers, "/buyers", ["buyers"]),
    (demand, "/demand", ["demand"]),
    (matching, "/matches", ["matching"]),
    (quotes, "/quotes", ["quotes"]),
    (market, "/market", ["market intelligence"]),
    (orders, "/orders", ["orders"]),
    (escrow, "/escrow", ["escrow"]),
    (payments, "/payments", ["payments"]),
    (logistics, "/logistics", ["logistics"]),
    (deliveries, "/deliveries", ["deliveries"]),
    (disputes, "/disputes", ["disputes"]),
    (storage, "/storage", ["storage"]),
    (notifications, "/notifications", ["notifications"]),
    (conversations, "/conversations", ["conversations"]),
    (whatsapp, "/whatsapp", ["whatsapp"]),
    (ai, "/ai", ["ai orchestration"]),
    (forecasting, "/forecast", ["forecasting"]),
    (foodloss, "/food-loss", ["food loss"]),
    (quality, "/quality", ["quality"]),
    (risk, "/risk", ["risk"]),
    (admin, "/admin", ["administration"]),
    (analytics, "/analytics", ["analytics"]),
    (uploads, "/uploads", ["uploads"]),
]

for module, prefix, tags in _MODULES:
    api_router.include_router(module.router, prefix=prefix, tags=tags)

# Contract path: PATCH /api/v1/planting-records/{id} (handler shared with /farmers/me/planting-records).
api_router.include_router(farmers.planting_records_router, prefix="/planting-records", tags=["farmers"])

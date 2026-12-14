"""Deterministic seed data for local development and the hackathon demo.

Rules:
* Every market price row carries ``source``, ``observed_at`` and ``is_demo`` so
  the UI never presents it as a live quote.
* Seeding is idempotent: it runs only when the ``users`` table is empty.
* Demo accounts all use the password ``Demo1234!`` (printed by ``python -m app.seed``).
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.constants import (
    DEMAND_OPEN,
    LISTING_ACTIVE,
    PLATFORM_FEE_RATE,
    ROLE_ADMIN,
    ROLE_BUYER,
    ROLE_COOPERATIVE_MANAGER,
    ROLE_FARMER,
    ROLE_RETAILER,
    ROLE_STORAGE_PROVIDER,
    ROLE_SUPPORT,
    ROLE_TRANSPORTER,
    ROLE_WHOLESALER,
)
from app.core.db import SessionLocal, init_db
from app.core.security import hash_password
from app.models import (
    BuyerProfile,
    Cooperative,
    Crop,
    CropUnit,
    DemandRequest,
    Farm,
    FarmerProfile,
    MarketPriceObservation,
    NotificationPreference,
    PlatformConfig,
    ProduceListing,
    StorageProvider,
    Transporter,
    Unit,
    User,
    Vehicle,
    VehicleAvailability,
    utcnow,
)
from app.services import units as unit_service
from app.services.geo import resolve_coordinates

log = logging.getLogger("agroconnect.seed")

DEMO_PASSWORD = "Demo1234!"

DEMO_ACCOUNTS = {
    "admin": "admin@agroconnect.ng",
    "support": "support@agroconnect.ng",
    "farmer_amina": "amina.farmer@agroconnect.ng",
    "farmer_tunde": "tunde.farmer@agroconnect.ng",
    "cooperative": "manager@ilorin-coop.ng",
    "buyer_a": "buyer.a@agroconnect.ng",
    "buyer_b": "buyer.b@agroconnect.ng",
    "transporter": "musa.transport@agroconnect.ng",
    "storage": "coldstore@agroconnect.ng",
}

CROP_SEED = [
    ("tomato", "vegetable", "crate", 4, 96, [11, 12, 1, 2, 3, 4]),
    ("pepper", "vegetable", "kg", 7, 168, [6, 7, 8, 9, 10]),
    ("onion", "vegetable", "bag_100", 21, 504, [1, 2, 3, 4, 5]),
    ("okra", "vegetable", "basket", 3, 72, [5, 6, 7, 8, 9]),
    ("maize", "grain", "bag_100", 90, 2160, [4, 5, 6, 7, 8]),
    ("rice", "grain", "bag_50", 180, 4320, [9, 10, 11, 12]),
    ("yam", "tuber", "tuber", 45, 1080, [10, 11, 12, 1]),
    ("cassava", "tuber", "bag_100", 3, 72, [1, 2, 3, 4, 5, 6]),
    ("plantain", "fruit", "bunch", 6, 144, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]),
    ("cowpea", "legume", "bag_50", 120, 2880, [8, 9, 10, 11]),
    ("sorghum", "grain", "bag_100", 120, 2880, [9, 10, 11, 12]),
    ("soybean", "legume", "bag_100", 120, 2880, [9, 10, 11]),
    ("groundnut", "legume", "bag_50", 90, 2160, [8, 9, 10, 11]),
    ("mango", "fruit", "kg", 5, 120, [3, 4, 5, 6]),
    ("ginger", "root", "bag_50", 60, 1440, [11, 12, 1, 2]),
    ("sesame", "grain", "bag_50", 150, 3600, [10, 11, 12]),
]


def _user(db: Session, **kwargs) -> User:
    user = User(**kwargs)
    db.add(user)
    db.flush()
    return user


def seed_units(db: Session) -> None:
    for factor in unit_service.DEFAULT_UNITS:
        if not db.execute(select(Unit).where(Unit.code == factor.code)).scalar_one_or_none():
            db.add(
                Unit(
                    code=factor.code,
                    label=factor.label,
                    category=factor.category,
                    kilograms=factor.kilograms,
                    is_standard=factor.code in {"kg", "tonne"},
                )
            )
    db.flush()


def seed_crops(db: Session) -> dict[str, Crop]:
    crops: dict[str, Crop] = {}
    for name, category, default_unit, shelf_life, perishability, months in CROP_SEED:
        crop = db.execute(select(Crop).where(Crop.name == name)).scalar_one_or_none()
        if crop is None:
            crop = Crop(
                name=name,
                category=category,
                default_unit=default_unit,
                default_shelf_life_days=shelf_life,
                perishability_hours=perishability,
                grade_scale=["A", "B", "C", "D"],
                season_months=months,
                description=f"{name.title()} - platform reference crop profile (perishability is configuration, not a live measurement).",
            )
            db.add(crop)
            db.flush()
        crops[name] = crop
        for unit_code, kg in unit_service.CROP_UNIT_OVERRIDES.get(name, {}).items():
            exists = db.execute(
                select(CropUnit).where(CropUnit.crop_id == crop.id, CropUnit.unit_code == unit_code)
            ).scalar_one_or_none()
            if not exists:
                db.add(
                    CropUnit(
                        crop_id=crop.id,
                        unit_code=unit_code,
                        kg_per_unit=kg,
                        source_note=f"AGROCONNECT reference factor for {name} ({unit_code})",
                    )
                )
    db.flush()
    return crops


def seed_platform_config(db: Session) -> None:
    defaults = [
        ("platform_fee_rate", PLATFORM_FEE_RATE, "Coordination fee applied to order totals"),
        ("matching_weights", {"crop": 0.28, "quantity": 0.22, "distance": 0.18, "price": 0.12,
                              "quality": 0.08, "timing": 0.07, "reliability": 0.05}, "Explainable match weights"),
        ("logistics", {"base_fee_ngn": 7500.0, "cost_per_km_per_tonne_ngn": 42.0,
                        "road_factor": 1.28, "loading_minutes": 45}, "Transport cost rules"),
        ("approval", {"required_for": ["order_creation", "binding_offer", "price_change"],
                      "expiry_minutes": 1440}, "Human-in-the-loop requirements"),
        ("market_data", {"max_age_hours": 72, "stale_behaviour": "show_last_verified_with_label"},
         "Market data freshness policy"),
    ]
    for key, value, description in defaults:
        if not db.execute(select(PlatformConfig).where(PlatformConfig.key == key)).scalar_one_or_none():
            db.add(PlatformConfig(key=key, value={"value": value}, description=description))
    db.flush()


def seed_users(db: Session) -> dict[str, User]:
    users: dict[str, User] = {}
    password = hash_password(DEMO_PASSWORD)

    admin = _user(db, email=DEMO_ACCOUNTS["admin"], phone="+2348030000001", full_name="Zainab Bello",
                  role=ROLE_ADMIN, password_hash=password, is_verified=True, verification_status="verified",
                  state="Kwara", lga="Ilorin West")
    support = _user(db, email=DEMO_ACCOUNTS["support"], phone="+2348030000002", full_name="Femi Adeyemi",
                    role=ROLE_SUPPORT, password_hash=password, is_verified=True, verification_status="verified",
                    state="Kwara", lga="Ilorin East")
    users.update(admin=admin, support=support)

    cooperative = Cooperative(
        name="Ilorin Farmers Cooperative Union", code="KW-COOP-001", state="Kwara", lga="Ilorin West",
        address="Sabo Oke, Ilorin", contact_name="Ibrahim Salami", contact_phone="+2348030000010",
        contact_email=DEMO_ACCOUNTS["cooperative"], member_count=48, is_verified=True,
        notes="Demo cooperative used by the hackathon scenario.",
    )
    db.add(cooperative)
    db.flush()

    manager = _user(db, email=DEMO_ACCOUNTS["cooperative"], phone="+2348030000010", full_name="Ibrahim Salami",
                    role=ROLE_COOPERATIVE_MANAGER, password_hash=password, is_verified=True,
                    verification_status="verified", state="Kwara", lga="Ilorin West")
    cooperative.manager_id = manager.id
    users["cooperative"] = manager

    amina = _user(db, email=DEMO_ACCOUNTS["farmer_amina"], phone="+2348030000011", full_name="Amina Yusuf",
                  role=ROLE_FARMER, password_hash=password, is_verified=True, verification_status="verified",
                  state="Kwara", lga="Asa", locale="en")
    tunde = _user(db, email=DEMO_ACCOUNTS["farmer_tunde"], phone="+2348030000012", full_name="Tunde Ojo",
                  role=ROLE_FARMER, password_hash=password, is_verified=True, verification_status="verified",
                  state="Kwara", lga="Ilorin South")
    users.update(farmer_amina=amina, farmer_tunde=tunde)

    for user, farm_size, primary in ((amina, 6.5, ["tomato", "pepper", "okra"]),
                                     (tunde, 12.0, ["maize", "cassava", "yam"])):
        db.add(
            FarmerProfile(
                user_id=user.id, cooperative_id=cooperative.id, farm_size_ha=farm_size, primary_crops=primary,
                years_experience=9, verification_status="verified", verified_by=admin.id, verified_at=utcnow(),
                reliability_score=0.92 if user is amina else 0.85,
            )
        )
    db.flush()

    asa = resolve_coordinates("Kwara", "Asa") or (8.3167, 4.4833)
    south = resolve_coordinates("Kwara", "Ilorin South") or (8.4167, 4.5833)
    db.add(Farm(farmer_id=amina.id, name="Amina Tomato Farm", state="Kwara", lga="Asa", ward="Afon",
                address="Afon, Asa LGA, Kwara", latitude=asa[0], longitude=asa[1], size_ha=4.5,
                soil_type="loamy", irrigation_type="drip"))
    db.add(Farm(farmer_id=amina.id, name="Amina Pepper Plot", state="Kwara", lga="Asa", ward="Ogele",
                address="Ogele, Asa LGA, Kwara", latitude=asa[0] + 0.01, longitude=asa[1] + 0.01, size_ha=2.0,
                soil_type="sandy loam", irrigation_type="rainfed"))
    db.add(Farm(farmer_id=tunde.id, name="Tunde Mixed Farm", state="Kwara", lga="Ilorin South", ward="Akanbi",
                address="Akanbi, Ilorin South, Kwara", latitude=south[0], longitude=south[1], size_ha=12.0,
                soil_type="clay loam", irrigation_type="rainfed"))
    db.flush()

    buyer_a = _user(db, email=DEMO_ACCOUNTS["buyer_a"], phone="+2348030000021", full_name="Grace Nnamdi",
                    role=ROLE_WHOLESALER, password_hash=password, is_verified=True,
                    verification_status="verified", state="Kwara", lga="Ilorin West")
    buyer_b = _user(db, email=DEMO_ACCOUNTS["buyer_b"], phone="+2348030000022", full_name="Kwame Foods Ltd",
                    role=ROLE_RETAILER, password_hash=password, is_verified=True,
                    verification_status="verified", state="Kwara", lga="Ilorin East")
    users.update(buyer_a=buyer_a, buyer_b=buyer_b)
    db.add(BuyerProfile(user_id=buyer_a.id, business_name="Grace Fresh Produce", business_type="wholesaler",
                        state="Kwara", lga="Ilorin West", delivery_address="Mandate Market, Ilorin",
                        latitude=8.4966, longitude=4.5421, verification_status="verified",
                        verified_by=admin.id, verified_at=utcnow(), reliability_score=0.9,
                        monthly_volume_kg=8000))
    db.add(BuyerProfile(user_id=buyer_b.id, business_name="Kwame Foods & Restaurant", business_type="restaurant",
                        state="Kwara", lga="Ilorin East", delivery_address="Tanke, Ilorin",
                        latitude=8.5167, longitude=4.6333, verification_status="verified",
                        verified_by=admin.id, verified_at=utcnow(), reliability_score=0.86,
                        monthly_volume_kg=5200))

    transporter_user = _user(db, email=DEMO_ACCOUNTS["transporter"], phone="+2348030000031",
                             full_name="Musa Logistics", role=ROLE_TRANSPORTER, password_hash=password,
                             is_verified=True, verification_status="verified", state="Kwara", lga="Ilorin West")
    storage_user = _user(db, email=DEMO_ACCOUNTS["storage"], phone="+2348030000032",
                         full_name="Kwara Cold Store", role=ROLE_STORAGE_PROVIDER, password_hash=password,
                         is_verified=True, verification_status="verified", state="Kwara", lga="Ilorin West")
    users.update(transporter=transporter_user, storage=storage_user)

    transporter = Transporter(user_id=transporter_user.id, company_name="Musa Haulage Services", state="Kwara",
                              lga="Ilorin West", verification_status="verified", rating=4.6,
                              completed_deliveries=132, bank_name="GTBank", account_number="0123456789")
    db.add(transporter)
    db.flush()
    vehicle = Vehicle(transporter_id=transporter.id, plate_number="KWG-482-XA", vehicle_type="refrigerated_truck",
                      capacity_kg=8000, capacity_crates=400, refrigerated=True, length_m=6.2, is_active=True)
    db.add(vehicle)
    db.flush()
    db.add(VehicleAvailability(vehicle_id=vehicle.id, available_from=utcnow(), available_to=utcnow() + timedelta(days=14),
                               origin_state="Kwara", destination_states=["Kwara", "Oyo", "Lagos", "Niger"],
                               rate_per_km=380.0, rate_per_trip=85000.0, status="available"))

    db.add(StorageProvider(user_id=storage_user.id, name="Ilorin Cold Chain Hub", state="Kwara", lga="Ilorin West",
                           latitude=8.4966, longitude=4.5421, capacity_kg=45000, available_capacity_kg=18000,
                           temperature_controlled=True, temperature_range="2-8C", price_per_kg_day=12.5, verified=True))

    for user in (amina, tunde, buyer_a, buyer_b, transporter_user, storage_user, manager):
        db.add(NotificationPreference(user_id=user.id, channel="in_app", category="orders", enabled=True))
        db.add(NotificationPreference(user_id=user.id, channel="whatsapp", category="orders", enabled=True))
        db.add(NotificationPreference(user_id=user.id, channel="email", category="alerts", enabled=True))
    db.flush()
    return users


def seed_market(db: Session, crops: dict[str, Crop], admin: User) -> int:
    """Seeded, timestamped price observations. Explicitly labelled demo data."""
    rows = [
        ("tomato", "Ilorin Mandate Market", "Kwara", "Ilorin West", "crate", 18500, 16000, 21000, 0.78, 6),
        ("tomato", "Offa Market", "Kwara", "Offa", "crate", 17200, 15000, 19500, 0.72, 20),
        ("tomato", "Omu-Aran Market", "Kwara", "Irepodun", "crate", 16800, 14500, 19000, 0.68, 30),
        ("pepper", "Ilorin Mandate Market", "Kwara", "Ilorin West", "kg", 1450, 1200, 1700, 0.74, 8),
        ("onion", "Ilorin Mandate Market", "Kwara", "Ilorin West", "bag_100", 92000, 85000, 99000, 0.70, 26),
        ("maize", "Ilorin Mandate Market", "Kwara", "Ilorin West", "bag_100", 64000, 60000, 69000, 0.76, 14),
        ("okra", "Offa Market", "Kwara", "Offa", "basket", 9800, 8500, 11500, 0.63, 22),
        ("cowpea", "Ilorin Mandate Market", "Kwara", "Ilorin West", "bag_50", 47000, 44000, 51000, 0.71, 40),
    ]
    created = 0
    for crop_name, market, state, lga, unit, price, low, high, confidence, hours_ago in rows:
        crop = crops[crop_name]
        observed = utcnow() - timedelta(hours=hours_ago)
        exists = db.execute(
            select(MarketPriceObservation).where(
                MarketPriceObservation.crop_id == crop.id,
                MarketPriceObservation.market_name == market,
                MarketPriceObservation.unit == unit,
            )
        ).scalar_one_or_none()
        if exists:
            continue
        db.add(
            MarketPriceObservation(
                crop_id=crop.id, crop_name=crop.name, market_name=market, state=state, lga=lga, unit=unit,
                price_per_unit=price, min_price=low, max_price=high, currency="NGN",
                source="Kwara ADP market survey (seeded demo observation)", source_url=None,
                observed_at=observed, collected_by=admin.id, confidence=confidence, is_demo=True, verified=True,
            )
        )
        created += 1
    db.flush()
    return created


def seed_listings_and_demand(db: Session, crops: dict[str, Crop], users: dict[str, User]) -> None:
    amina, tunde = users["farmer_amina"], users["farmer_tunde"]
    tomato = crops["tomato"]
    asa = resolve_coordinates("Kwara", "Asa") or (8.3167, 4.4833)
    south = resolve_coordinates("Kwara", "Ilorin South") or (8.4167, 4.5833)
    now = utcnow()

    def add_listing(ref: str, farmer: User, crop: Crop, quantity: float, unit: str, price: float,
                    lat: float, lon: float, lga: str = "Asa", grade: str = "A",
                    hours_to_expiry: int = 72) -> ProduceListing:
        factor, _ = unit_service.default_kg_per_unit(unit, crop.name)
        listing = ProduceListing(
            reference=ref, farmer_id=farmer.id, crop_id=crop.id, crop_name=crop.name,
            crop_variety="UC82B" if crop.name == "tomato" else None,
            quantity=quantity, unit=unit, quantity_kg=round(quantity * factor, 3), quantity_reserved=0,
            unit_price=price, currency="NGN", quality_grade=grade, harvest_date=date.today(),
            available_from=date.today(), available_until=(now + timedelta(hours=hours_to_expiry)).date(),
            expires_at=now + timedelta(hours=hours_to_expiry), status=LISTING_ACTIVE,
            description=f"Demo listing seeded for {crop.name} ({quantity} {unit}).",
            latitude=lat, longitude=lon, state="Kwara", lga=lga, source_channel="seed", is_demo=True,
        )
        db.add(listing)
        db.flush()
        return listing

    add_listing("LST-DEMO200", amina, tomato, 200, "crate", 18000, asa[0], asa[1], grade="A", hours_to_expiry=48)
    add_listing("LST-DEMOPE1", amina, crops["pepper"], 300, "kg", 1400, asa[0] + 0.01, asa[1] + 0.01, grade="B", hours_to_expiry=120)
    add_listing("LST-DEMOMA1", tunde, crops["maize"], 120, "bag_100", 63500, south[0], south[1], lga="Ilorin South", grade="A", hours_to_expiry=720)
    add_listing("LST-DEMOON1", tunde, crops["onion"], 60, "bag_100", 91500, south[0], south[1], lga="Ilorin South", grade="B", hours_to_expiry=480)

    for ref, buyer, qty, max_price, lat, lon, lga, business in (
        ("DMD-DEMOA100", users["buyer_a"], 100, 19000, 8.4966, 4.5421, "Ilorin West", "Grace Fresh Produce"),
        ("DMD-DEMOB100", users["buyer_b"], 100, 18500, 8.5167, 4.6333, "Ilorin East", "Kwame Foods & Restaurant"),
    ):
        factor, _ = unit_service.default_kg_per_unit("crate", "tomato")
        db.add(
            DemandRequest(
                reference=ref, buyer_id=buyer.id, crop_id=tomato.id, crop_name="tomato",
                quantity=qty, unit="crate", quantity_kg=round(qty * factor, 3), quantity_fulfilled_kg=0,
                quality_grade_min="B", max_unit_price=max_price, budget_min=max_price * qty * 0.85,
                budget_max=max_price * qty, currency="NGN", delivery_address=business + " delivery point, Ilorin",
                latitude=lat, longitude=lon, state="Kwara", lga=lga,
                required_by=(now + timedelta(days=2)).date(), status=DEMAND_OPEN,
                notes="Demo demand: 100 crates of tomatoes required within 48 hours.", is_demo=True,
                expires_at=now + timedelta(days=5),
            )
        )
    db.flush()


def ensure_seed_data() -> dict:
    """Seed once. Safe to call on every startup."""
    with SessionLocal() as db:
        existing = db.execute(select(func.count()).select_from(User)).scalar() or 0
        if existing:
            return {"seeded": False, "users": int(existing)}
        seed_units(db)
        crops = seed_crops(db)
        seed_platform_config(db)
        users = seed_users(db)
        market_rows = seed_market(db, crops, users["admin"])
        seed_listings_and_demand(db, crops, users)
        db.commit()
        log.info("seeded %s users and %s market observations", len(users), market_rows)
        return {"seeded": True, "users": len(users), "market_observations": market_rows}


def main() -> None:  # pragma: no cover - CLI helper
    init_db()
    result = ensure_seed_data()
    print(result)
    print("Demo password for every seeded account:", DEMO_PASSWORD)
    for key, email in DEMO_ACCOUNTS.items():
        print(f"  {key:<14} {email}")


if __name__ == "__main__":  # pragma: no cover
    main()

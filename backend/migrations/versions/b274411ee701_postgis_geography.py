"""PostGIS geography columns + GiST indexes (PostgreSQL only).

SQLite keeps plain latitude/longitude columns and the application computes
distance with haversine in `app/services/geo.py`. On PostgreSQL this migration
adds real geography columns for radius queries at scale and backfills them.

Revision ID: b274411ee701
Revises: b274411ee700
"""
from __future__ import annotations

from alembic import op

revision = "b274411ee701"
down_revision = "b274411ee700"
branch_labels = None
depends_on = None

# table -> (latitude column, longitude column)
GEO_TABLES = {
    "farms": ("latitude", "longitude"),
    "produce_listings": ("latitude", "longitude"),
    "demand_requests": ("latitude", "longitude"),
    "storage_providers": ("latitude", "longitude"),
    "deliveries": ("dropoff_latitude", "dropoff_longitude"),
}


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    for table, (lat, lon) in GEO_TABLES.items():
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS geom geometry(Point, 4326)")
        op.execute(
            f"UPDATE {table} SET geom = ST_SetSRID(ST_MakePoint({lon}, {lat}), 4326) "
            f"WHERE {lon} IS NOT NULL AND {lat} IS NOT NULL AND geom IS NULL"
        )
        op.execute(f"CREATE INDEX IF NOT EXISTS ix_{table}_geom ON {table} USING GIST (geom)")
    # Deliveries also keep the pickup point for route work.
    op.execute("ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS geom_pickup geometry(Point, 4326)")
    op.execute(
        "UPDATE deliveries SET geom_pickup = ST_SetSRID(ST_MakePoint(pickup_longitude, pickup_latitude), 4326) "
        "WHERE pickup_longitude IS NOT NULL AND pickup_latitude IS NOT NULL AND geom_pickup IS NULL"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_deliveries_geom_pickup ON deliveries USING GIST (geom_pickup)")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute("DROP INDEX IF EXISTS ix_deliveries_geom_pickup")
    op.execute("ALTER TABLE deliveries DROP COLUMN IF EXISTS geom_pickup")
    for table in GEO_TABLES:
        op.execute(f"DROP INDEX IF EXISTS ix_{table}_geom")
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS geom")

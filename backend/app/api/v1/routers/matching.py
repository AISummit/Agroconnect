"""Matching endpoints: transparent supply/demand pairing with persisted, explainable scores.

Scoring itself lives in ``app/services/matching.py`` (shared contract: ``WEIGHTS``,
``score_pair``, ``rank_matches``, ``upsert_match``). This router only resolves the
anchor record, enforces authorization, persists the proposal and records the human
decision. Every persisted match carries the full weight breakdown plus a
human-readable explanation so a farmer or buyer can see *why* a pairing exists.

Accepting a match records the decision and audit trail here; order creation belongs
to the orders module and is deliberately not performed.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.constants import (
    DEMAND_MATCHED,
    DEMAND_OPEN,
    MATCH_ACCEPTED,
    MATCH_EXPIRED,
    MATCH_PROPOSED,
    MATCH_REJECTED,
    STAFF_ROLES,
)
from app.core.db import get_db
from app.core.deps import client_meta, get_current_user, require_permissions, user_permissions
from app.core.errors import ConflictError, NotFoundError, PermissionDenied, ValidationFailed
from app.core.pagination import Page, PageParams, page_meta, paginate_query
from app.models import DemandRequest, Match, ProduceListing, User
from app.schemas.matching import (
    MatchBreakdown,
    MatchDecisionIn,
    MatchDecisionOut,
    MatchOut,
    MatchRunIn,
    MatchRunOut,
    WeightsOut,
)
from app.services import audit, matching
from app.services.notifications import notify

router = APIRouter()

MATCH_STATUSES = [MATCH_PROPOSED, MATCH_ACCEPTED, MATCH_REJECTED, MATCH_EXPIRED]

WEIGHT_DESCRIPTIONS: dict[str, str] = {
    "crop": "Crop identity (and variety) compatibility between listing and demand.",
    "quantity": "Share of the buyer's remaining quantity the listing can cover with unreserved stock.",
    "distance": "Road-distance estimate (haversine x documented 1.28 road factor), closer is better.",
    "price": "Asking price per kg compared with the buyer's maximum unit price.",
    "quality": "Listing grade versus the buyer's minimum acceptable grade.",
    "timing": "Whether stock is available inside the buyer's required-by window.",
    "reliability": "Farmers' platform reliability score plus verification bonus.",
}


def _meta(meta) -> dict:
    return {"ip_address": meta.ip, "user_agent": meta.user_agent, "request_id": meta.request_id}


def _resolve_listing(db: Session, listing_id: str) -> ProduceListing:
    listing = db.get(ProduceListing, listing_id)
    if listing is None:
        listing = db.execute(
            select(ProduceListing).where(ProduceListing.reference == listing_id)
        ).scalar_one_or_none()
    if listing is None:
        raise NotFoundError("Listing not found", code="listing_not_found")
    return listing


def _resolve_demand(db: Session, demand_id: str) -> DemandRequest:
    demand = db.get(DemandRequest, demand_id)
    if demand is None:
        demand = db.execute(
            select(DemandRequest).where(DemandRequest.reference == demand_id)
        ).scalar_one_or_none()
    if demand is None:
        raise NotFoundError("Demand request not found", code="demand_not_found")
    return demand


def _parties(match: Match, db: Session) -> tuple[ProduceListing | None, DemandRequest | None]:
    return db.get(ProduceListing, match.listing_id), db.get(DemandRequest, match.demand_id)


def _is_party(listing: ProduceListing | None, demand: DemandRequest | None, user: User) -> bool:
    return bool(
        (listing is not None and listing.farmer_id == user.id)
        or (demand is not None and demand.buyer_id == user.id)
    )


def _match_out(match: Match, listing: ProduceListing | None, demand: DemandRequest | None,
               scored: dict[str, Any] | None = None) -> MatchOut:
    breakdown = match.breakdown if isinstance(match.breakdown, dict) else {}
    components = breakdown.get("components") or (scored or {}).get("components") or {}
    weights = breakdown.get("weights") or (scored or {}).get("weights") or dict(matching.WEIGHTS)
    detail = breakdown.get("detail") or (scored or {}).get("detail") or {}
    blockers = list(breakdown.get("blockers") or (scored or {}).get("blockers") or [])
    feasible = bool(breakdown.get("feasible", (scored or {}).get("feasible", not blockers)))
    return MatchOut(
        id=match.id,
        listing_id=match.listing_id,
        demand_id=match.demand_id,
        listing_reference=listing.reference if listing else None,
        demand_reference=demand.reference if demand else None,
        crop_name=(listing.crop_name if listing else None) or (demand.crop_name if demand else None),
        score=round(float(match.score or 0), 1),
        distance_km=match.distance_km,
        feasible=feasible,
        breakdown=MatchBreakdown(components=components, weights=weights, detail=detail,
                                 feasible=feasible, blockers=blockers),
        components=components,
        weights=weights,
        explanation=match.explanation,
        blockers=blockers,
        status=match.status,
        created_by=match.created_by,
        created_at=match.created_at,
        updated_at=match.updated_at,
        farmer_id=listing.farmer_id if listing else None,
        buyer_id=demand.buyer_id if demand else None,
    )


def _proposal_out(listing: ProduceListing, demand: DemandRequest, scored: dict[str, Any],
                  match: Match | None) -> MatchOut:
    """Serialise a scored pair, using the persisted row when one exists."""
    if match is not None:
        return _match_out(match, listing, demand, scored)
    return MatchOut(
        id=None,
        listing_id=listing.id,
        demand_id=demand.id,
        listing_reference=listing.reference,
        demand_reference=demand.reference,
        crop_name=listing.crop_name or demand.crop_name,
        score=scored["score"],
        distance_km=scored["distance_km"],
        feasible=scored["feasible"],
        breakdown=MatchBreakdown(components=scored["components"], weights=scored["weights"],
                                 detail=scored["detail"], feasible=scored["feasible"],
                                 blockers=scored["blockers"]),
        components=scored["components"],
        weights=scored["weights"],
        explanation=scored["explanation"],
        blockers=scored["blockers"],
        status=None,
        created_by=None,
        farmer_id=listing.farmer_id,
        buyer_id=demand.buyer_id,
    )


# --------------------------------------------------------------------------- #
# weights (declared before /{match_id} so the static path wins)
# --------------------------------------------------------------------------- #
@router.get("/weights", response_model=WeightsOut, summary="Explainable scoring weights")
def match_weights(user: User = Depends(require_permissions("match:read"))):
    return WeightsOut(
        weights=dict(matching.WEIGHTS),
        sum=round(sum(matching.WEIGHTS.values()), 4),
        descriptions=WEIGHT_DESCRIPTIONS,
        min_score=matching.MIN_SCORE,
        max_distance_km=matching.MAX_SENSIBLE_DISTANCE_KM,
    )


# --------------------------------------------------------------------------- #
# run
# --------------------------------------------------------------------------- #
@router.post("/run", response_model=MatchRunOut, summary="Run matching for a listing or a demand")
def run_matching(payload: MatchRunIn, user: User = Depends(require_permissions("match:run")),
                 db: Session = Depends(get_db), meta=Depends(client_meta)):
    listing: ProduceListing | None = None
    demand: DemandRequest | None = None

    if payload.listing_id:
        listing = _resolve_listing(db, payload.listing_id)
        candidates = matching.candidate_demands(db, listing)
        anchor = {"type": "listing", "id": listing.id, "reference": listing.reference}
    else:
        demand = _resolve_demand(db, payload.demand_id or "")
        if user.role not in STAFF_ROLES and demand.buyer_id != user.id:
            if "demand:read_all" not in user_permissions(db, user):
                raise PermissionDenied("You may only run matching for your own demand requests",
                                       code="not_demand_owner")
        candidates = matching.candidate_listings(db, demand)
        anchor = {"type": "demand", "id": demand.id, "reference": demand.reference}

    ranked = matching.rank_matches(db, listing=listing, demand=demand, limit=payload.limit,
                                   min_score=payload.min_score)

    pairs = {(item["listing"].id, item["demand"].id) for item in ranked}
    previous: dict[tuple[str, str], str] = {}
    if pairs:
        existing_rows = db.execute(
            select(Match).where(
                Match.listing_id.in_({p[0] for p in pairs}),
                Match.demand_id.in_({p[1] for p in pairs}),
            )
        ).scalars().all()
        previous = {(row.listing_id, row.demand_id): row.status for row in existing_rows}

    persisted_rows: dict[tuple[str, str], Match] = {}
    if payload.persist:
        for item in ranked:
            key = (item["listing"].id, item["demand"].id)
            match = matching.upsert_match(db, listing=item["listing"], demand=item["demand"],
                                          scored=item, created_by=f"user:{user.id}")
            # Never silently reset a human decision when a run is repeated.
            decided = previous.get(key)
            if decided in (MATCH_ACCEPTED, MATCH_REJECTED) and match.status != decided:
                match.status = decided
            if key not in previous:
                target = item["demand"].buyer_id
                notify(
                    db, user=target, title="New supply match for your demand",
                    body=(f"Listing {item['listing'].reference} ({item['listing'].crop_name}) matches your "
                          f"demand at {item['score']}/100."),
                    category="matches", channels=("in_app",), template="match.proposed",
                    payload={"match_id": match.id, "listing_id": item["listing"].id,
                             "demand_id": item["demand"].id, "score": item["score"],
                             "explanation": item["explanation"]},
                    dedupe_key=f"match:{match.id}:proposed",
                )
            persisted_rows[key] = match
        audit.record(db, action="match.run", entity_type="match", entity_id=anchor["id"], actor=user,
                     after={"anchor": anchor, "matches": len(ranked), "min_score": payload.min_score,
                            "limit": payload.limit, "weights": matching.WEIGHTS}, **_meta(meta))
        db.commit()
        for match in persisted_rows.values():
            db.refresh(match)

    matches = [
        _proposal_out(item["listing"], item["demand"], item,
                      persisted_rows.get((item["listing"].id, item["demand"].id)))
        for item in ranked
    ]
    return MatchRunOut(
        anchor=anchor,
        candidates_scored=len(candidates),
        persisted=payload.persist,
        matches=matches,
        weights=dict(matching.WEIGHTS),
        min_score=payload.min_score,
    )


# --------------------------------------------------------------------------- #
# list / read
# --------------------------------------------------------------------------- #
@router.get("", response_model=Page[MatchOut], summary="My matches (or all matches for staff)")
def list_matches(params: PageParams = Depends(), status: str | None = Query(default=None),
                 listing_id: str | None = Query(default=None), demand_id: str | None = Query(default=None),
                 user: User = Depends(require_permissions("match:read")), db: Session = Depends(get_db)):
    stmt = (
        select(Match)
        .join(ProduceListing, ProduceListing.id == Match.listing_id)
        .join(DemandRequest, DemandRequest.id == Match.demand_id)
    )
    scope = "all"
    if user.role not in STAFF_ROLES:
        stmt = stmt.where(or_(DemandRequest.buyer_id == user.id, ProduceListing.farmer_id == user.id))
        scope = "mine"
    if status:
        wanted = [s.strip() for s in status.split(",") if s.strip()]
        unknown = [s for s in wanted if s not in MATCH_STATUSES]
        if unknown:
            raise ValidationFailed(f"Unknown match status: {', '.join(unknown)}", code="invalid_status")
        stmt = stmt.where(Match.status.in_(wanted))
    if listing_id:
        stmt = stmt.where(Match.listing_id == listing_id)
    if demand_id:
        stmt = stmt.where(Match.demand_id == demand_id)
    stmt = stmt.order_by(Match.score.desc(), Match.created_at.desc())
    rows, total = paginate_query(db, stmt, params)

    listings = {row.id: row for row in db.execute(
        select(ProduceListing).where(ProduceListing.id.in_({r.listing_id for r in rows}))
    ).scalars().all()} if rows else {}
    demands = {row.id: row for row in db.execute(
        select(DemandRequest).where(DemandRequest.id.in_({r.demand_id for r in rows}))
    ).scalars().all()} if rows else {}
    return Page[MatchOut](
        items=[_match_out(row, listings.get(row.listing_id), demands.get(row.demand_id)) for row in rows],
        meta=page_meta(total, params),
        filters={"status": status, "listing_id": listing_id, "demand_id": demand_id, "scope": scope},
    )


@router.get("/{match_id}", response_model=MatchOut, summary="Match detail with explanation")
def get_match(match_id: str, user: User = Depends(require_permissions("match:read")),
              db: Session = Depends(get_db)):
    match = db.get(Match, match_id)
    if match is None:
        raise NotFoundError("Match not found", code="match_not_found")
    listing, demand = _parties(match, db)
    if user.role not in STAFF_ROLES and not _is_party(listing, demand, user):
        raise PermissionDenied("You are not a party to this match", code="not_match_party")
    return _match_out(match, listing, demand)


# --------------------------------------------------------------------------- #
# decisions
# --------------------------------------------------------------------------- #
def _decide(match_id: str, user: User, db: Session, target: str, note: str | None, meta) -> MatchDecisionOut:
    match = db.get(Match, match_id)
    if match is None:
        raise NotFoundError("Match not found", code="match_not_found")
    listing, demand = _parties(match, db)
    if not _is_party(listing, demand, user):
        raise PermissionDenied("Only a party to the match may decide on it", code="not_match_party")
    if match.status != MATCH_PROPOSED:
        raise ConflictError(f"Match is '{match.status}'; only a proposed match can be {target}",
                            code="invalid_status_transition")

    previous = match.status
    notified: list[str] = []
    notified_user: str | None = None
    if target == MATCH_ACCEPTED:
        match.status = MATCH_ACCEPTED
        if demand is not None and demand.status == DEMAND_OPEN:
            demand.status = DEMAND_MATCHED
        if listing is not None:
            notified_user = listing.farmer_id
            created = notify(
                db, user=listing.farmer_id, title="Your produce match was accepted",
                body=(f"A buyer accepted the match for {listing.reference} "
                      f"({listing.crop_name}) at {match.score}/100."),
                category="matches", channels=("in_app",), template="match.accepted",
                payload={"match_id": match.id, "listing_id": listing.id,
                         "demand_id": match.demand_id, "score": match.score},
                dedupe_key=f"match:{match.id}:accepted",
            )
            notified = [n.id for n in created]
    else:
        match.status = MATCH_REJECTED

    audit.record(db, action=f"match.{target}", entity_type="match", entity_id=match.id, actor=user,
                 before={"status": previous}, after={"status": match.status, "note": note}, **_meta(meta))
    db.commit()
    db.refresh(match)
    return MatchDecisionOut(match_id=match.id, status=match.status, previous_status=previous,
                            notified_user_id=notified_user, notification_ids=notified, note=note)


@router.post("/{match_id}/accept", response_model=MatchDecisionOut, summary="Accept a proposed match")
def accept_match(match_id: str, payload: MatchDecisionIn | None = None,
                 user: User = Depends(get_current_user), db: Session = Depends(get_db),
                 meta=Depends(client_meta)):
    payload = payload or MatchDecisionIn()
    return _decide(match_id, user, db, MATCH_ACCEPTED, payload.note, meta)


@router.post("/{match_id}/reject", response_model=MatchDecisionOut, summary="Reject a proposed match")
def reject_match(match_id: str, payload: MatchDecisionIn | None = None,
                 user: User = Depends(get_current_user), db: Session = Depends(get_db),
                 meta=Depends(client_meta)):
    payload = payload or MatchDecisionIn()
    return _decide(match_id, user, db, MATCH_REJECTED, payload.note, meta)

"""Quotation tests: creation, send/accept/reject, counter-offer chain and history.

Fixtures come from ``tests/conftest.py`` (``client``, ``auth``, ``db``, ``accounts``).
"""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.core.db import SessionLocal
from app.models import AuditLog, DemandRequest, Notification, ProduceListing, Quote, utcnow

QUOTES = "/api/v1/quotes"
ORDERS = "/api/v1/orders"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _listing_id(reference: str = "LST-DEMO200") -> str:
    with SessionLocal() as session:
        return session.execute(
            select(ProduceListing.id).where(ProduceListing.reference == reference)
        ).scalar_one()


def _demand_id(reference: str = "DMD-DEMOA100") -> str:
    with SessionLocal() as session:
        return session.execute(
            select(DemandRequest.id).where(DemandRequest.reference == reference)
        ).scalar_one()


def _quote_count() -> int:
    with SessionLocal() as session:
        return int(session.execute(select(func.count()).select_from(Quote)).scalar() or 0)


def _audit_actions(entity_id: str) -> list[str]:
    with SessionLocal() as session:
        return list(
            session.execute(
                select(AuditLog.action).where(
                    AuditLog.entity_type == "quote", AuditLog.entity_id == entity_id
                ).order_by(AuditLog.created_at)
            ).scalars()
        )


def _notifications(user_id: str, category: str = "quotes") -> list[Notification]:
    with SessionLocal() as session:
        rows = session.execute(
            select(Notification).where(
                Notification.user_id == user_id, Notification.category == category
            )
        ).scalars().all()
        session.expunge_all()
        return list(rows)


def _payload(**overrides) -> dict:
    payload = {
        "listing_id": _listing_id(),
        "demand_id": _demand_id(),
        "quantity": 100,
        "unit": "crate",
        "unit_price": 17500,
        "notes": "Delivery to Ilorin West",
    }
    payload.update(overrides)
    return payload


def _new_quote(client, auth, account: str = "buyer_a", **overrides):
    return client.post(QUOTES, headers=auth(account), json=_payload(**overrides))


def _sent_quote(client, auth, account: str = "buyer_a", **overrides) -> str:
    created = _new_quote(client, auth, account, **overrides)
    assert created.status_code == 201, created.text
    quote_id = created.json()["id"]
    sent = client.post(f"{QUOTES}/{quote_id}/send", headers=auth(account), json={})
    assert sent.status_code == 200, sent.text
    return quote_id


# --------------------------------------------------------------------------- #
# creation
# --------------------------------------------------------------------------- #
def test_create_quote_as_draft(client, auth, accounts):
    response = _new_quote(client, auth)
    assert response.status_code == 201, response.text
    quote = response.json()

    assert quote["reference"].startswith("QTE-")
    assert quote["status"] == "draft"
    assert quote["listing_id"] == _listing_id()
    assert quote["demand_id"] == _demand_id()
    assert quote["buyer"]["id"] == accounts["buyer_a"].id
    assert quote["farmer"]["id"] == accounts["farmer_amina"].id
    assert quote["quantity"] == 100.0
    assert quote["unit"] == "crate"
    assert quote["unit_price"] == 17500.0
    assert quote["total_amount"] == pytest.approx(1_750_000.0)
    assert quote["currency"] == "NGN"
    assert quote["quantity_kg"] > 0
    assert quote["valid_until"] is not None
    assert quote["created_by"] == accounts["buyer_a"].id
    assert quote["parent_quote_id"] is None

    assert _audit_actions(quote["id"])[0] == "quote.created"


def test_farmer_offer_resolves_buyer_from_demand(client, auth, accounts):
    response = _new_quote(client, auth, "farmer_amina")
    assert response.status_code == 201, response.text
    quote = response.json()
    assert quote["farmer"]["id"] == accounts["farmer_amina"].id
    assert quote["buyer"]["id"] == accounts["buyer_a"].id
    assert quote["created_by"] == accounts["farmer_amina"].id


def test_quote_requires_an_anchor(client, auth):
    response = client.post(
        QUOTES, headers=auth("buyer_a"),
        json={"quantity": 10, "unit": "crate", "unit_price": 1000},
    )
    assert response.status_code == 422, response.text


def test_quote_rejects_unknown_listing(client, auth):
    response = _new_quote(client, auth, listing_id="00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404, response.text
    assert _quote_count() == 0


def test_quote_rejects_invalid_numbers(client, auth):
    assert _new_quote(client, auth, quantity=0).status_code == 422
    assert _new_quote(client, auth, unit_price=-1).status_code == 422


# --------------------------------------------------------------------------- #
# send
# --------------------------------------------------------------------------- #
def test_send_quote_transitions_and_notifies_counterparty(client, auth, accounts):
    created = _new_quote(client, auth).json()
    response = client.post(f"{QUOTES}/{created['id']}/send", headers=auth("buyer_a"),
                           json={"valid_days": 5})
    assert response.status_code == 200, response.text
    sent = response.json()
    assert sent["status"] == "sent"
    assert sent["valid_until"] is not None
    assert sent["valid_until"][:4] >= "2026"

    notes = _notifications(accounts["farmer_amina"].id)
    assert any(quote_ref_payload(n, created["id"]) for n in notes)

    again = client.post(f"{QUOTES}/{created['id']}/send", headers=auth("buyer_a"), json={})
    assert again.status_code == 409, again.text
    assert again.json()["error"]["code"] == "quote_not_sendable"
    assert _audit_actions(created["id"]) == ["quote.created", "quote.sent"]


def quote_ref_payload(notification: Notification, quote_id: str) -> bool:
    payload = notification.payload or {}
    return payload.get("quote_id") == quote_id


def test_non_party_cannot_send_quote(client, auth):
    created = _new_quote(client, auth).json()
    response = client.post(f"{QUOTES}/{created['id']}/send", headers=auth("buyer_b"), json={})
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "not_quote_party"


def test_transporter_lacks_quote_permission(client, auth):
    created = _new_quote(client, auth).json()
    response = client.get(f"{QUOTES}/{created['id']}", headers=auth("transporter"))
    assert response.status_code == 403


# --------------------------------------------------------------------------- #
# accept / reject
# --------------------------------------------------------------------------- #
def test_only_counterparty_may_accept(client, auth):
    quote_id = _sent_quote(client, auth)

    creator = client.post(f"{QUOTES}/{quote_id}/accept", headers=auth("buyer_a"), json={})
    assert creator.status_code == 403, creator.text
    assert creator.json()["error"]["code"] == "not_quote_responder"

    accepted = client.post(f"{QUOTES}/{quote_id}/accept", headers=auth("farmer_amina"), json={})
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert body["quote"]["status"] == "accepted"
    assert body["quote"]["answered_at"] is not None
    assert body["order"] is None, "accepting must not create an order implicitly"
    assert client.get(ORDERS, headers=auth("buyer_a")).json()["items"] == []


def test_accept_with_create_order_links_order(client, auth):
    quote_id = _sent_quote(client, auth)

    response = client.post(
        f"{QUOTES}/{quote_id}/accept",
        headers=auth("farmer_amina"),
        json={"create_order": True, "delivery_address": "Ilorin West depot"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["quote"]["status"] == "accepted"
    order = body["order"]
    assert order is not None
    assert order["quote_id"] == quote_id
    assert order["unit_price"] == 17500.0, "the agreed quote price is used, not the listing ask"
    assert order["subtotal"] == pytest.approx(1_750_000.0)
    assert order["buyer"]["id"] == body["quote"]["buyer"]["id"]
    assert order["status"] == "draft"
    assert body["order_replayed"] is False

    listing = client.get(f"{ORDERS}/{order['id']}", headers=auth("buyer_a")).json()
    assert listing["quote_id"] == quote_id


def test_reject_flow(client, auth):
    quote_id = _sent_quote(client, auth)

    creator = client.post(f"{QUOTES}/{quote_id}/reject", headers=auth("buyer_a"),
                          json={"reason": "self reject"})
    assert creator.status_code == 403, creator.text
    assert creator.json()["error"]["code"] == "not_quote_responder"

    response = client.post(f"{QUOTES}/{quote_id}/reject", headers=auth("farmer_amina"),
                           json={"reason": "price too low"})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "rejected"
    assert response.json()["answered_at"] is not None

    again = client.post(f"{QUOTES}/{quote_id}/reject", headers=auth("farmer_amina"), json={})
    assert again.status_code == 409, again.text
    assert again.json()["error"]["code"] == "quote_not_rejectable"


def test_accept_after_counter_returns_409(client, auth):
    quote_id = _sent_quote(client, auth)
    assert client.post(f"{QUOTES}/{quote_id}/counter", headers=auth("farmer_amina"),
                       json={"unit_price": 18200}).status_code == 201

    response = client.post(f"{QUOTES}/{quote_id}/accept", headers=auth("buyer_a"), json={})
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "quote_not_acceptable"
    assert response.json()["error"]["details"]["quote_status"] == "countered"


def test_expired_quote_cannot_be_accepted(client, auth):
    quote_id = _sent_quote(client, auth)
    with SessionLocal() as session:
        quote = session.get(Quote, quote_id)
        quote.valid_until = utcnow() - timedelta(hours=1)
        session.commit()

    response = client.post(f"{QUOTES}/{quote_id}/accept", headers=auth("farmer_amina"), json={})
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "quote_expired"

    with SessionLocal() as session:
        assert session.get(Quote, quote_id).status == "expired"


# --------------------------------------------------------------------------- #
# counter-offer chain
# --------------------------------------------------------------------------- #
def test_counter_creates_child_quote_chain(client, auth, accounts):
    parent_id = _sent_quote(client, auth)

    countered = client.post(f"{QUOTES}/{parent_id}/counter", headers=auth("farmer_amina"),
                            json={"unit_price": 18200, "quantity": 90, "notes": "firm price"})
    assert countered.status_code == 201, countered.text
    child = countered.json()
    assert child["parent_quote_id"] == parent_id
    assert child["status"] == "sent"
    assert child["unit_price"] == 18200.0
    assert child["quantity"] == 90.0
    assert child["total_amount"] == pytest.approx(90 * 18200)
    assert child["created_by"] == accounts["farmer_amina"].id
    assert child["id"] != parent_id

    with SessionLocal() as session:
        parent = session.get(Quote, parent_id)
        assert parent.status == "countered"
        assert parent.answered_at is not None

    history = client.get(f"{QUOTES}/{child['id']}/history", headers=auth("buyer_a"))
    assert history.status_code == 200, history.text
    chain = history.json()
    assert chain["chain_root_quote_id"] == parent_id
    assert chain["depth"] == 1
    assert chain["length"] == 2
    assert [node["id"] for node in chain["chain"]] == [parent_id, child["id"]]
    assert [node["status"] for node in chain["chain"]] == ["countered", "sent"]

    # the buyer answers the counter-offer
    accepted = client.post(f"{QUOTES}/{child['id']}/accept", headers=auth("buyer_a"), json={})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["quote"]["status"] == "accepted"

    # an accepted quote cannot be countered again
    late = client.post(f"{QUOTES}/{child['id']}/counter", headers=auth("farmer_amina"),
                       json={"unit_price": 19000})
    assert late.status_code == 409, late.text
    assert late.json()["error"]["code"] == "quote_not_counterable"


def test_counter_requires_sent_status(client, auth):
    draft = _new_quote(client, auth).json()
    response = client.post(f"{QUOTES}/{draft['id']}/counter", headers=auth("farmer_amina"),
                           json={"unit_price": 18000})
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "quote_not_counterable"


# --------------------------------------------------------------------------- #
# reads, scoping and history
# --------------------------------------------------------------------------- #
def test_quote_visibility_is_scoped_to_parties(client, auth):
    quote_id = _sent_quote(client, auth)

    assert client.get(f"{QUOTES}/{quote_id}", headers=auth("buyer_a")).status_code == 200
    assert client.get(f"{QUOTES}/{quote_id}", headers=auth("farmer_amina")).status_code == 200
    assert client.get(f"{QUOTES}/{quote_id}", headers=auth("admin")).status_code == 200

    outsider = client.get(f"{QUOTES}/{quote_id}", headers=auth("buyer_b"))
    assert outsider.status_code == 403, outsider.text
    assert outsider.json()["error"]["code"] == "not_quote_party"

    assert client.get(f"{QUOTES}/does-not-exist", headers=auth("buyer_a")).status_code == 404
    assert client.get(f"{QUOTES}/{quote_id}/history", headers=auth("buyer_b")).status_code == 403


def test_quote_list_is_scoped_and_filterable(client, auth):
    quote_id = _sent_quote(client, auth)

    mine = client.get(QUOTES, headers=auth("buyer_a")).json()
    assert [item["id"] for item in mine["items"]] == [quote_id]
    assert mine["meta"]["total"] == 1

    assert client.get(QUOTES, headers=auth("buyer_b")).json()["items"] == []
    assert len(client.get(QUOTES, headers=auth("admin")).json()["items"]) == 1
    assert client.get(QUOTES, headers=auth("farmer_amina")).json()["meta"]["total"] == 1

    sent_only = client.get(QUOTES, headers=auth("buyer_a"), params={"status": "sent"}).json()
    assert [item["id"] for item in sent_only["items"]] == [quote_id]
    drafts = client.get(QUOTES, headers=auth("buyer_a"), params={"status": "draft"}).json()
    assert drafts["items"] == []


def test_quote_detail_includes_history(client, auth):
    quote_id = _sent_quote(client, auth)
    detail = client.get(f"{QUOTES}/{quote_id}", headers=auth("buyer_a"))
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["id"] == quote_id
    assert body["history"]["chain_root_quote_id"] == quote_id
    assert body["history"]["length"] == 1
    assert body["history"]["chain"][0]["id"] == quote_id
    assert body["is_expired"] is False

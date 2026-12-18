"""Response shaping helpers that keep personal data on a need-to-know basis.

Public profile endpoints (``/users/{id}``, ``/farmers/{id}``, ``/buyers/{id}``)
are readable by any signed-in user. Only the account owner and staff receive the
contact details (email, phone); everyone else gets a public summary so the
endpoints cannot be walked to harvest PII.
"""
from __future__ import annotations

from app.constants import ROLE_ADMIN, ROLE_SUPPORT
from app.models import User
from app.schemas.auth import PublicUserOut, UserPublic

_STAFF = {ROLE_ADMIN, ROLE_SUPPORT}


def can_see_contact(viewer: User | None, target_user_id: str) -> bool:
    """True when the viewer is the owner of the record or a staff member."""
    if viewer is None:
        return False
    return viewer.id == target_user_id or viewer.role in _STAFF


def public_user_view(target: User | None, viewer: User | None):
    """Full ``UserPublic`` for self/staff, ``PublicUserOut`` (no email/phone) for others."""
    if target is None:
        return None
    if can_see_contact(viewer, target.id):
        return UserPublic.model_validate(target)
    return PublicUserOut.model_validate(target)

"""Storage provider schemas.

The request contracts already live beside the logistics contracts in
``app.schemas.logistics``; they are re-exported here so storage-owning code and
tests can import from a storage-specific module without duplicating the fields.
"""
from __future__ import annotations

from app.schemas.logistics import StorageProviderCreate, StorageReserveRequest

__all__ = ["StorageProviderCreate", "StorageReserveRequest"]

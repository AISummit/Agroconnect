"""Pagination, filtering and sorting helpers shared by every list endpoint."""
from __future__ import annotations

from typing import Any, Generic, Sequence, TypeVar

from fastapi import Query
from pydantic import BaseModel, Field
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

T = TypeVar("T")

MAX_PER_PAGE = 100


class PageParams:
    def __init__(
        self,
        page: int = Query(1, ge=1, description="1-based page number"),
        per_page: int = Query(20, ge=1, le=MAX_PER_PAGE),
        sort: str | None = Query(None, description="Field to sort by"),
        order: str = Query("desc", pattern="^(asc|desc)$"),
    ):
        self.page = page
        self.per_page = per_page
        self.sort = sort
        self.order = order

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.per_page

    @property
    def limit(self) -> int:
        return self.per_page


class PageMeta(BaseModel):
    page: int
    per_page: int
    total: int
    pages: int
    has_next: bool
    has_prev: bool


class Page(BaseModel, Generic[T]):
    items: list[T]
    meta: PageMeta
    filters: dict[str, Any] = Field(default_factory=dict)


def page_meta(total: int, params: PageParams) -> PageMeta:
    pages = (total + params.per_page - 1) // params.per_page if params.per_page else 0
    return PageMeta(
        page=params.page,
        per_page=params.per_page,
        total=total,
        pages=pages,
        has_next=params.page < pages,
        has_prev=params.page > 1,
    )


def paginate_query(db: Session, stmt: Select, params: PageParams, *, count_stmt: Select | None = None) -> tuple[Sequence[Any], int]:
    count_source = count_stmt if count_stmt is not None else select(func.count()).select_from(stmt.order_by(None).subquery())
    total = int(db.execute(count_source).scalar() or 0)
    rows = db.execute(stmt.offset(params.offset).limit(params.limit)).scalars().all()
    return rows, total


def apply_sort(stmt: Select, model: Any, params: PageParams, allowed: dict[str, Any], default: str | None = None) -> Select:
    field = params.sort if params.sort in allowed else default
    if not field:
        return stmt
    column = allowed[field]
    return stmt.order_by(column.asc() if params.order == "asc" else column.desc())

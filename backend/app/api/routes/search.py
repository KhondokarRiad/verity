"""Hybrid keyword + semantic search with natural-language filters."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, viewer
from app.core.config import get_settings
from app.db.session import get_read_db
from app.schemas.api import InvoiceSummaryOut, SearchHit, SearchOut
from app.search.service import search as run_search

router = APIRouter(tags=["search"])


@router.get("/search", response_model=SearchOut,
            summary="Search documents and records. Understands filters such as 'over 5000 EUR', 'last month', "
                    "'needs review', 'duplicates', plus free text (keyword + semantic)")
def search(q: str = Query("", max_length=500), mode: Literal["hybrid", "keyword", "semantic"] = "hybrid",
           limit: int = Query(30, ge=1, le=100), _: CurrentUser = Depends(viewer),
           db: Session = Depends(get_read_db)) -> SearchOut:
    res = run_search(db, q.strip(), get_settings(), mode=mode, limit=limit)
    hits = []
    for r in res["results"]:
        inv = r.pop("invoice")
        hit = SearchHit(**r)
        if inv is not None:
            hit.invoice = InvoiceSummaryOut.model_validate(inv)
            hit.invoice.filename = r["filename"]
        hits.append(hit)
    return SearchOut(query=res["query"], mode=res["mode"], parsed=res["parsed"], results=hits, total=res["total"],
                     took_ms=res["took_ms"])

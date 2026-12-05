"""Activity-wide analytics and credit-billed AI commercial reports."""
from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.core.supabase import supabase
from app.services.oria_commerce_service import (
    CommerceAuthenticationError,
    CommerceError,
    verify_supabase_access_token,
)
from app.services.oria_commerce_activity_analytics_service import (
    get_owner_activity_summary,
)
from app.services.oria_commerce_service import OriaCommerceService
from app.services.oria_assistant_commercial_service import (
    generate_owner_commercial_report,
    get_owner_commercial_model_options,
    get_owner_commercial_report,
    list_owner_commercial_reports,
)

router = APIRouter(prefix="/commerce", tags=["ORIA Activity analytics"])


def authenticated_user(
    authorization: str | None = Header(default=None, alias="authorization"),
) -> str:
    try:
        return verify_supabase_access_token(supabase, authorization)
    except CommerceAuthenticationError as exc:
        raise HTTPException(
            status_code=401,
            detail="Authentification Supabase requise ou invalide.",
        ) from exc


def _run(call, *args, **kwargs):
    try:
        return call(*args, **kwargs)
    except CommerceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


class ActivityCommercialReportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_date: date
    end_date: date
    model: str = Field(min_length=1, max_length=100)


@router.get("/businesses/{business_id}/bilan/summary")
def activity_commercial_summary(
    business_id: UUID,
    start_date: date = Query(...),
    end_date: date = Query(...),
    compare: bool = Query(default=True),
    user_id: str = Depends(authenticated_user),
):
    summary = _run(
        get_owner_activity_summary,
        user_id,
        str(business_id),
        start_date,
        end_date,
        compare=compare,
    )
    return {"success": True, "summary": summary}


@router.get("/businesses/{business_id}/bilan/models")
def activity_commercial_models(
    business_id: UUID,
    user_id: str = Depends(authenticated_user),
):
    # Membership is validated without loading a full analytics snapshot.
    _run(OriaCommerceService(supabase).get_context, user_id, str(business_id))
    return get_owner_commercial_model_options(user_id)


@router.get("/businesses/{business_id}/bilan/reports")
def activity_commercial_reports(
    business_id: UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
    user_id: str = Depends(authenticated_user),
):
    reports = list_owner_commercial_reports(
        user_id,
        business_id=str(business_id),
        limit=limit,
        offset=offset,
    )
    return {"success": True, "reports": reports}


@router.post("/businesses/{business_id}/bilan/reports", status_code=201)
async def activity_generate_commercial_report(
    business_id: UUID,
    body: ActivityCommercialReportBody,
    user_id: str = Depends(authenticated_user),
):
    summary = _run(
        get_owner_activity_summary,
        user_id,
        str(business_id),
        body.start_date,
        body.end_date,
        compare=True,
    )
    return await generate_owner_commercial_report(
        user_id,
        start_date=body.start_date.isoformat(),
        end_date=body.end_date.isoformat(),
        model=body.model,
        assistant_id=None,
        business_id=str(business_id),
        source_snapshot=summary,
    )


@router.get("/businesses/{business_id}/bilan/reports/{report_id}")
def activity_get_commercial_report(
    business_id: UUID,
    report_id: UUID,
    user_id: str = Depends(authenticated_user),
):
    report = get_owner_commercial_report(
        user_id,
        str(report_id),
        business_id=str(business_id),
    )
    return {"success": True, "report": report}

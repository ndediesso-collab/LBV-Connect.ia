"""Activity-wide ORIA Activité commercial balance and billed AI interpretation."""
from __future__ import annotations

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.core.supabase import supabase
from app.services.oria_commerce_service import (
    CommerceAuthenticationError,
    CommerceError,
    verify_supabase_access_token,
)
from app.services.oria_commerce_commercial_service import OriaCommerceCommercialService

router = APIRouter(prefix="/commerce", tags=["ORIA Activity commercial balance"])
commercial_service = OriaCommerceCommercialService(supabase)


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


class CommercialReportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_date: date
    end_date: date
    model: str = Field(min_length=1, max_length=120)


@router.get("/businesses/{business_id}/commercial/summary")
def activity_commercial_summary(
    business_id: UUID,
    start_date: date = Query(...),
    end_date: date = Query(...),
    compare: bool = Query(default=True),
    user_id: str = Depends(authenticated_user),
):
    summary = _run(
        commercial_service.get_summary,
        user_id,
        str(business_id),
        start_date=start_date.isoformat(),
        end_date=end_date.isoformat(),
        compare=compare,
    )
    return {"success": True, "summary": summary}


@router.get("/businesses/{business_id}/commercial/models")
def activity_commercial_models(
    business_id: UUID,
    user_id: str = Depends(authenticated_user),
):
    return _run(commercial_service.model_options, user_id, str(business_id))


@router.get("/businesses/{business_id}/commercial/reports")
def list_activity_commercial_reports(
    business_id: UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
    user_id: str = Depends(authenticated_user),
):
    reports = _run(
        commercial_service.list_reports,
        user_id,
        str(business_id),
        limit=limit,
        offset=offset,
    )
    return {"success": True, "reports": reports}


@router.post("/businesses/{business_id}/commercial/reports", status_code=201)
async def generate_activity_commercial_report(
    business_id: UUID,
    body: CommercialReportBody,
    user_id: str = Depends(authenticated_user),
):
    try:
        return await commercial_service.generate_report(
            user_id,
            str(business_id),
            start_date=body.start_date.isoformat(),
            end_date=body.end_date.isoformat(),
            model=body.model,
        )
    except CommerceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.get("/businesses/{business_id}/commercial/reports/{report_id}")
def get_activity_commercial_report(
    business_id: UUID,
    report_id: UUID,
    user_id: str = Depends(authenticated_user),
):
    report = _run(
        commercial_service.get_report,
        user_id,
        str(business_id),
        str(report_id),
    )
    return {"success": True, "report": report}

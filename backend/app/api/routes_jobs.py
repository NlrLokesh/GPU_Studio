"""Job submission, inspection, and parallel fanout endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from app.core.contracts import FanoutRequest, FanoutResponse, JobSubmitRequest, JobView

router = APIRouter(prefix="/v1", tags=["jobs"])


@router.get("/jobs", response_model=list[JobView])
def list_jobs(
    request: Request,
    project_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[JobView]:
    return request.app.state.repo.list_jobs(project_id=project_id, limit=limit)


@router.post("/jobs", response_model=JobView)
async def submit_job(body: JobSubmitRequest, request: Request) -> JobView:
    gateway = request.app.state.router
    try:
        return await gateway.submit_job(body)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/jobs/{job_id}", response_model=JobView)
def get_job(job_id: str, request: Request) -> JobView:
    job = request.app.state.repo.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    return job


@router.post("/fanout", response_model=FanoutResponse)
async def submit_fanout(body: FanoutRequest, request: Request) -> FanoutResponse:
    gateway = request.app.state.router
    try:
        return await gateway.submit_fanout(body)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

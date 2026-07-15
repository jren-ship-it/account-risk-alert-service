from fastapi import FastAPI, HTTPException, Request

from app.config import load_settings
from app.db import configure_database
from app.schemas import RunRequest
from app.service import RunFailedError, RunNotFoundError, RunService

settings = load_settings()
engine, SessionLocal = configure_database(settings)

app = FastAPI(title="Risk Alert Service")
app.state.run_service = RunService(settings, SessionLocal)

@app.get("/health")
def health():
    return {"ok": True}

@app.post("/runs")
def create_run(req: RunRequest, request: Request):
    try:
        run_id = request.app.state.run_service.create_run(
            req.source_uri,
            req.month,
            req.dry_run,
        )
    except RunFailedError as exc:
        raise HTTPException(
            status_code=500,
            detail={"run_id": exc.run_id, "error": str(exc)},
        ) from exc
    return {"run_id": run_id}

@app.get("/runs/{run_id}")
def get_run(run_id: str, request: Request):
    try:
        return request.app.state.run_service.get_run(run_id)
    except RunNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Run not found") from exc

@app.post("/preview")
def preview(req: RunRequest, request: Request):
    return request.app.state.run_service.preview(req.source_uri, req.month)

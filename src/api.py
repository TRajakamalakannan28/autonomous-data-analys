from fastapi import FastAPI, UploadFile, File, HTTPException, Header, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from pathlib import Path
import os
import tempfile
import shutil
import time
import json
import asyncio
import threading
from typing import Dict, Any, List, Optional

from src.data_engine import DataEngine
from src.agent_graph import DataAnalystAgent
from src.logger import get_logger
from src.metrics import metrics_tracker

logger = get_logger("api")

app = FastAPI(
    title="Autonomous Data Analyst Agent API (v3.1)",
    description="Enterprise-grade REST API with multi-table DuckDB storage, auto-schema JOIN detection, live SSE streaming, and /metrics observability.",
    version="3.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

engine = DataEngine()
profiles: Dict[str, Dict[str, Any]] = {}
CHART_PATH = Path("outputs/latest_chart.html")
FRONTEND_PATH = Path("frontend/index.html")
ALLOWED_EXT = {".csv", ".xlsx", ".xls", ".parquet"}
API_KEY = os.getenv("APP_API_KEY", "").strip()


# --- Auth Dependency (Optional: enforces X-API-Key only if APP_API_KEY is set in .env) ---
def verify_api_key(x_api_key: Optional[str] = Header(default=None)):
    if API_KEY and x_api_key != API_KEY:
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key header.")


# --- Pydantic Schemas ---
class AnalyzeRequest(BaseModel):
    table_name: str = Field(..., description="Primary DuckDB table name")
    question: str = Field(..., min_length=5, description="Business question in plain English")
    max_turns: int = Field(default=6, ge=1, le=10)


class AnalyzeResponse(BaseModel):
    table_name: str
    answer: str
    turns_used: int
    trace: List[Dict[str, Any]]
    chart_available: bool
    chart_url: Optional[str] = None


# --- Helpers ---
def _ingest_uploaded_file(file: UploadFile) -> Dict[str, Any]:
    suffix = Path(file.filename).suffix.lower()
    if suffix not in ALLOWED_EXT:
        logger.warning(
            "Rejected unsupported file upload",
            extra={"extra_data": {"event": "upload_rejected", "filename": file.filename, "ext": suffix}},
        )
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file format: {suffix}. Allowed: {', '.join(ALLOWED_EXT)}",
        )

    table_name = Path(file.filename).stem.replace(" ", "_").lower()
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        shutil.copyfileobj(file.file, tmp)
        tmp_path = tmp.name

    safe_table = engine.load_file(tmp_path, table_name=table_name)
    profile = engine.generate_privacy_safe_profile(safe_table)
    profiles[safe_table] = profile
    return {"table_name": safe_table, "profile": profile}


def _sse_event(event: str, data: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


# --- Endpoints ---
@app.get("/", include_in_schema=False)
def serve_frontend():
    """Serves the decoupled custom dashboard directly at the root URL."""
    if not FRONTEND_PATH.exists():
        raise HTTPException(status_code=404, detail="Frontend index.html not found.")
    return FileResponse(path=FRONTEND_PATH, media_type="text/html")


@app.get("/health", tags=["System"])
def health_check():
    """Production health check endpoint."""
    return {
        "status": "healthy",
        "version": "3.1.0",
        "loaded_tables": engine.tables,
        "relationships_count": len(engine.detect_relationships()),
    }


@app.get("/metrics", tags=["System"])
def get_metrics():
    """Returns live API request counts, average latency, token usage, and estimated cost."""
    return metrics_tracker.snapshot()


@app.post("/upload", tags=["Data Ingestion"], dependencies=[Depends(verify_api_key)])
async def upload_dataset(file: UploadFile = File(...)):
    """Uploads a single CSV, Excel, or Parquet file into DuckDB and returns its profile + relationships."""
    start_time = time.perf_counter()
    try:
        result = _ingest_uploaded_file(file)
        relationships = engine.detect_relationships()
        elapsed = round(time.perf_counter() - start_time, 2)

        logger.info(
            "Dataset uploaded and profiled",
            extra={
                "extra_data": {
                    "event": "upload",
                    "table_name": result["table_name"],
                    "rows": result["profile"].get("total_rows"),
                    "columns": result["profile"].get("total_columns"),
                    "relationships_found": len(relationships),
                    "latency_sec": elapsed,
                }
            },
        )
        return {
            "status": "success",
            "table_name": result["table_name"],
            "privacy_safe_profile": result["profile"],
            "relationships": relationships,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            "Failed to load dataset",
            extra={"extra_data": {"event": "upload_error", "filename": file.filename, "error": str(e)}},
        )
        raise HTTPException(status_code=500, detail=f"Failed to load dataset: {str(e)}")


@app.post("/upload-multiple", tags=["Data Ingestion"], dependencies=[Depends(verify_api_key)])
async def upload_multiple_datasets(files: List[UploadFile] = File(...)):
    """Uploads multiple files into DuckDB and auto-detects JOIN relationships across them."""
    start_time = time.perf_counter()
    ingested = []
    try:
        for file in files:
            res = _ingest_uploaded_file(file)
            ingested.append(res["table_name"])

        relationships = engine.detect_relationships()
        elapsed = round(time.perf_counter() - start_time, 2)

        logger.info(
            "Multiple datasets uploaded",
            extra={
                "extra_data": {
                    "event": "upload_multiple",
                    "tables": ingested,
                    "relationships_found": len(relationships),
                    "latency_sec": elapsed,
                }
            },
        )
        return {
            "status": "success",
            "loaded_tables": ingested,
            "relationships": relationships,
            "profiles": {t: profiles[t] for t in ingested},
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            "Failed to load multiple datasets",
            extra={"extra_data": {"event": "upload_multiple_error", "error": str(e)}},
        )
        raise HTTPException(status_code=500, detail=f"Failed to load datasets: {str(e)}")


@app.get("/tables", tags=["Data Ingestion"])
def list_tables():
    """Lists all loaded tables, profiles, and auto-detected JOIN relationships."""
    return {
        "tables": engine.tables,
        "profiles": profiles,
        "relationships": engine.detect_relationships(),
    }


@app.get("/relationships", tags=["Data Ingestion"])
def get_relationships():
    """Returns auto-detected JOIN keys across all loaded DuckDB tables."""
    return {
        "loaded_tables": engine.tables,
        "relationships": engine.detect_relationships(),
    }


@app.post("/analyze", response_model=AnalyzeResponse, tags=["AI Agent"], dependencies=[Depends(verify_api_key)])
def run_analysis(payload: AnalyzeRequest):
    """Runs the Autonomous Data Analyst Agent on the loaded DuckDB tables."""
    if payload.table_name not in engine.tables:
        raise HTTPException(
            status_code=404,
            detail=f"Table '{payload.table_name}' not found. Upload it first via /upload.",
        )

    if CHART_PATH.exists():
        CHART_PATH.unlink()

    start_time = time.perf_counter()
    try:
        agent = DataAnalystAgent(
            engine=engine,
            active_table=payload.table_name,
            max_turns=payload.max_turns,
        )
        result = agent.run(payload.question)
        chart_exists = CHART_PATH.exists()
        elapsed = round(time.perf_counter() - start_time, 2)

        metrics_tracker.record_request(
            latency_sec=elapsed,
            success=True,
            input_tokens=result.get("input_tokens", 0),
            output_tokens=result.get("output_tokens", 0),
        )

        logger.info(
            "Analysis completed",
            extra={
                "extra_data": {
                    "event": "analyze",
                    "table_name": payload.table_name,
                    "turns_used": result["turns_used"],
                    "tool_calls": len(result["trace"]),
                    "chart_generated": chart_exists,
                    "latency_sec": elapsed,
                }
            },
        )

        return AnalyzeResponse(
            table_name=payload.table_name,
            answer=result["answer"],
            turns_used=result["turns_used"],
            trace=result["trace"],
            chart_available=chart_exists,
            chart_url="/chart/latest" if chart_exists else None,
        )
    except Exception as e:
        elapsed = round(time.perf_counter() - start_time, 2)
        metrics_tracker.record_request(latency_sec=elapsed, success=False)
        logger.error(
            "Agent execution failed",
            extra={"extra_data": {"event": "analyze_error", "table_name": payload.table_name, "error": str(e)}},
        )
        raise HTTPException(status_code=500, detail=f"Agent execution failed: {str(e)}")


@app.post("/analyze/stream", tags=["AI Agent"], dependencies=[Depends(verify_api_key)])
async def run_analysis_stream(payload: AnalyzeRequest):
    """Streams live Server-Sent Events (SSE) for agent progress, tool trace, and final answer."""
    if payload.table_name not in engine.tables:
        raise HTTPException(
            status_code=404,
            detail=f"Table '{payload.table_name}' not found. Upload it first via /upload.",
        )

    if CHART_PATH.exists():
        CHART_PATH.unlink()

    async def event_generator():
        start_time = time.perf_counter()
        result_holder: Dict[str, Any] = {}
        error_holder: Dict[str, str] = {}

        def _worker():
            try:
                agent = DataAnalystAgent(
                    engine=engine,
                    active_table=payload.table_name,
                    max_turns=payload.max_turns,
                )
                result_holder["data"] = agent.run(payload.question)
            except Exception as exc:
                error_holder["error"] = str(exc)

        yield _sse_event(
            "status",
            {
                "stage": "started",
                "message": f"Analyzing '{payload.table_name}' with {len(engine.tables)} loaded table(s)...",
            },
        )

        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()

        while thread.is_alive():
            await asyncio.sleep(1.5)
            elapsed = round(time.perf_counter() - start_time, 1)
            yield _sse_event(
                "heartbeat",
                {"elapsed_sec": elapsed, "message": "Agent running SQL / Python loop..."},
            )

        thread.join()
        elapsed = round(time.perf_counter() - start_time, 2)

        if "error" in error_holder:
            metrics_tracker.record_request(latency_sec=elapsed, success=False)
            yield _sse_event("error", {"message": error_holder["error"]})
            return

        result = result_holder["data"]
        metrics_tracker.record_request(
            latency_sec=elapsed,
            success=True,
            input_tokens=result.get("input_tokens", 0),
            output_tokens=result.get("output_tokens", 0),
        )

        for step_idx, step in enumerate(result.get("trace", []), start=1):
            yield _sse_event("trace_step", {"step": step_idx, "data": step})

        chart_exists = CHART_PATH.exists()
        yield _sse_event(
            "complete",
            {
                "table_name": payload.table_name,
                "answer": result["answer"],
                "turns_used": result["turns_used"],
                "latency_sec": elapsed,
                "chart_available": chart_exists,
                "chart_url": "/chart/latest" if chart_exists else None,
            },
        )

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.get("/chart/latest", tags=["Visualization"])
def get_latest_chart():
    """Serves the latest generated interactive Plotly HTML chart."""
    if not CHART_PATH.exists():
        raise HTTPException(status_code=404, detail="No chart generated yet.")
    return FileResponse(path=CHART_PATH, media_type="text/html")

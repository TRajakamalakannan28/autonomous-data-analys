from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from pathlib import Path
import tempfile
import shutil
import time
from typing import Dict, Any, List, Optional

from src.data_engine import DataEngine
from src.agent_graph import DataAnalystAgent
from src.logger import get_logger

logger = get_logger("api")

app = FastAPI(
    title="Autonomous Data Analyst Agent API",
    description="Production-grade REST API for privacy-safe DuckDB profiling, read-only SQL, sandboxed Python execution, and self-healing AI analytics.",
    version="1.0.0",
)

# Enable CORS so any frontend (React/Next.js/Web App) can connect
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Single session engine (in production, map session_id -> engine)
engine = DataEngine()
profiles: Dict[str, Dict[str, Any]] = {}
CHART_PATH = Path("outputs/latest_chart.html")
FRONTEND_PATH = Path("frontend/index.html")


# --- Pydantic Schemas ---
class AnalyzeRequest(BaseModel):
    table_name: str = Field(..., description="Loaded DuckDB table name")
    question: str = Field(..., min_length=5, description="Business question in plain English")
    max_turns: int = Field(default=6, ge=1, le=10)


class AnalyzeResponse(BaseModel):
    table_name: str
    answer: str
    turns_used: int
    trace: List[Dict[str, Any]]
    chart_available: bool
    chart_url: Optional[str] = None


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
    return {"status": "healthy", "loaded_tables": engine.tables}


@app.post("/upload", tags=["Data Ingestion"])
async def upload_dataset(file: UploadFile = File(...)):
    """Uploads a CSV, Excel, or Parquet file, loads it into DuckDB, and returns a privacy-safe profile."""
    allowed_ext = {".csv", ".xlsx", ".xls", ".parquet"}
    suffix = Path(file.filename).suffix.lower()
    if suffix not in allowed_ext:
        logger.warning(
            "Rejected unsupported file upload",
            extra={"extra_data": {"event": "upload_rejected", "filename": file.filename, "ext": suffix}},
        )
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file format: {suffix}. Allowed: {', '.join(allowed_ext)}",
        )

    table_name = Path(file.filename).stem.replace(" ", "_").lower()

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        shutil.copyfileobj(file.file, tmp)
        tmp_path = tmp.name

    start_time = time.perf_counter()
    try:
        safe_table = engine.load_file(tmp_path, table_name=table_name)
        profile = engine.generate_privacy_safe_profile(safe_table)
        profiles[safe_table] = profile
        elapsed = round(time.perf_counter() - start_time, 2)

        logger.info(
            "Dataset uploaded and profiled",
            extra={
                "extra_data": {
                    "event": "upload",
                    "table_name": safe_table,
                    "rows": profile.get("total_rows"),
                    "columns": profile.get("total_columns"),
                    "latency_sec": elapsed,
                }
            },
        )
        return {
            "status": "success",
            "table_name": safe_table,
            "privacy_safe_profile": profile,
        }
    except Exception as e:
        logger.error(
            "Failed to load dataset",
            extra={"extra_data": {"event": "upload_error", "filename": file.filename, "error": str(e)}},
        )
        raise HTTPException(status_code=500, detail=f"Failed to load dataset: {str(e)}")


@app.get("/tables", tags=["Data Ingestion"])
def list_tables():
    """Lists all loaded tables and their metadata."""
    return {"tables": engine.tables, "profiles": profiles}


@app.post("/analyze", response_model=AnalyzeResponse, tags=["AI Agent"])
def run_analysis(payload: AnalyzeRequest):
    """Runs the Autonomous Data Analyst Agent on the specified table."""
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
        logger.error(
            "Agent execution failed",
            extra={"extra_data": {"event": "analyze_error", "table_name": payload.table_name, "error": str(e)}},
        )
        raise HTTPException(status_code=500, detail=f"Agent execution failed: {str(e)}")


@app.get("/chart/latest", tags=["Visualization"])
def get_latest_chart():
    """Serves the latest generated interactive Plotly HTML chart."""
    if not CHART_PATH.exists():
        raise HTTPException(status_code=404, detail="No chart generated yet.")
    return FileResponse(path=CHART_PATH, media_type="text/html")

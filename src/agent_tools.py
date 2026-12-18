import subprocess
import sys
import tempfile
import json
from pathlib import Path
from typing import Dict, Any
from src.data_engine import DataEngine

OUTPUT_DIR = Path("outputs")
OUTPUT_DIR.mkdir(exist_ok=True)


class AgentTools:
    """Provides safe, sandboxed tools for the Autonomous Data Analytics Agent."""

    def __init__(self, engine: DataEngine, active_table: str = "dataset"):
        self.engine = engine
        self.active_table = active_table

    def run_sql_query(self, query: str) -> Dict[str, Any]:
        """Executes a read-only SQL query against DuckDB and returns results as JSON."""
        try:
            df = self.engine.execute_read_only_query(query)
            preview = df.head(50).to_dict(orient="records")
            return {
                "status": "success",
                "row_count": len(df),
                "columns": list(df.columns),
                "data": preview,
                "truncated": len(df) > 50,
            }
        except Exception as e:
            return {
                "status": "error",
                "error_type": type(e).__name__,
                "error_message": str(e),
                "hint": "Fix the SQL syntax or use only SELECT/WITH read-only queries.",
            }

    def run_python_analysis(self, code: str, timeout_sec: int = 15) -> Dict[str, Any]:
        """
        Runs Python analysis/charting code in an isolated subprocess.
        The current DuckDB table is exported as a temporary CSV so the script can load it as `df`.
        """
        blocked_keywords = ["os.system", "subprocess", "shutil.rmtree", "open('/", "socket"]
        for kw in blocked_keywords:
            if kw in code:
                return {
                    "status": "error",
                    "error_type": "SecurityError",
                    "error_message": f"Blocked unsafe operation: {kw}",
                }

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_csv = Path(tmpdir) / "data.csv"
            script_path = Path(tmpdir) / "analysis.py"

            cur = self.engine.conn.cursor()
            try:
                df = cur.execute(f"SELECT * FROM {self.active_table}").df()
            finally:
                cur.close()
            df.to_csv(tmp_csv, index=False)

            wrapped_code = f"""
import pandas as pd
import numpy as np
import scipy.stats as stats
import plotly.express as px
import plotly.graph_objects as go
from pathlib import Path

OUTPUT_DIR = Path(r"{OUTPUT_DIR.resolve()}")
df = pd.read_csv(r"{tmp_csv.resolve()}")

# --- Agent Code Start ---
{code}
# --- Agent Code End ---
"""
            script_path.write_text(wrapped_code, encoding="utf-8")

            try:
                result = subprocess.run(
                    [sys.executable, str(script_path)],
                    capture_output=True,
                    text=True,
                    timeout=timeout_sec,
                )
                if result.returncode == 0:
                    return {
                        "status": "success",
                        "stdout": result.stdout.strip(),
                    }
                else:
                    return {
                        "status": "error",
                        "error_type": "RuntimeError",
                        "error_message": result.stderr.strip(),
                        "hint": "Inspect the traceback, fix the Python code, and retry.",
                    }
            except subprocess.TimeoutExpired:
                return {
                    "status": "error",
                    "error_type": "TimeoutError",
                    "error_message": f"Execution exceeded {timeout_sec} seconds.",
                }

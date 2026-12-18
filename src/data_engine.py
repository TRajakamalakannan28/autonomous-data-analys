import duckdb
import pandas as pd
import json
from pathlib import Path
from typing import Dict, Any, List


class DataEngine:
    """Handles fast data ingestion into DuckDB and privacy-safe schema profiling."""

    def __init__(self, db_path: str = ":memory:"):
        # Using in-memory DuckDB for speed and clean session isolation
        self.con = duckdb.connect(database=db_path)
        self.tables: List[str] = []

    def load_file(self, file_path: str, table_name: str = "dataset") -> str:
        """Loads a CSV, Excel, or Parquet file into DuckDB as a queryable table."""
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        ext = path.suffix.lower()
        safe_table = "".join(c if c.isalnum() or c == "_" else "_" for c in table_name)
        if not safe_table or safe_table[0].isdigit():
            safe_table = f"t_{safe_table}"

        if ext == ".csv":
            self.con.execute(
                f"CREATE OR REPLACE TABLE {safe_table} AS SELECT * FROM read_csv_auto('{path.as_posix()}')"
            )
        elif ext in [".xlsx", ".xls"]:
            df = pd.read_excel(path)
            self.con.register("temp_df", df)
            self.con.execute(
                f"CREATE OR REPLACE TABLE {safe_table} AS SELECT * FROM temp_df"
            )
            self.con.unregister("temp_df")
        elif ext == ".parquet":
            self.con.execute(
                f"CREATE OR REPLACE TABLE {safe_table} AS SELECT * FROM read_parquet('{path.as_posix()}')"
            )
        else:
            raise ValueError(f"Unsupported file type: {ext}. Use CSV, Excel, or Parquet.")

        if safe_table not in self.tables:
            self.tables.append(safe_table)

        return safe_table

    def generate_privacy_safe_profile(self, table_name: str) -> Dict[str, Any]:
        """
        Generates a metadata-only profile (NO raw rows exposed) for the LLM.
        This ensures client data privacy while giving the agent full schema awareness.
        """
        if table_name not in self.tables:
            raise ValueError(f"Table '{table_name}' not loaded.")

        # Row count
        total_rows = self.con.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]

        # Column schema
        schema_df = self.con.execute(f"DESCRIBE {table_name}").df()

        columns_profile = []
        for _, row in schema_df.iterrows():
            col_name = row["column_name"]
            col_type = row["column_type"]
            quoted_col = f'"{col_name}"'

            # Null count & distinct count
            null_count, distinct_count = self.con.execute(
                f"""
                SELECT 
                    COUNT(*) - COUNT({quoted_col}) AS null_cnt,
                    COUNT(DISTINCT {quoted_col}) AS distinct_cnt
                FROM {table_name}
                """
            ).fetchone()

            null_pct = round((null_count / total_rows) * 100, 2) if total_rows > 0 else 0.0

            col_info: Dict[str, Any] = {
                "column": col_name,
                "dtype": col_type,
                "null_count": int(null_count),
                "null_pct": null_pct,
                "distinct_count": int(distinct_count),
            }

            # Add summary stats for numeric columns (still NO raw rows!)
            if any(t in col_type.upper() for t in ["INT", "DOUBLE", "FLOAT", "DECIMAL", "BIGINT"]):
                stats = self.con.execute(
                    f"""
                    SELECT 
                        MIN({quoted_col}), MAX({quoted_col}), 
                        AVG({quoted_col}), MEDIAN({quoted_col})
                    FROM {table_name}
                    """
                ).fetchone()
                col_info["stats"] = {
                    "min": float(stats[0]) if stats[0] is not None else None,
                    "max": float(stats[1]) if stats[1] is not None else None,
                    "mean": round(float(stats[2]), 2) if stats[2] is not None else None,
                    "median": round(float(stats[3]), 2) if stats[3] is not None else None,
                }

            # For low-cardinality categorical columns, share only the category labels
            elif col_type.upper() in ["VARCHAR", "TEXT"] and distinct_count <= 10:
                cats = self.con.execute(
                    f"SELECT DISTINCT {quoted_col} FROM {table_name} WHERE {quoted_col} IS NOT NULL LIMIT 10"
                ).fetchall()
                col_info["categories"] = [str(c[0]) for c in cats]

            columns_profile.append(col_info)

        return {
            "table_name": table_name,
            "total_rows": int(total_rows),
            "total_columns": len(columns_profile),
            "columns": columns_profile,
        }

    def execute_read_only_sql(self, query: str) -> pd.DataFrame:
        """Executes a SQL query strictly in read-only SELECT/WITH mode."""
        cleaned = query.strip().lstrip(";").upper()
        if not (cleaned.startswith("SELECT") or cleaned.startswith("WITH")):
            raise PermissionError("Security Block: Only SELECT or WITH (read-only) queries are allowed.")

        forbidden = ["DROP ", "DELETE ", "UPDATE ", "INSERT ", "ALTER ", "TRUNCATE ", "CREATE "]
        if any(word in cleaned for word in forbidden):
            raise PermissionError("Security Block: Modifying database operations are strictly prohibited.")

        return self.con.execute(query).df()


if __name__ == "__main__":
    import tempfile

    sample_data = pd.DataFrame({
        "order_id": [1, 2, 3, 4],
        "region": ["Chennai", "Bangalore", "Chennai", "Madurai"],
        "sales": [1200.5, 850.0, 2300.0, None],
        "status": ["Completed", "Completed", "Cancelled", "Completed"],
    })
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as tmp:
        sample_data.to_csv(tmp.name, index=False)
        engine = DataEngine()
        engine.load_file(tmp.name, "01_sales_orders")
        profile = engine.generate_privacy_safe_profile("t_01_sales_orders")
        print(json.dumps(profile, indent=2))

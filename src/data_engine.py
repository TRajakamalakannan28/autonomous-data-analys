import duckdb
import pandas as pd
import re
from pathlib import Path
from typing import Dict, Any, List


class DataEngine:
    def __init__(self, db_path: str = ":memory:"):
        """Initializes an in-memory DuckDB instance for fast, local SQL analytics."""
        self.conn = duckdb.connect(database=db_path)
        self.con = self.conn  # Backward-compatible alias for agent_graph.py
        self.tables: List[str] = []

    def _sanitize_table_name(self, name: str) -> str:
        """Creates a SQL-safe table name."""
        clean = re.sub(r"[^a-zA-Z0-9_]", "_", name.lower()).strip("_")
        if not clean or clean[0].isdigit():
            clean = f"t_{clean}"
        return clean

    def load_file(self, file_path: str, table_name: str = None) -> str:
        """Loads a CSV, Excel, or Parquet file into DuckDB using an isolated cursor."""
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        raw_name = table_name or path.stem
        safe_table = self._sanitize_table_name(raw_name)
        suffix = path.suffix.lower()

        if suffix == ".csv":
            df = pd.read_csv(path)
        elif suffix in (".xlsx", ".xls"):
            df = pd.read_excel(path)
        elif suffix == ".parquet":
            df = pd.read_parquet(path)
        else:
            raise ValueError(f"Unsupported file format: {suffix}")

        # Isolated cursor prevents DuckDB "Resource In Use Error"
        cur = self.conn.cursor()
        try:
            cur.register("_tmp_df", df)
            cur.execute(f"CREATE OR REPLACE TABLE {safe_table} AS SELECT * FROM _tmp_df")
            cur.unregister("_tmp_df")
        finally:
            cur.close()

        if safe_table not in self.tables:
            self.tables.append(safe_table)

        return safe_table

    def generate_privacy_safe_profile(self, table_name: str) -> Dict[str, Any]:
        """Generates a schema-only profile (no raw rows exposed to LLM)."""
        if table_name not in self.tables:
            raise ValueError(f"Table '{table_name}' is not loaded.")

        cur = self.conn.cursor()
        try:
            total_rows = cur.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]
            cols_info = cur.execute(f"DESCRIBE {table_name}").fetchall()

            columns_profile = []
            for col_name, col_type, *_ in cols_info:
                null_count = cur.execute(
                    f'SELECT COUNT(*) FROM {table_name} WHERE "{col_name}" IS NULL'
                ).fetchone()[0]
                null_pct = round((null_count / total_rows) * 100, 2) if total_rows > 0 else 0.0

                distinct_count = cur.execute(
                    f'SELECT COUNT(DISTINCT "{col_name}") FROM {table_name}'
                ).fetchone()[0]

                col_meta: Dict[str, Any] = {
                    "column": col_name,
                    "dtype": col_type,
                    "null_count": null_count,
                    "null_pct": null_pct,
                    "distinct_count": distinct_count,
                }

                # Low-cardinality categorical preview
                if any(t in col_type.upper() for t in ("VARCHAR", "TEXT", "STRING", "CHAR")) and 0 < distinct_count <= 15:
                    vals = cur.execute(
                        f'SELECT DISTINCT "{col_name}" FROM {table_name} WHERE "{col_name}" IS NOT NULL LIMIT 15'
                    ).fetchall()
                    col_meta["sample_categories"] = [v[0] for v in vals]

                # Numeric summary stats
                if any(t in col_type.upper() for t in ("INT", "DOUBLE", "FLOAT", "DECIMAL", "BIGINT")):
                    stats = cur.execute(
                        f'SELECT MIN("{col_name}"), MAX("{col_name}"), AVG("{col_name}") FROM {table_name}'
                    ).fetchone()
                    col_meta["min"] = stats[0]
                    col_meta["max"] = stats[1]
                    col_meta["mean"] = round(stats[2], 2) if stats[2] is not None else None

                columns_profile.append(col_meta)
        finally:
            cur.close()

        return {
            "table_name": table_name,
            "total_rows": total_rows,
            "total_columns": len(cols_info),
            "columns": columns_profile,
        }

    def detect_relationships(self) -> List[Dict[str, str]]:
        """Automatically detects potential JOIN keys across all loaded DuckDB tables."""
        if len(self.tables) < 2:
            return []

        relationships = []
        table_schemas: Dict[str, Dict[str, tuple]] = {}

        cur = self.conn.cursor()
        try:
            for table in self.tables:
                cols_info = cur.execute(f"DESCRIBE {table}").fetchall()
                table_schemas[table] = {
                    row[0].lower(): (row[0], row[1]) for row in cols_info
                }
        finally:
            cur.close()

        table_list = list(table_schemas.keys())
        for i in range(len(table_list)):
            for j in range(i + 1, len(table_list)):
                t1, t2 = table_list[i], table_list[j]
                common_cols = set(table_schemas[t1].keys()).intersection(
                    set(table_schemas[t2].keys())
                )
                for col_lower in common_cols:
                    if any(k in col_lower for k in ("id", "sku", "code", "key", "name")):
                        orig_c1, type1 = table_schemas[t1][col_lower]
                        orig_c2, type2 = table_schemas[t2][col_lower]
                        relationships.append({
                            "left_table": t1,
                            "left_column": orig_c1,
                            "right_table": t2,
                            "right_column": orig_c2,
                            "match_type": f"{type1} <-> {type2}",
                        })
        return relationships

    def get_multi_table_context(self) -> Dict[str, Any]:
        """Returns all table schemas and auto-detected JOIN relationships for the AI agent."""
        return {
            "tables": self.tables,
            "profiles": {t: self.generate_privacy_safe_profile(t) for t in self.tables},
            "relationships": self.detect_relationships(),
        }

    def execute_read_only_query(self, query: str) -> pd.DataFrame:
        """Executes strictly read-only SQL queries (SELECT / WITH) using an isolated cursor."""
        cleaned = query.strip().lstrip(";").strip()
        upper_q = cleaned.upper()

        if not (upper_q.startswith("SELECT") or upper_q.startswith("WITH")):
            raise ValueError("Security Error: Only SELECT or WITH read-only queries are allowed.")

        blocked = ("DROP ", "DELETE ", "UPDATE ", "INSERT ", "ALTER ", "TRUNCATE ", "CREATE ")
        for word in blocked:
            if word in upper_q:
                raise ValueError(f"Security Error: Blocked keyword '{word.strip()}' detected.")

        cur = self.conn.cursor()
        try:
            return cur.execute(cleaned).df()
        finally:
            cur.close()

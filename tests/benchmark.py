import json
import time
from pathlib import Path
from typing import Dict, Any, List
import requests

BASE_URL = "http://127.0.0.1:8000"
DATA_DIR = Path("data")
OUTPUT_REPORT = Path("outputs/eval_report.json")


def get_available_csvs() -> List[Path]:
    """Finds CSV files inside data/ folder for multi-table evaluation."""
    if not DATA_DIR.exists():
        return []
    return sorted(DATA_DIR.glob("*.csv"))


def upload_tables(csv_files: List[Path]) -> Dict[str, Any]:
    """Uploads all CSV files via /upload-multiple."""
    files_payload = [
        ("files", (p.name, open(p, "rb"), "text/csv")) for p in csv_files
    ]
    try:
        resp = requests.post(f"{BASE_URL}/upload-multiple", files=files_payload, timeout=60)
        resp.raise_for_status()
        return resp.json()
    finally:
        for _, (_, fh, _) in files_payload:
            fh.close()


def run_benchmark():
    print("=" * 60)
    print("🚀 AUTONOMOUS DATA ANALYST AGENT — V2.2 EVAL BENCHMARK")
    print("=" * 60)

    # 1. Health check
    try:
        health = requests.get(f"{BASE_URL}/health", timeout=5).json()
        print(f"✅ Server healthy | Version: {health.get('version')}")
    except Exception as e:
        print(f"❌ Server not reachable at {BASE_URL}. Start uvicorn first!\nError: {e}")
        return

    # 2. Upload CSVs
    csv_files = get_available_csvs()
    if not csv_files:
        print("❌ No CSV files found in data/ folder. Add your CSVs and retry.")
        return

    print(f"📂 Uploading {len(csv_files)} CSV files...")
    upload_res = upload_tables(csv_files)
    loaded_tables = upload_res.get("loaded_tables", [])
    relationships = upload_res.get("relationships", [])
    print(f"✅ Loaded tables ({len(loaded_tables)}): {loaded_tables}")
    print(f"🔗 Auto-detected JOIN relationships: {len(relationships)}")

    primary_table = loaded_tables[0]

    # 3. Evaluation Test Suite (Single-table + Multi-table JOINs + Visualization)
    test_cases = [
        {
            "id": "Q1_SCHEMA_OVERVIEW",
            "category": "Single-Table EDA",
            "question": "How many total rows and columns are in the dataset? Give a concise summary.",
        },
        {
            "id": "Q2_NULL_AUDIT",
            "category": "Data Quality",
            "question": "Check if there are any missing or null values in the main columns and report counts.",
        },
        {
            "id": "Q3_TOP_CATEGORIES",
            "category": "Aggregation",
            "question": "Show the top 5 most frequent categories or groups by count and summarize the distribution.",
        },
        {
            "id": "Q4_MULTI_TABLE_JOIN",
            "category": "Multi-Table JOIN",
            "question": "Using the available tables and relationships, join the tables on a common key and summarize the top 5 records by volume or revenue.",
        },
        {
            "id": "Q5_VISUALIZATION",
            "category": "Chart Generation",
            "question": "Create a bar chart showing the top 5 categories or items and explain the main takeaway.",
        },
    ]

    results = []
    passed = 0
    total_latency = 0.0
    total_turns = 0

    for tc in test_cases:
        print(f"\n▶️ Running {tc['id']} ({tc['category']})...")
        t0 = time.perf_counter()
        try:
            resp = requests.post(
                f"{BASE_URL}/analyze",
                json={
                    "table_name": primary_table,
                    "question": tc["question"],
                    "max_turns": 6,
                },
                timeout=120,
            )
            elapsed = round(time.perf_counter() - t0, 2)

            if resp.status_code == 200:
                data = resp.json()
                answer_len = len(data.get("answer", "").strip())
                turns = data.get("turns_used", 0)
                chart_ok = data.get("chart_available", False)
                success = answer_len > 20

                if success:
                    passed += 1
                total_latency += elapsed
                total_turns += turns

                print(
                    f"   {'✅ PASS' if success else '⚠️ WEAK'} | "
                    f"Latency: {elapsed}s | Turns: {turns} | Chart: {chart_ok}"
                )
                results.append({
                    "id": tc["id"],
                    "category": tc["category"],
                    "status": "PASS" if success else "WEAK",
                    "latency_sec": elapsed,
                    "turns_used": turns,
                    "chart_available": chart_ok,
                    "answer_preview": data.get("answer", "")[:180],
                })
            else:
                print(f"   ❌ FAIL | HTTP {resp.status_code}: {resp.text[:150]}")
                results.append({
                    "id": tc["id"],
                    "category": tc["category"],
                    "status": "FAIL",
                    "latency_sec": elapsed,
                    "error": resp.text[:200],
                })
        except Exception as e:
            elapsed = round(time.perf_counter() - t0, 2)
            print(f"   ❌ ERROR | {e}")
            results.append({
                "id": tc["id"],
                "category": tc["category"],
                "status": "ERROR",
                "latency_sec": elapsed,
                "error": str(e),
            })

    # 4. Summary Metrics
    total = len(test_cases)
    pass_rate = round((passed / total) * 100, 1) if total else 0.0
    avg_latency = round(total_latency / passed, 2) if passed else 0.0
    avg_turns = round(total_turns / passed, 2) if passed else 0.0

    summary = {
        "total_tests": total,
        "passed": passed,
        "pass_rate_pct": pass_rate,
        "avg_latency_sec": avg_latency,
        "avg_turns_used": avg_turns,
        "loaded_tables": loaded_tables,
        "relationships_detected": len(relationships),
        "results": results,
    }

    OUTPUT_REPORT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_REPORT.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print("\n" + "=" * 60)
    print("📊 BENCHMARK SUMMARY")
    print("=" * 60)
    print(f"Pass Rate       : {passed}/{total} ({pass_rate}%)")
    print(f"Avg Latency     : {avg_latency}s")
    print(f"Avg Turns Used  : {avg_turns}")
    print(f"Report Saved To : {OUTPUT_REPORT}")
    print("=" * 60)


if __name__ == "__main__":
    run_benchmark()

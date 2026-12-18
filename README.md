# Autonomous Data Analyst Agent

A decoupled, production-ready AI analytics system powered by **FastAPI**, **DuckDB**, and a **self-healing LLM agent loop**. Designed with privacy-first architecture so raw dataset rows are never sent to the LLM.

## Key Features
- **Privacy-Safe Schema Profiling:** Extracts column types, null percentages, summary statistics, and low-cardinality category labels without exposing raw rows to the LLM.
- **Read-Only SQL Guardrails:** Blocks mutating statements (`DROP`, `DELETE`, `UPDATE`, `INSERT`, `ALTER`, `TRUNCATE`, `CREATE`) while running analytical `SELECT`/`WITH` queries in DuckDB.
- **Self-Healing Agent Loop:** Executes Python visualization code in an isolated subprocess, catches tracebacks, feeds errors back to the agent, and automatically retries until fixed.
- **Decoupled Architecture:** FastAPI REST backend (`/upload`, `/analyze`, `/tables`, `/chart/latest`, `/health`) serving a standalone dark-mode web dashboard with live SQL/Python reasoning traces.
- **Structured Production Logging:** Records request events, turn counts, tool calls, chart generation status, and latency in JSON format (`logs/agent.log`).

## Architecture
```text
Custom HTML/JS Dashboard (frontend/index.html)
              │  REST API (JSON / fetch)
              ▼
       FastAPI Backend (src/api.py)
       ├── Structured JSON Logging (src/logger.py)
       ├── Data Engine & Privacy Profiler (src/data_engine.py)
       ├── Sandboxed SQL & Python Tools (src/agent_tools.py)
       └── Self-Healing Agent Loop (src/agent_graph.py)

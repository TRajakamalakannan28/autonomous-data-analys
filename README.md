# 📊 Autonomous Data Analyst Agent (v3.2)

An enterprise-style, privacy-safe Autonomous Data Analyst Agent built with **FastAPI**, **DuckDB**, **Gemini 2.5 Flash**, and **Plotly**. Upload multiple CSV, Excel, or Parquet files, automatically detect cross-table JOIN relationships, ask plain-English business questions, and watch the agent execute SQL queries, build interactive visualizations, and stream live reasoning traces in real time.

---

## ✨ Key Features

- **Multi-Table Ingestion & Auto-JOIN Detection**: Upload multiple datasets simultaneously (CSV, XLSX, Parquet) into DuckDB via `/upload-multiple` and automatically discover foreign-key-style JOIN relationships across tables.
- **Privacy-Safe Schema-Only Prompting**: Never sends raw customer rows to the LLM—only table schemas, metadata profiles, and detected relationships are shared with Gemini.
- **Live Server-Sent Events (SSE) Streaming**: Streams real-time status updates, heartbeats, SQL/Python tool traces, and final executive summaries directly to the dashboard via `/analyze/stream`.
- **Sandboxed Execution**:
  - Read-only SQL validation (`SELECT` / `WITH` only) against DuckDB.
  - Isolated Python subprocess sandbox (`run_python_analysis`) for Plotly charting with blocked unsafe keywords and execution timeouts.
- **Observable Reasoning Trace**: Every turn logs the exact tool called, SQL/Python code executed, and `SUCCESS` / `ERROR` status in a live side panel.
- **Live Token & Cost Observability (`/metrics`)**: Thread-safe tracker recording request counts, success/failure rates, average latency, real Gemini input/output token counts, and estimated USD/INR cost.
- **Clean Markdown Dashboard**: Custom decoupled HTML/JS frontend with `marked.js` to render executive summaries, headings, and styled Markdown tables alongside interactive Plotly charts.
- **Optional API Key Authentication**: Protects ingestion and analysis endpoints via `X-API-Key` when `APP_API_KEY` is configured in `.env`.

---

## 🏗️ Architecture

User (Browser Dashboard)
  |
  | Multi-file upload (CSV / Excel / Parquet)
  v
FastAPI Backend (src/api.py)
  |-- DataEngine (src/data_engine.py)       --> DuckDB (in-memory tables + auto-JOIN detection)
  |-- DataAnalystAgent (src/agent_graph.py) --> Gemini 2.5 Flash (schema-only prompting + usage_metadata)
  |-- AgentTools (src/agent_tools.py)       --> Read-only SQL + sandboxed Plotly subprocess
  |-- MetricsTracker (src/metrics.py)       --> /metrics (latency, tokens, USD/INR cost)

---

## 📁 Project Structure

autonomous-data-analyst-agent/
├── frontend/
│   └── index.html          # Custom dashboard (bulk upload, SSE UI, marked.js, Plotly iframe)
├── outputs/
│   └── latest_chart.html   # Auto-generated interactive Plotly visualization
├── src/
│   ├── api.py              # FastAPI endpoints, SSE streaming, optional X-API-Key auth
│   ├── agent_graph.py      # Gemini 2.5 Flash reasoning loop & token tracking
│   ├── agent_tools.py      # Read-only DuckDB SQL tool & sandboxed Python chart runner
│   ├── data_engine.py      # Multi-file loader, schema profiler, & JOIN detector
│   ├── metrics.py          # Thread-safe request, latency, token, & cost tracker
│   └── logger.py           # Structured JSON logger
├── .env                    # GEMINI_API_KEY (and optional APP_API_KEY)
└── README.md

---

## 🔌 API Endpoints

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| GET | `/` | Serves the custom interactive dashboard |
| GET | `/health` | Service health check, version, and loaded tables |
| GET | `/metrics` | Live request counts, avg latency, token usage, & USD/INR cost |
| POST | `/upload` | Upload a single CSV/Excel/Parquet file into DuckDB |
| POST | `/upload-multiple` | Upload multiple files and auto-detect JOIN relationships |
| GET | `/tables` | List loaded tables, profiles, and relationships |
| GET | `/relationships` | View auto-detected JOIN keys across loaded tables |
| POST | `/analyze` | Run synchronous agent analysis |
| POST | `/analyze/stream` | Run agent analysis with live SSE streaming |
| GET | `/chart/latest` | Retrieve the latest generated Plotly HTML chart |

---

## 🚀 Quick Start

1. Clone the repository:
   git clone https://github.com/TRajakamalakannan28/autonomous-data-analyst-agent.git
   cd autonomous-data-analyst-agent

2. Install dependencies:
   pip install fastapi uvicorn duckdb pandas numpy scipy plotly google-genai python-dotenv python-multipart openpyxl

3. Configure environment variables by creating a `.env` file in the root directory:
   GEMINI_API_KEY=your_gemini_api_key_here
   # Optional: uncomment to require X-API-Key header on write/analyze routes
   # APP_API_KEY=your_secret_key

4. Run the server:
   uvicorn src.api:app --reload
   - Dashboard: http://127.0.0.1:8000
   - Live Metrics: http://127.0.0.1:8000/metrics
   - Swagger Docs: http://127.0.0.1:8000/docs

---

## 👨‍💻 Author

**T. Raja Kamala Kannan**  
B.Tech Artificial Intelligence & Data Science | [GitHub](https://github.com/TRajakamalakannan28)

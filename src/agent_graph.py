import os
import json
from typing import Dict, Any, List
from dotenv import load_dotenv
from google import genai
from google.genai import types

from src.data_engine import DataEngine
from src.agent_tools import AgentTools

load_dotenv()


class DataAnalystAgent:
    """
    Production-style autonomous Data Analyst Agent with:
    - Privacy-safe multi-table schema-only prompting (NO raw rows sent to LLM)
    - Auto-detected JOIN relationships across all loaded DuckDB tables
    - Read-only SQL & sandboxed Python tool calling
    - Self-healing retry loop (bounded turns)
    - Real Gemini token usage tracking (input_tokens, output_tokens)
    - Full observable reasoning trace
    """

    def __init__(
        self,
        engine: DataEngine,
        active_table: str = "dataset",
        model_name: str = "gemini-2.5-flash",
        max_turns: int = 6,
    ):
        self.engine = engine
        self.active_table = active_table
        self.tools_engine = AgentTools(engine, active_table=active_table)
        self.model_name = model_name
        self.max_turns = max_turns

        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise ValueError("GEMINI_API_KEY not found in .env file.")
        self.client = genai.Client(api_key=api_key)

    def _build_system_prompt(self, multi_context: Dict[str, Any]) -> str:
        return f"""You are a senior Autonomous Data Analyst Agent.
Your job is to answer the user's business question accurately using ONLY the tools provided.

PRIVACY & SAFETY RULES:
- You ONLY see the schema/metadata profiles below (no raw customer rows).
- Never make up numbers. Always compute them using `run_sql_query` or `run_python_analysis`.
- Use ONLY DuckDB SQL queries starting with `SELECT` or `WITH` in `run_sql_query`. Do NOT run `SHOW TABLES` or query `information_schema` — ALL loaded tables and their columns are already listed below!
- For multi-table questions, JOIN the exact table names and column names provided below.
-- For charts/visualizations, ALWAYS get the aggregated numbers via `run_sql_query` first, then in `run_python_analysis` construct the DataFrame directly from those returned numbers (e.g., `pd.DataFrame([...])`) and save the Plotly chart to `OUTPUT_DIR / 'latest_chart.html'`. NEVER import `duckdb`, open a database connection, or read CSV files from disk inside `run_python_analysis`.
- For charts/visualizations, ALWAYS get the aggregated numbers via `run_sql_query` first, then in `run_python_analysis` construct the DataFrame directly from those returned numbers (e.g., `pd.DataFrame([...])`) and save the Plotly chart to `OUTPUT_DIR / 'latest_chart.html'`. NEVER import `duckdb`, open a database connection, or read CSV files from disk inside `run_python_analysis`.
- For charts/visualizations, ALWAYS get the aggregated numbers via `run_sql_query` first, then in `run_python_analysis` construct the DataFrame directly from those returned numbers (e.g., `pd.DataFrame([...])`) and save the Plotly chart to `OUTPUT_DIR / 'latest_chart.html'`. NEVER import `duckdb`, open a database connection, or read CSV files from disk inside `run_python_analysis`.
- If a tool returns an error, inspect the error message, fix your SQL or Python code, and retry.
- After gathering the facts, present a clear, concise executive summary in clean Markdown (with a Markdown table for tabular metrics) and actionable recommendations.

PRIMARY TABLE: `{self.active_table}`
ALL LOADED TABLES: {json.dumps(multi_context.get("tables", []))}

AUTO-DETECTED JOIN RELATIONSHIPS:
{json.dumps(multi_context.get("relationships", []), indent=2)}

ALL TABLE SCHEMAS (Privacy-Safe Metadata):
{json.dumps(multi_context.get("profiles", {}), indent=2)}
"""

    def _tool_declarations(self) -> List[types.Tool]:
        run_sql = types.FunctionDeclaration(
            name="run_sql_query",
            description="Execute a read-only SELECT/WITH SQL query against any loaded DuckDB table.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "query": types.Schema(
                        type=types.Type.STRING,
                        description="Valid DuckDB SQL query starting with SELECT or WITH.",
                    )
                },
                required=["query"],
            ),
        )

        run_python = types.FunctionDeclaration(
            name="run_python_analysis",
            description=(
                "Run Python (pandas, numpy, scipy.stats, plotly) in an isolated subprocess. "
                "The primary dataset is pre-loaded as `df` and `OUTPUT_DIR` is a Path to save charts "
                "(e.g. `fig.write_html(OUTPUT_DIR / 'latest_chart.html')`). "
                "Print any findings you need to stdout."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "code": types.Schema(
                        type=types.Type.STRING,
                        description="Self-contained Python code using `df` and `OUTPUT_DIR`.",
                    )
                },
                required=["code"],
            ),
        )

        return [types.Tool(function_declarations=[run_sql, run_python])]

    def run(self, user_question: str) -> Dict[str, Any]:
        """Runs the agent loop and returns the final answer, trace, and real token counts."""
        multi_context = self.engine.get_multi_table_context()
        system_prompt = self._build_system_prompt(multi_context)
        tools = self._tool_declarations()

        contents: List[types.Content] = [
            types.Content(role="user", parts=[types.Part.from_text(text=user_question)])
        ]
        trace: List[Dict[str, Any]] = []
        total_input_tokens = 0
        total_output_tokens = 0

        for turn in range(1, self.max_turns + 1):
            response = self.client.models.generate_content(
                model=self.model_name,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    tools=tools,
                    temperature=0.1,
                ),
            )

            # Accumulate real token counts from Gemini usage_metadata
            usage = getattr(response, "usage_metadata", None)
            if usage:
                total_input_tokens += getattr(usage, "prompt_token_count", 0) or 0
                total_output_tokens += getattr(usage, "candidates_token_count", 0) or 0

            candidate_content = response.candidates[0].content
            contents.append(candidate_content)

            function_calls = [
                part.function_call
                for part in candidate_content.parts
                if getattr(part, "function_call", None)
            ]

            if not function_calls:
                final_text = response.text or "No response generated."
                return {
                    "answer": final_text,
                    "trace": trace,
                    "turns_used": turn,
                    "input_tokens": total_input_tokens,
                    "output_tokens": total_output_tokens,
                }

            tool_response_parts = []
            for fc in function_calls:
                name = fc.name
                args = dict(fc.args) if fc.args else {}

                if name == "run_sql_query":
                    result = self.tools_engine.run_sql_query(args.get("query", ""))
                elif name == "run_python_analysis":
                    result = self.tools_engine.run_python_analysis(args.get("code", ""))
                else:
                    result = {"status": "error", "error_message": f"Unknown tool: {name}"}

                trace.append({
                    "turn": turn,
                    "tool": name,
                    "input": args,
                    "status": result.get("status"),
                    "output": result,
                })

                tool_response_parts.append(
                    types.Part.from_function_response(
                        name=name,
                        response=result,
                    )
                )

            contents.append(types.Content(role="user", parts=tool_response_parts))

        return {
            "answer": "Reached maximum reasoning turns before finalizing the answer.",
            "trace": trace,
            "turns_used": self.max_turns,
            "input_tokens": total_input_tokens,
            "output_tokens": total_output_tokens,
        }

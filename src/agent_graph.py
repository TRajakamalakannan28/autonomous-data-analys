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
    - Privacy-safe schema-only prompting (NO raw rows sent to LLM)
    - Read-only SQL & sandboxed Python tool calling
    - Self-healing retry loop (bounded turns)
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

    def _build_system_prompt(self, profile: Dict[str, Any]) -> str:
        return f"""You are a senior Autonomous Data Analyst Agent.
Your job is to answer the user's business question accurately using ONLY the tools provided.

PRIVACY & SAFETY RULES:
- You ONLY see the schema/metadata profile below (no raw customer rows).
- Never make up numbers. Always compute them using `run_sql_query` or `run_python_analysis`.
- For charts/visualizations, use `run_python_analysis` with Plotly (`px`/`go`) and save the chart to `OUTPUT_DIR / 'latest_chart.html'`.
- If a tool returns an error, inspect the error message, fix your SQL or Python code, and retry.
- After gathering the facts, present a clear, concise executive summary with key numbers and actionable recommendations.

DATASET PROFILE (DuckDB table: `{self.active_table}`):
{json.dumps(profile, indent=2)}
"""

    def _tool_declarations(self) -> List[types.Tool]:
        run_sql = types.FunctionDeclaration(
            name="run_sql_query",
            description="Execute a read-only SELECT/WITH SQL query against the DuckDB table.",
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
                "The dataset is pre-loaded as `df` and `OUTPUT_DIR` is a Path to save charts "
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
        """Runs the agent loop and returns the final answer + observable trace."""
        profile = self.engine.generate_privacy_safe_profile(self.active_table)
        system_prompt = self._build_system_prompt(profile)
        tools = self._tool_declarations()

        contents: List[types.Content] = [
            types.Content(role="user", parts=[types.Part.from_text(text=user_question)])
        ]
        trace: List[Dict[str, Any]] = []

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

            candidate_content = response.candidates[0].content
            contents.append(candidate_content)

            # Check if the model requested any tool calls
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
                }

            # Execute each requested tool call and feed results back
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
        }


if __name__ == "__main__":
    import tempfile
    import pandas as pd

    engine = DataEngine()
    sample = pd.DataFrame({
        "region": ["Chennai", "Bangalore", "Chennai", "Madurai", "Bangalore"],
        "sales": [1200.5, 850.0, 2300.0, 950.0, 1100.0],
        "status": ["Completed", "Completed", "Cancelled", "Completed", "Completed"],
    })
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
        sample.to_csv(f.name, index=False)
        engine.load_file(f.name, "sales_orders")

    agent = DataAnalystAgent(engine, active_table="sales_orders")
    result = agent.run(
        "Which region has the highest total sales and how much revenue is lost due to Cancelled orders? "
        "Also generate a bar chart comparing total sales by region."
    )

    print("\n=== FINAL ANSWER ===")
    print(result["answer"])
    print(f"\n=== TURNS USED: {result['turns_used']} ===")
    print(f"=== STEPS LOGGED: {len(result['trace'])} ===")

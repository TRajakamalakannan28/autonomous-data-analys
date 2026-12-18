import time
import threading
from typing import Dict, Any

# Approximate Gemini 2.5 Flash pricing per 1M tokens (USD)
INPUT_COST_PER_1M = 0.15
OUTPUT_COST_PER_1M = 0.60
USD_TO_INR = 84.0


class MetricsTracker:
    """Thread-safe in-memory tracker for API requests, latency, token usage, and estimated cost."""

    def __init__(self):
        self._lock = threading.Lock()
        self.start_time = time.time()
        self.total_requests = 0
        self.successful_requests = 0
        self.failed_requests = 0
        self.total_latency_sec = 0.0
        self.total_input_tokens = 0
        self.total_output_tokens = 0

    def record_request(
        self,
        latency_sec: float,
        success: bool = True,
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> None:
        with self._lock:
            self.total_requests += 1
            if success:
                self.successful_requests += 1
            else:
                self.failed_requests += 1
            self.total_latency_sec += latency_sec
            self.total_input_tokens += input_tokens
            self.total_output_tokens += output_tokens

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            avg_latency = (
                round(self.total_latency_sec / self.total_requests, 2)
                if self.total_requests > 0
                else 0.0
            )
            cost_usd = (
                (self.total_input_tokens / 1_000_000) * INPUT_COST_PER_1M
                + (self.total_output_tokens / 1_000_000) * OUTPUT_COST_PER_1M
            )
            return {
                "uptime_sec": round(time.time() - self.start_time, 1),
                "total_requests": self.total_requests,
                "successful_requests": self.successful_requests,
                "failed_requests": self.failed_requests,
                "avg_latency_sec": avg_latency,
                "tokens": {
                    "input_tokens": self.total_input_tokens,
                    "output_tokens": self.total_output_tokens,
                    "total_tokens": self.total_input_tokens + self.total_output_tokens,
                },
                "estimated_cost": {
                    "usd": round(cost_usd, 6),
                    "inr": round(cost_usd * USD_TO_INR, 4),
                },
            }


metrics_tracker = MetricsTracker()

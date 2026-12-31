"""Warm in-process API latency benchmark (30 measured calls per endpoint)."""
from __future__ import annotations

import argparse
import statistics
import time

from fastapi.testclient import TestClient

from backend.main import app


ENDPOINTS = [
    "/api/health",
    "/api/filters",
    "/api/kpis",
    "/api/waterfall",
    "/api/discount-bands",
    "/api/regions",
    "/api/skus?page_size=25",
    "/api/anomalies",
    "/api/ml-metrics",
    "/api/data-quality",
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--requests", type=int, default=30, help="measured requests per endpoint")
    args = parser.parse_args()
    if args.requests < 1:
        parser.error("--requests must be positive")
    with TestClient(app) as client:
        print(f"Warm in-process FastAPI benchmark; {args.requests} measured requests per endpoint")
        print("endpoint                         status     p50 ms     p95 ms")
        for endpoint in ENDPOINTS:
            first = client.get(endpoint)
            # /api/ml-metrics is data-dependent and normally exists after Stage 2.
            samples = []
            status = first.status_code
            for _ in range(args.requests):
                started = time.perf_counter()
                response = client.get(endpoint)
                samples.append((time.perf_counter() - started) * 1000)
                status = response.status_code
            samples.sort()
            p50 = statistics.median(samples)
            p95 = samples[min(len(samples) - 1, int(0.95 * len(samples)))]
            print(f"{endpoint:<32} {status:<10} {p50:>8.2f} {p95:>10.2f}")


if __name__ == "__main__":
    main()

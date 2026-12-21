"""Load test: latency of the main paths, sequential and concurrent, in one process.

    python tools/loadtest.py                 200 requests per path, 8 threads for the concurrent part

Runs the app in-process with TestClient, so it measures the engine, store and request pipeline, not the
network. Each check-in triggers a full re-plan. The numbers are a baseline for comparing changes on this
machine, not a capacity claim.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from statistics import quantiles

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("THRYVE_NARRATOR", "template")
os.environ["THRYVE_RATE_LIMIT"] = "off"  # measuring the engine, not the limiter

from fastapi.testclient import TestClient  # noqa: E402

from app.main import create_app  # noqa: E402
from app.narrator import Narrator  # noqa: E402

ATHLETE = "athlete-001"
BASE = f"/api/athletes/{ATHLETE}"


def summary(name: str, times: list[float], seconds: float) -> str:
    cut = quantiles(times, n=100, method="inclusive")
    return (f"{name:34} n={len(times):4}  p50={cut[49] * 1000:7.1f} ms  p95={cut[94] * 1000:7.1f} ms  "
            f"p99={cut[98] * 1000:7.1f} ms  {len(times) / seconds:6.1f}/s")


def main(n: int = 200, threads: int = 8) -> None:
    app = create_app(narrator=Narrator())
    client = TestClient(app)
    client.post("/api/session", json={"person_id": "person-athlete"})
    clock = datetime.fromisoformat(client.get(f"{BASE}/plans/latest").json()["as_of"])
    lines = []

    def timed(name: str, call, count: int) -> None:
        times, began = [], time.perf_counter()
        for i in range(count):
            t = time.perf_counter()
            reply = call(i)
            assert reply.status_code < 300, reply.text
            times.append(time.perf_counter() - t)
        lines.append(summary(name, times, time.perf_counter() - began))

    def checkin(i: int):
        moment = (clock - timedelta(minutes=n - i)).isoformat()
        return client.post(f"{BASE}/observations", json={"events": [{
            "event_id": f"load:{i}", "source": "daily_checkin", "observed_at": moment,
            "payload": {"sleep_hours": 6 + (i % 4), "fatigue_1_to_10": 2 + (i % 7)}}]})

    timed("check-in, then re-plan", checkin, n)
    timed("read the latest plan", lambda i: client.get(f"{BASE}/plans/latest"), n)
    timed("read the athlete state", lambda i: client.get(f"{BASE}/state"), n // 2)
    timed("optimizer what-if", lambda i: client.get(f"{BASE}/optimizer", params={"budget": 100 + i}), n // 2)

    times, lock = [], threading.Lock()

    def worker(k: int) -> None:
        mine = TestClient(app)
        mine.post("/api/session", json={"person_id": "person-athlete"})
        for i in range(n // threads):
            t = time.perf_counter()
            assert mine.get(f"{BASE}/plans/latest").status_code == 200
            with lock:
                times.append(time.perf_counter() - t)

    began = time.perf_counter()
    pool = [threading.Thread(target=worker, args=(k,)) for k in range(threads)]
    for t in pool:
        t.start()
    for t in pool:
        t.join()
    lines.append(summary(f"plan reads, {threads} threads at once", times, time.perf_counter() - began))
    while app.state.services.events.dispatch().delivered:
        pass
    health = app.state.services.events.health()
    print("\n".join(lines))
    print(f"Domain events: {health['delivered']} delivered, {health['pending']} pending, {health['dead']} dead.")


if __name__ == "__main__":
    main()

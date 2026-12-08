#!/usr/bin/env python3
"""Concurrent load-test CLI for GIRAS Tryout Akbar readiness.

Simulates N concurrent virtual participants hitting health, public catalog,
JWT login, active exam listing, and leaderboard endpoints to measure
P50/P95/P99 latency and throughput before a national Tryout Akbar.

Example:
  myvenv/bin/python scripts/load_test_tryout.py \
    --base-url http://127.0.0.1:8000 \
    --users 50 \
    --requests-per-user 4 \
    --username peserta_demo \
    --password password123
"""

from __future__ import annotations

import argparse
import statistics
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests


def percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    idx = min(len(sorted_values) - 1, max(0, int(round((pct / 100.0) * (len(sorted_values) - 1)))))
    return sorted_values[idx]


def run_worker(
    worker_id: int,
    base_url: str,
    rounds: int,
    token: str | None,
    exam_id: int | None,
) -> tuple[list[float], int, int]:
    session = requests.Session()
    headers = {'Authorization': f'Bearer {token}'} if token else {}
    latencies_ms: list[float] = []
    ok_count = 0
    err_count = 0

    endpoints = [
        f'{base_url}/api/health/',
        f'{base_url}/api/billing/packages/',
    ]
    if token:
        endpoints.append(f'{base_url}/api/exams/')
        if exam_id:
            endpoints.append(f'{base_url}/api/exams/{exam_id}/leaderboard/')

    for _ in range(rounds):
        for url in endpoints:
            t0 = time.perf_counter()
            try:
                res = session.get(url, headers=headers, timeout=15)
                elapsed = (time.perf_counter() - t0) * 1000
                latencies_ms.append(elapsed)
                if 200 <= res.status_code < 400:
                    ok_count += 1
                else:
                    err_count += 1
            except requests.RequestException:
                elapsed = (time.perf_counter() - t0) * 1000
                latencies_ms.append(elapsed)
                err_count += 1

    session.close()
    return latencies_ms, ok_count, err_count


def main() -> None:
    parser = argparse.ArgumentParser(description='GIRAS Tryout Akbar concurrent load tester')
    parser.add_argument('--base-url', default='http://127.0.0.1:8000', help='Backend base URL')
    parser.add_argument('--users', type=int, default=20, help='Concurrent virtual users')
    parser.add_argument('--requests-per-user', type=int, default=3, help='Loop rounds per user')
    parser.add_argument('--username', default='', help='Optional username/email for authenticated test')
    parser.add_argument('--password', default='', help='Optional password for authenticated test')
    parser.add_argument('--exam-id', type=int, default=None, help='Optional exam ID for leaderboard check')
    args = parser.parse_args()

    base_url = args.base_url.rstrip('/')
    token: str | None = None

    if args.username and args.password:
        login_res = requests.post(
            f'{base_url}/api/auth/token/',
            json={'username': args.username, 'password': args.password},
            timeout=15,
        )
        login_res.raise_for_status()
        token = login_res.json().get('access')
        print(f'[load-test] Authenticated as {args.username}')

    print(
        f'[load-test] Starting {args.users} concurrent users x {args.requests_per_user} rounds '
        f'against {base_url}...'
    )
    started = time.perf_counter()
    all_latencies: list[float] = []
    total_ok = 0
    total_err = 0

    with ThreadPoolExecutor(max_workers=args.users) as pool:
        futures = [
            pool.submit(
                run_worker,
                idx,
                base_url,
                args.requests_per_user,
                token,
                args.exam_id,
            )
            for idx in range(args.users)
        ]
        for fut in as_completed(futures):
            lats, ok, err = fut.result()
            all_latencies.extend(lats)
            total_ok += ok
            total_err += err

    total_time = max(0.001, time.perf_counter() - started)
    total_reqs = total_ok + total_err
    sorted_lats = sorted(all_latencies)

    print('\n=== HASIL LOAD TEST GIRAS ===')
    print(f'Total requests : {total_reqs} (OK: {total_ok}, Error: {total_err})')
    print(f'Error rate     : {(total_err / total_reqs * 100) if total_reqs else 0:.2f}%')
    print(f'Duration       : {total_time:.2f}s ({total_reqs / total_time:.1f} req/s)')
    if sorted_lats:
        print(f'Latency Avg    : {statistics.mean(sorted_lats):.1f} ms')
        print(f'Latency P50    : {percentile(sorted_lats, 50):.1f} ms')
        print(f'Latency P95    : {percentile(sorted_lats, 95):.1f} ms')
        print(f'Latency P99    : {percentile(sorted_lats, 99):.1f} ms')
        print(f'Latency Max    : {sorted_lats[-1]:.1f} ms')


if __name__ == '__main__':
    main()

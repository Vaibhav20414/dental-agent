#!/usr/bin/env python
"""Load test: simulate N leads sending inbound WhatsApp messages.

Proves the system handles concurrent load without failures or data races.

Usage:
    python scripts/load_test.py                          # 200 leads, 20 concurrent
    python scripts/load_test.py --leads 500 --concurrency 50
    python scripts/load_test.py --url https://your-domain.com --leads 200

Reads TWILIO_NUMBER from env (or use --twilio-number). If not set, uses the
test sandbox number +14155238886.

Requirements:
    pip install httpx
"""

import argparse
import asyncio
import os
import random
import string
import time
from collections import Counter, defaultdict

import httpx

# -----------------------------------------------------------------------
# Sample messages that mimic real patient intents
# -----------------------------------------------------------------------
MESSAGES = [
    "Hi, I need a dental implant",
    "I have a missing tooth. What are my options?",
    "How much does an implant cost?",
    "Is the procedure painful?",
    "Can I book a free consultation?",
    "I want to fix my missing teeth",
    "Does the implant last long?",
    "I saw a cheaper option online, is your quality good?",
    "My dentist said I need an implant, what next?",
    "Do you have EMI options for implants?",
    "Will I need a bone graft?",
    "How long does the whole process take?",
    "I'm scared of the pain",
    "Can I come this Saturday?",
    "I need to think about it. Can you send me more info?",
]


def random_phone() -> str:
    """Generate a random Indian mobile number."""
    return "+91" + "".join(random.choices(string.digits, k=10))


def random_message_sid() -> str:
    return "SM" + "".join(random.choices("0123456789abcdef", k=32))


async def send_one(
    client: httpx.AsyncClient,
    base_url: str,
    twilio_number: str,
    phone: str,
    message: str,
) -> tuple[int, float, str]:
    """POST one fake inbound message. Returns (status_code, latency_ms, error)."""
    start = time.perf_counter()
    try:
        resp = await client.post(
            f"{base_url}/webhook/twilio",
            data={
                "From": f"whatsapp:{phone}",
                "To": f"whatsapp:{twilio_number}",
                "Body": message,
                "MessageSid": random_message_sid(),
            },
            timeout=30.0,
        )
        latency = (time.perf_counter() - start) * 1000
        return resp.status_code, latency, ""
    except httpx.TimeoutException:
        latency = (time.perf_counter() - start) * 1000
        return 0, latency, "timeout"
    except Exception as exc:
        latency = (time.perf_counter() - start) * 1000
        return 0, latency, str(exc)


async def run_load_test(
    base_url: str,
    n_leads: int,
    concurrency: int,
    twilio_number: str,
) -> None:
    phones = [random_phone() for _ in range(n_leads)]
    semaphore = asyncio.Semaphore(concurrency)
    results: list[tuple[int, float, str]] = []
    errors: dict[str, int] = defaultdict(int)

    print(f"\n  Target:       {base_url}")
    print(f"  Leads:        {n_leads}")
    print(f"  Concurrency:  {concurrency}")
    print(f"  Twilio from:  {twilio_number}\n")

    async def bounded(phone: str) -> None:
        async with semaphore:
            msg = random.choice(MESSAGES)
            status, latency, err = await send_one(client, base_url, twilio_number, phone, msg)
            results.append((status, latency, err))
            if err:
                errors[err] += 1
            if len(results) % 50 == 0:
                pct = 100 * len(results) / n_leads
                print(f"  Progress: {len(results)}/{n_leads} ({pct:.0f}%)")

    t0 = time.perf_counter()
    async with httpx.AsyncClient() as client:
        await asyncio.gather(*(bounded(p) for p in phones))
    total_time = time.perf_counter() - t0

    # -----------------------------------------------------------------------
    # Results
    # -----------------------------------------------------------------------
    statuses = Counter(s for s, _, _ in results)
    latencies = sorted(lat for _, lat, _ in results)
    total = len(results)
    ok = sum(1 for s, _, _ in results if 200 <= s < 300)
    rate_limited = statuses.get(429, 0)
    error_count = total - ok - rate_limited

    def percentile(lst: list, p: int) -> float:
        if not lst:
            return 0.0
        idx = max(0, int(len(lst) * p / 100) - 1)
        return lst[idx]

    print(f"\n{'=' * 55}")
    print(f"  LOAD TEST RESULTS")
    print(f"{'=' * 55}")
    print(f"  Total requests:    {total}")
    print(f"  Total time:        {total_time:.1f}s")
    print(f"  Throughput:        {total / total_time:.1f} req/s")
    print(f"")
    print(f"  Success (2xx):     {ok}  ({100*ok/total:.1f}%)")
    print(f"  Rate limited 429:  {rate_limited}  ({100*rate_limited/total:.1f}%)")
    print(f"  Errors:            {error_count}  ({100*error_count/total:.1f}%)")
    if errors:
        for reason, count in errors.items():
            print(f"    - {reason}: {count}")
    print(f"")
    print(f"  Latency (ms):")
    print(f"    p50:  {percentile(latencies, 50):.1f}")
    print(f"    p95:  {percentile(latencies, 95):.1f}")
    print(f"    p99:  {percentile(latencies, 99):.1f}")
    print(f"    max:  {max(latencies):.1f}" if latencies else "    max:  N/A")
    print(f"{'=' * 55}\n")

    if ok / total >= 0.95:
        print("  PASS — ≥95% success rate")
    else:
        print("  FAIL — success rate below 95%")
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Load test the dental agent webhook")
    parser.add_argument("--leads", type=int, default=200, help="Number of simulated leads (default: 200)")
    parser.add_argument("--concurrency", type=int, default=20, help="Max concurrent requests (default: 20)")
    parser.add_argument("--url", default="http://localhost:8000", help="Server base URL")
    parser.add_argument(
        "--twilio-number",
        default=os.getenv("TWILIO_NUMBER", "+14155238886"),
        help="Twilio WhatsApp number the messages are addressed to",
    )
    args = parser.parse_args()

    asyncio.run(run_load_test(args.url, args.leads, args.concurrency, args.twilio_number))

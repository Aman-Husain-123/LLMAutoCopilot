import argparse
import asyncio
import math
import time
from collections import Counter

import httpx

from scripts.corpus import benchmark_rows


async def run(args):
    queue = asyncio.Queue()
    for row in benchmark_rows(args.count):
        queue.put_nowait(row)
    codes, latencies = Counter(), []
    async with httpx.AsyncClient(base_url=args.url, timeout=130) as client:

        async def consume():
            while not queue.empty():
                item = queue.get_nowait()
                start = time.monotonic()
                try:
                    response = await client.post(
                        "/v1/completions",
                        json={
                            **item["request"],
                            "verification_mode": "off",
                            "max_output_tokens": 64,
                        },
                    )
                    codes[response.status_code] += 1
                except httpx.HTTPError as exc:
                    codes[type(exc).__name__] += 1
                latencies.append((time.monotonic() - start) * 1000)

        start = time.monotonic()
        await asyncio.gather(*(consume() for _ in range(args.concurrency)))
    print(
        {
            "requests": args.count,
            "status_codes": dict(codes),
            "seconds": round(time.monotonic() - start, 2),
            "p95_ms": round(sorted(latencies)[math.ceil(len(latencies) * 0.95) - 1]),
        }
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--count", type=int, choices=range(1, 1001), default=20, metavar="1..1000"
    )
    parser.add_argument(
        "--concurrency", type=int, choices=range(1, 65), default=2, metavar="1..64"
    )
    asyncio.run(run(parser.parse_args()))

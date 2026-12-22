"""Compare sampled, redacted requests asynchronously. No tools or response bodies persisted."""

import asyncio
import secrets
import time

import storage
from core import models
from providers import account, upstream

pending = set()


async def sample(team, t, body, primary, obj):
    if (
        not t.shadow_percent
        or len(models) < 2
        or len(pending) >= 8
        or secrets.randbelow(100) >= t.shadow_percent
        or body.get("tools")
        or body.get("stream")
        or body.get("response_format")
        or primary["fallback"]
    ):
        return
    candidate = next(p for p in models if p != primary["provider"])
    task = asyncio.create_task(compare(team, candidate, body, primary, obj))
    pending.add(task)
    task.add_done_callback(pending.discard)


async def compare(team, p, body, primary, obj):
    tr = dict(
        team=team,
        id=secrets.token_hex(12),
        ts=time.time(),
        route="shadow",
        provider=p,
        parent=primary["id"],
        baseline=primary["provider"],
        baseline_ms=primary["ms"],
        baseline_cost=primary["cost"],
        status=200,
        tokens=0,
        cost=0,
        cache=False,
        fallback=False,
    )
    start = time.monotonic()
    try:
        storage.reserve(
            tr,
            body,
            int(body.get("max_completion_tokens", body.get("max_tokens", 512))),
        )
        async with asyncio.timeout(45):
            gen = upstream(p, body)
            try:
                result = await anext(gen)
            finally:
                await gen.aclose()
        account(tr, result)

        def answer(x):
            return (x["choices"][0]["message"]["content"] or "").strip().casefold()

        tr["match"] = answer(result) == answer(obj)
    except Exception as exc:
        tr["status"] = getattr(exc, "status_code", 502)
    finally:
        storage.settle(tr)
        tr["ms"] = round(1000 * (time.monotonic() - start), 2)
        storage.enqueue(tr)

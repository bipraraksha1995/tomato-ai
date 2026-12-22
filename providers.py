import asyncio
import json
import random
import secrets
import time
from collections import defaultdict

import httpx
from fastapi import HTTPException

from core import demo, env, models, rates

client = httpx.AsyncClient(timeout=httpx.Timeout(25, connect=5), trust_env=False)
failures = defaultdict(int)
opens = defaultdict(float)
latency = {"gemini": 1.0, "groq": 0.3}


class Unavailable(Exception):
    pass


def order(model, t, trace):
    if len(models) == 1:
        return list(models)
    for p, (m, _) in models.items():
        if model == m:
            return [p, *[q for q in models if q != p]]
    route = t.policy
    first = (
        min(rates, key=lambda p: sum(rates[p]))
        if route == "cheapest"
        else min(latency, key=latency.get)
        if route == "fastest"
        else "gemini"
    )
    pair = [first, next(p for p in models if p != first)]
    if t.experiment_enabled or t.candidate_percent:
        trace["arm"] = (
            "candidate" if secrets.randbelow(100) < t.candidate_percent else "control"
        )
        if trace["arm"] == "candidate":
            pair.reverse()
    return pair


async def upstream(p, b):
    model, url = models[p]
    k = env(p.upper() + "_API_KEY")
    if demo:
        url = env("FIXTURE", "http://127.0.0.1:8003") + "/" + p
    elif not k:
        raise Unavailable()
    stream = b.get("stream", False)
    payload = dict(b, model=model)
    if p == "groq" and model.startswith("openai/gpt-oss"):
        payload.setdefault("reasoning_effort", "low")
    if stream:
        payload["stream_options"] = {"include_usage": True}
    else:
        payload.pop("stream_options", None)
    async with client.stream(
        "POST",
        url + "/chat/completions",
        json=payload,
        headers={"Authorization": "Bearer " + ("fixture" if demo else k)},
    ) as res:
        if res.status_code >= 400:
            raise Unavailable(res.status_code)
        if not stream:
            data = json.loads(await res.aread())
            if not data.get("choices") or not data.get("usage"):
                raise Unavailable()
            yield data
        else:
            async for line in res.aiter_lines():
                if line.startswith("data:"):
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    obj = json.loads(data)
                    if "error" in obj:
                        raise Unavailable()
                    if not obj.get("usage") and obj.get("x_groq", {}).get("usage"):
                        obj["usage"] = obj["x_groq"]["usage"]
                    yield obj
            raise Unavailable()


async def connect(b, pair, chaos, tr):
    for i, p in enumerate(pair):
        if i:
            tr["fallback"] = True
        if p == chaos or opens[p] > time.monotonic():
            continue
        if opens[p]:
            opens[p] = float("inf")  # one half-open probe
        for attempt in range(2):
            start = time.monotonic()
            tr["attempts"].append(p)
            gen = upstream(p, b)
            try:
                first = await anext(gen)
                tr["upstream_ms"] = tr.get("upstream_ms", 0) + 1000 * (
                    time.monotonic() - start
                )
                failures[p] = opens[p] = 0
                latency[p] = 0.8 * latency[p] + 0.2 * (time.monotonic() - start)
                tr["provider"] = p
                return first, gen
            except asyncio.CancelledError:
                if opens[p] == float("inf"):
                    opens[p] = time.monotonic() + 20
                raise
            except (Unavailable, httpx.HTTPError, ValueError, StopAsyncIteration) as e:
                tr["upstream_ms"] = tr.get("upstream_ms", 0) + 1000 * (
                    time.monotonic() - start
                )
                await gen.aclose()
                if (
                    isinstance(e, Unavailable)
                    and e.args
                    and e.args[0] < 500
                    and e.args[0] not in (408, 429)
                ):
                    opens[p] = 0
                    break
                failures[p] += 1
                if failures[p] >= 3:
                    opens[p] = time.monotonic() + 20
                    break
                if not attempt:
                    await asyncio.sleep(0.07 + random.random() * 0.05)
    raise HTTPException(503, "All providers unavailable")


def account(tr, obj):
    u = obj.get("usage")
    if u:
        a, b = rates[tr["provider"]]
        tr["tokens"] += u["total_tokens"]
        tr["cost"] += (a * u["prompt_tokens"] + b * u["completion_tokens"]) / 1e6

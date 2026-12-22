import json
import re
import secrets
import threading
import time

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from jsonschema import Draft202012Validator, SchemaError
from starlette.background import BackgroundTask

import shadow
import storage as store
from core import (
    clean,
    create,
    db,
    demo,
    digest,
    hooks,
    init,
    models,
    postgres_url,
    render,
)
from providers import Unavailable, account, connect, order

init()
threading.Thread(target=store.drain, daemon=True).start()
app = FastAPI(title="Tomato · Gateway")


@app.exception_handler(HTTPException)
@app.exception_handler(RequestValidationError)
async def error(r, e):
    status = getattr(e, "status_code", 400)
    return JSONResponse(
        {
            "error": {
                "message": getattr(e, "detail", "Invalid request"),
                "type": "rate_limit_error" if status == 429 else "request_error",
                "code": status,
            }
        },
        status,
    )


@app.get("/health")
def health():
    return dict(
        mode="fixture" if demo else "live",
        storage="postgres" if postgres_url else "sqlite",
        providers=list(models),
        encoder="potion-base-2M" if store.encoder else "hash",
        dropped=store.dropped,
        queued=store.events.qsize(),
    )


if hooks:
    app.post("/api/eval/team")(create)

    @app.get("/api/eval/providers")
    def providers():
        return dict(providers=list(models))


def frame(obj):
    return "data: " + json.dumps(obj) + "\n\n"


async def relay(first, gen, tr, finish, include):
    try:
        obj = first
        while True:
            if obj.get("usage") and not tr["tokens"]:
                account(tr, obj)
            if include or obj.get("choices"):
                yield frame(obj)
            waiting = time.perf_counter()
            obj = await anext(gen, None)
            tr["upstream_ms"] += 1000 * (time.perf_counter() - waiting)
            if obj is None:
                break
        if not tr["tokens"]:
            tr["usage_missing"] = True
        yield "data: [DONE]\n\n"
    except (Unavailable, httpx.HTTPError, ValueError):
        tr["status"] = 502
        yield frame({"error": {"message": "Interrupted provider stream"}})
    except BaseException:
        tr["status"] = 499
        raise
    finally:
        if not tr["tokens"]:
            tr["usage_missing"] = True
        finish()
        await gen.aclose()


@app.post("/v1/chat/completions")
async def chat(r: Request, b: dict):
    start = time.perf_counter()
    tr = dict(
        id=secrets.token_hex(12),
        ts=time.time(),
        team=None,
        route=None,
        provider=None,
        tokens=0,
        cost=0,
        cache=False,
        fallback=False,
        status=200,
        attempts=[],
    )
    streaming = False

    def finish():
        if tr.get("reserved"):
            store.settle(tr)
        tr["ms"] = round(1000 * (time.perf_counter() - start), 2)
        tr["overhead_ms"] = round(tr["ms"] - tr.get("upstream_ms", 0), 3)
        store.enqueue(tr)

    try:
        auth = r.headers.get("authorization", "")
        if not auth.startswith("Bearer "):
            raise HTTPException(401, "Bearer key required")
        key = digest(auth[7:])
        team, t = store.authorize(key, tr)
        tr.update(team=team, route=t.policy)
        if len(json.dumps(b)) > 512000:
            raise HTTPException(413, "Request too large")
        if "prompt_name" in b:
            name = b.pop("prompt_name")
            with db() as c:
                text, v = render(
                    c, name, b.pop("prompt_version", None), b.pop("variables", {})
                )
            b["messages"] = [dict(role="user", content=text)]
            tr.update(prompt=clean(name), version=v)
        if (
            not isinstance(b.get("messages"), list)
            or not b["messages"]
            or b.get("n", 1) != 1
        ):
            raise HTTPException(400, "Expected messages and n=1")
        raw = json.dumps(b, ensure_ascii=False)
        if any(x and x.casefold() in raw.casefold() for x in t.blocked_topics):
            raise HTTPException(403, "Blocked topic")
        original = b
        b = clean(b)
        if not isinstance(b.get("stream", False), bool):
            raise HTTPException(400, "Invalid stream")
        pair = order(b.get("model"), t, tr)
        chaos = (
            r.headers.get("x-tomato-chaos", "").removeprefix("fail-provider=")
            if hooks
            else ""
        )
        stream = b.get("stream", False)
        fmt = b.get("response_format", {})
        validator = None
        if fmt.get("type") == "json_schema":
            schema = fmt["json_schema"]["schema"]
            if re.search(r'"\$(?:dynamicRef|ref)"\s*:\s*"(?!#)', json.dumps(schema)):
                raise HTTPException(400, "External refs disabled")
            Draft202012Validator.check_schema(schema)
            validator = Draft202012Validator(schema)
            b["stream"] = False
            b["response_format"] = {"type": "json_object"}
            b["messages"].insert(
                0,
                dict(
                    role="system", content="Return JSON matching " + json.dumps(schema)
                ),
            )
        if "max_completion_tokens" in b and "max_tokens" in b:
            raise HTTPException(400, "Choose one output limit")
        cap = int(b.get("max_completion_tokens", b.get("max_tokens", 512)))
        if not 1 <= cap <= 32768:
            raise HTTPException(400, "Invalid output limit")
        if "max_completion_tokens" not in b:
            b["max_tokens"] = cap
        headers = {"X-Trace-Id": tr["id"], "X-Cache": "MISS"}
        bypass = b.pop("no_cache", False)
        slot = None
        last = b["messages"][-1]
        if (
            not bypass
            and not stream
            and not chaos
            and not validator
            and not b.get("tools")
            and t.ttl
            and last["role"] == "user"
            and isinstance(last["content"], str)
            and clean(original) == original
            and b.get("temperature", 0) == 0
            and "arm" not in tr
        ):
            cached, slot = store.lookup(team, b, t, pair[0])
            if cached:
                tr.update(cache=True, provider=pair[0])
                headers.update({"X-Cache": "HIT", "X-Provider": pair[0]})
                cached.update(
                    usage=dict(total_tokens=0, prompt_tokens=0, completion_tokens=0),
                    id="chatcmpl-" + tr["id"],
                    created=int(time.time()),
                )
                return JSONResponse(cached, headers=headers)
        for attempt in range(2):
            store.reserve(tr, b, cap)
            tr["reserved"] = True
            tr["pre_ms"] = round(1000 * (time.perf_counter() - start), 3)
            obj, gen = await connect(b, pair, chaos, tr)
            headers["X-Provider"] = tr["provider"]
            headers["X-Fallback"] = str(tr["fallback"]).lower()
            if stream and not validator:
                include = b.get("stream_options", {}).get("include_usage")
                streaming = True
                return StreamingResponse(
                    relay(obj, gen, tr, finish, include),
                    media_type="text/event-stream",
                    headers=headers,
                )
            await gen.aclose()
            account(tr, obj)
            if not validator:
                break
            content = obj["choices"][0]["message"]["content"]
            try:
                if validator.is_valid(json.loads(content)):
                    break
            except (ValueError, TypeError):
                pass
            if attempt:
                raise HTTPException(422, "Schema failed after repair")
            store.settle(tr)
            tr["repair"] = True
            tr["prior"] = (tr["tokens"], tr["cost"])
            b["messages"] += [
                dict(role="assistant", content=clean(content or "")),
                dict(
                    role="user", content="Repair JSON to satisfy the required schema."
                ),
            ]
        if (
            slot
            and clean(obj["choices"]) == obj["choices"]
            and not tr["fallback"]
            and obj["choices"][0]["finish_reason"] == "stop"
        ):
            store.remember(slot, obj, t.ttl)
        if stream:
            choice = obj["choices"][0]
            chunk = dict(
                obj,
                object="chat.completion.chunk",
                choices=[dict(index=0, delta=choice["message"], finish_reason="stop")],
            )
            return StreamingResponse(
                iter([frame(chunk), "data: [DONE]\n\n"]),
                media_type="text/event-stream",
                headers=headers,
            )
        background = None
        if not bypass and not chaos and not validator and t.shadow_percent:
            background = BackgroundTask(shadow.sample, team, t, b, tr, obj)
        return JSONResponse(obj, headers=headers, background=background)
    except HTTPException as e:
        tr["status"] = e.status_code
        raise
    except (TypeError, ValueError, KeyError, AttributeError, SchemaError, IndexError):
        tr["status"] = 400
        raise HTTPException(400, "Invalid completion payload")
    except BaseException:
        tr["status"] = 500
        raise
    finally:
        if not streaming:
            finish()

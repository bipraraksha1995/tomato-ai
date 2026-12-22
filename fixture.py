"""Offline protocol fixture. Never mounted by the live gateway."""

import asyncio
import json
import secrets
import time

from fastapi import FastAPI
from fastapi.responses import StreamingResponse

app = FastAPI()


@app.post("/{provider}/chat/completions")
async def mock(provider: str, b: dict):
    messages = b["messages"]
    text = str(messages[-1]["content"])
    base = dict(
        id="chatcmpl-" + secrets.token_hex(6),
        created=int(time.time()),
        model=b["model"],
    )
    m = dict(role="assistant", content="Fixture reply: " + text)
    reason = "stop"
    if b.get("tools"):
        seen = [x["name"] for x in messages if x["role"] == "tool"]
        names = [x["function"]["name"] for x in b["tools"]]
        todo = next((x for x in names if x not in seen), None)
        if todo:
            reason = "tool_calls"
            m.update(
                content=None,
                tool_calls=[
                    dict(
                        id="call_" + secrets.token_hex(4),
                        type="function",
                        function=dict(
                            name=todo,
                            arguments=json.dumps(
                                {
                                    "order_id": "T102"
                                    if "T102" in str(messages)
                                    else "T101"
                                }
                            ),
                        ),
                    )
                ],
            )
        else:
            m["content"] = "Resolution: " + text
    elif "response_format" in b:
        m["content"] = '{"ok":true}' if "Repair" in text else "invalid"
    elif "refund or other" in text or "money-back request" in text:
        query = text.split(":")[-1].lower()
        m["content"] = (
            "refund"
            if "refund" in query
            or ("money-back request" in text and "money back" in query)
            else "other"
        )
    u = dict(prompt_tokens=12, completion_tokens=6, total_tokens=18)
    if not b.get("stream"):
        return dict(
            **base,
            object="chat.completion",
            choices=[dict(index=0, message=m, finish_reason=reason)],
            usage=u,
        )

    async def events():
        if "tool_calls" in m:
            m["tool_calls"][0]["index"] = 0
        for delta, finish in [({"role": "assistant"}, None), (m, None), ({}, reason)]:
            chunk = dict(
                **base,
                object="chat.completion.chunk",
                choices=[dict(index=0, delta=delta, finish_reason=finish)],
            )
            yield "data: " + json.dumps(chunk) + "\n\n"
            await asyncio.sleep(0.005)
        yield (
            "data: "
            + json.dumps(
                dict(**base, object="chat.completion.chunk", choices=[], usage=u)
            )
            + "\n\ndata: [DONE]\n\n"
        )

    return StreamingResponse(events(), media_type="text/event-stream")

"""Order ID checks and refund decisions are enforced outside the model."""

import json

import httpx
from fastapi import FastAPI, HTTPException, Request

from core import db, gateway

app = FastAPI(title="Tomato · Refund desk")
with db() as c:
    c.executescript("""
    create table if not exists orders(id text primary key,amount integer,eligible integer,refunded integer default 0);
    insert into orders(id,amount,eligible) values('T101',349,1),('T102',180,0) on conflict do nothing;
    """)
tools = [
    dict(
        type="function",
        function=dict(
            name=name,
            description=desc,
            parameters=dict(
                type="object",
                properties={"order_id": {"type": "string"}},
                required=["order_id"],
                additionalProperties=False,
            ),
        ),
    )
    for name, desc in [
        ("lookup_order", "Check eligibility and INR amount"),
        ("refund_order", "Issue refund once after checking eligibility"),
    ]
]


@app.post("/refund")
async def refund(r: Request, b: dict):
    oid = b["order_id"]
    if oid not in ("T101", "T102"):
        raise HTTPException(404)
    messages = [
        dict(
            role="system",
            content="First call lookup_order. Then if eligible call refund_order. Use the specified order ID. Summarize only confirmed results.",
        ),
        dict(role="user", content="Refund order " + oid),
    ]
    traces = []
    actions = []
    async with httpx.AsyncClient(timeout=120, trust_env=False) as client:
        for _ in range(5):
            res = await client.post(
                gateway + "/v1/chat/completions",
                headers={"Authorization": r.headers.get("authorization", "")},
                json=dict(model="auto", messages=messages, tools=tools, temperature=0),
            )
            if res.status_code != 200:
                raise HTTPException(res.status_code, "Gateway rejected request")
            traces.append(res.headers["x-trace-id"])
            m = res.json()["choices"][0]["message"]
            messages.append(m)
            if not m.get("tool_calls"):
                return dict(reply=m["content"], actions=actions, traces=traces)
            for call in m["tool_calls"]:
                f = call["function"]
                name = f["name"]
                if json.loads(f["arguments"]).get("order_id") != oid or name not in (
                    "lookup_order",
                    "refund_order",
                ):
                    raise HTTPException(422, "Invalid tool request")
                with db(True) as c:
                    changed = 0
                    if name == "refund_order" and any(
                        a["tool"] == "lookup_order" for a in actions
                    ):
                        changed = c.execute(
                            "update orders set refunded=1 where id=? and eligible=1 and refunded=0",
                            (oid,),
                        ).rowcount
                    state = dict(
                        c.execute("select * from orders where id=?", (oid,)).fetchone()
                    )
                actions.append(dict(tool=name, changed=changed, **state))
                messages.append(
                    dict(
                        role="tool",
                        tool_call_id=call["id"],
                        name=name,
                        content=json.dumps(actions[-1]),
                    )
                )
    raise HTTPException(502, "Tool loop limit")

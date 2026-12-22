import json
import math

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from examples import dataset, quick
from showcase import demonstrate
from spend_mcp import dispatch
from core import models, Team, admin, clean, create, db, demo, init, issue

init()
app = FastAPI(title="Tomato · Control")


api = APIRouter(prefix="/api", dependencies=[Depends(admin)])


@app.get("/")
def home():
    return FileResponse("index.html")


api.post("/teams")(create)


@api.put("/teams/{i}")
def update(i: int, t: Team):
    with db(True) as c:
        if not c.execute(
            "update teams set config=? where id=?", (t.model_dump_json(), i)
        ).rowcount:
            raise HTTPException(404)
        c.execute("delete from cache where team=?", (i,))
    return t


@api.post("/teams/{i}/keys")
def add(i: int):
    with db(True) as c:
        if not c.execute("select 1 from teams where id=?", (i,)).fetchone():
            raise HTTPException(404)
        return issue(c, i)


@api.delete("/keys/{h}")
def revoke(h: str):
    with db(True) as c:
        return {"removed": c.execute("delete from keys where hash=?", (h,)).rowcount}


@api.post("/prompts/{name}")
def save(name: str, b: dict):
    with db(True) as c:
        v = c.execute(
            "select coalesce(max(version),0)+1 from prompts where name=?", (name,)
        ).fetchone()[0]
        c.execute(
            "insert into prompts values(?,?,?,0)", (clean(name), v, clean(b["body"]))
        )
        return {"version": v}


@api.post("/prompts/{name}/{v}/promote")
def promote(name: str, v: int):
    with db(True) as c:
        render_row = c.execute(
            "select 1 from prompts where name=? and version=?", (name, v)
        ).fetchone()
        if not render_row:
            raise HTTPException(404)
        c.execute(
            "update prompts set live=case when version=? then 1 else 0 end where name=?",
            (v, name),
        )
        return {"live": v}


class Run(BaseModel):
    team: int
    prompt: str = "intent"
    versions: list[int] = [1, 2]
    dataset: list[dict] = Field(
        default=[
            {"text": "I want a refund", "expected": "refund"},
            {"text": "Give me my money back", "expected": "refund"},
            {"text": "Where is my order?", "expected": "other"},
        ],
        min_length=1,
        max_length=100,
    )


@api.post("/runs")
def schedule(run: Run):
    with db(True) as c:
        if any(not isinstance(row.get("expected"), str) for row in run.dataset):
            raise HTTPException(422, "Each sample requires an expected label")
        if not 1 <= len(run.versions) <= 10:
            raise HTTPException(422, "Choose 1 to 10 versions")
        if not c.execute("select 1 from teams where id=?", (run.team,)).fetchone():
            raise HTTPException(404)
        return {
            "job": c.execute(
                "insert into jobs(spec) values(?) returning id",
                (json.dumps(clean(run.model_dump())),),
            ).fetchone()[0]
        }


def stats(rows):
    ms = sorted(x["ms"] for x in rows)
    n = len(ms)
    return dict(
        requests=n,
        p50=ms[math.ceil(0.5 * n) - 1] if n else 0,
        p95=ms[math.ceil(0.95 * n) - 1] if n else 0,
        errors=sum(x["status"] >= 400 for x in rows) / max(n, 1),
        hit_rate=sum(x["cache"] for x in rows) / max(n, 1),
        spend=sum(x["cost"] for x in rows),
    )


@api.get("/overview")
def overview():
    with db() as c:
        teams = [
            dict(
                id=i,
                config=Team.model_validate_json(conf).model_dump(),
                tokens=t,
                spend=s,
                keys=[
                    k[0] for k in c.execute("select hash from keys where team=?", (i,))
                ],
            )
            for i, conf, t, s in c.execute("select * from teams order by id")
        ]
        rows = [
            json.loads(x[0])
            for x in c.execute("select data from traces order by ts desc limit 1000")
        ]
        prompts = [
            dict(x) for x in c.execute("select * from prompts order by name,version")
        ]
        jobs = [
            dict(id=i, spec=json.loads(s), result=json.loads(r) if r else None)
            for i, s, r in c.execute("select * from jobs order by id desc limit 20")
        ]
    comparisons = [x for x in rows if x["route"] == "shadow"]
    rows = [x for x in rows if x["route"] != "shadow"]
    for team in teams:
        team["metrics"] = stats([x for x in rows if x["team"] == team["id"]])
    return dict(
        model_count=len(models),
        datasets={"Quick": quick, "Bilingual": dataset},
        comparisons=comparisons[:100],
        mode="fixture" if demo else "live",
        teams=teams,
        prompts=prompts,
        jobs=jobs,
        traces=rows[:100],
        stats=stats(rows),
        experiment={
            a: stats([x for x in rows if x.get("arm") == a])
            for a in ("control", "candidate")
        },
    )


@api.post("/demo")
async def demo_run():
    return {"results": await demonstrate()}


@api.post("/mcp")
def mcp(message: dict):
    from fastapi import Response

    if "id" not in message:
        return Response(status_code=202)
    envelope = {"id": message["id"], "jsonrpc": "2.0"}
    try:
        return dict(
            envelope, result=dispatch(message["method"], message.get("params", {}))
        )
    except LookupError:
        return dict(envelope, error=dict(code=-32601, message="Unknown method"))
    except (ValueError, TypeError, AttributeError):
        return dict(envelope, error=dict(code=-32602, message="Invalid arguments"))


app.include_router(api)

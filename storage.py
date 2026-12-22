import json
import re
import sqlite3
import time
from queue import Full, Queue

import numpy as np
import psycopg
from fastapi import HTTPException

import vectors
from core import Team, db, demo, digest, env, models, rates

events = Queue(10000)
dropped = 0


def enqueue(tr):
    global dropped
    try:
        events.put_nowait(tr)
    except Full:
        dropped += 1


def drain():
    while True:
        batch = [events.get()]
        while len(batch) < 100 and not events.empty():
            batch.append(events.get_nowait())
        while True:
            try:
                with db() as c:
                    c.executemany(
                        "insert into traces values(?,?,?)",
                        [(x["ts"], x["team"], json.dumps(x)) for x in batch],
                    )
                break
            except (sqlite3.Error, psycopg.Error):
                time.sleep(0.25)


def authorize(key, tr):
    now = time.time()
    with db(True) as c:
        row = c.execute(
            "select hits,team,config from keys join teams on team=id where hash=?",
            (key,),
        ).fetchone()
        if not row:
            raise HTTPException(401, "Invalid API key")
        tr["team"] = row["team"]
        t = Team.model_validate_json(row["config"])
        hits = [x for x in json.loads(row["hits"]) if x > now - 60]
        if len(hits) >= t.rpm:
            raise HTTPException(429, "Key RPM exceeded")
        c.execute(
            "update keys set hits=? where hash=?", (json.dumps(hits + [now]), key)
        )
        return row["team"], t


def reserve(tr, b, cap):
    n = len(json.dumps(b).encode()) + 32
    cost = max((a * n + d * cap) / 1e6 for a, d in rates.values())
    with db(True) as c:
        c.execute("delete from holds where expires<?", (time.time(),))
        config, tokens, spent = c.execute(
            "select config,tokens,spend from teams where id=?", (tr["team"],)
        ).fetchone()
        t = Team.model_validate_json(config)
        x, y = c.execute(
            "select coalesce(sum(tokens),0),coalesce(sum(cost),0) from holds where team=?",
            (tr["team"],),
        ).fetchone()
        if env("TOTAL_BUDGET_INR"):
            used = c.execute("select coalesce(sum(spend),0) from teams").fetchone()[0]
            held = c.execute("select coalesce(sum(cost),0) from holds").fetchone()[0]
            if used + held + cost > float(env("TOTAL_BUDGET_INR")):
                raise HTTPException(429, "Deployment budget exhausted")
        if tokens + x + n + cap > t.token_budget or spent + y + cost > t.budget_inr:
            raise HTTPException(
                429, "Team token or INR budget insufficient for reserved maximum"
            )
        c.execute(
            "insert into holds values(?,?,?,?,?)",
            (tr["id"], tr["team"], n + cap, cost, time.time() + 300),
        )


def settle(tr):
    with db(True) as c:
        if c.execute("delete from holds where id=?", (tr["id"],)).rowcount:
            c.execute(
                "update teams set tokens=tokens+?,spend=spend+? where id=?",
                (
                    tr["tokens"] - tr.get("prior", (0, 0))[0],
                    tr["cost"] - tr.get("prior", (0, 0))[1],
                    tr["team"],
                ),
            )


# Local feature embedding with a domain synonym lexicon and optional pretrained encoder.
aliases = {
    "reimburse": "refund",
    "reimbursement": "refund",
    "repayment": "refund",
    "purchase": "order",
    "delivery": "shipping",
    "parcel": "package",
    "cost": "price",
    "obtain": "get",
    "status": "status",
    "track": "locate",
    "find": "locate",
    "return": "return",
    "cancelled": "canceled",
}
encoder = vectors.load()


def embedding(s):
    words = re.findall(r"\w+|[^\s\w]", s.casefold())
    terms = [aliases.get(w, w) for w in words if w not in ("please", "kindly")]
    if encoder:
        v = encoder(terms)
    else:
        v = np.zeros(512, dtype="f")
        for w in terms:
            v[int(digest(w)[:8], 16) % 512] += 1
    if not np.any(v):
        v[0] = 1
    return v / max(1e-9, np.linalg.norm(v)), terms


def lookup(team, b, t, p):
    last = b["messages"][-1]
    s = last["content"]
    v, terms = embedding(s)
    # Require same ordered core facts, including negatives and numbers.
    guard = [w for w in terms if w not in ("the", "a", "an")]
    context = {**b, "messages": [*b["messages"][:-1], dict(last, content=None)]}
    scope = digest(
        json.dumps(
            [
                context,
                p,
                models[p][0],
                demo,
                "potion-v1" if encoder else "hash",
                guard,
                len(v),
            ],
            sort_keys=True,
        )
    )
    with db() as c:
        for vec, ans in c.execute(
            "select vector,answer from cache where team=? and scope=? and expires>? order by expires desc limit 100",
            (team, scope, time.time()),
        ):
            if v @ np.frombuffer(vec, dtype="f") >= t.threshold - 1e-6:
                return json.loads(ans), None
    return None, (team, scope, v.tobytes())


def remember(slot, obj, ttl):
    with db(True) as c:
        c.execute("delete from cache where expires<?", (time.time(),))
        c.execute(
            "insert into cache values(?,?,?,?,?)",
            (*slot, json.dumps(obj, ensure_ascii=False), time.time() + ttl),
        )

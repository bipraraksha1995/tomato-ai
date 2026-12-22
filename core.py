import hashlib
import os
import re
import secrets
import sqlite3
import sys
import threading
from contextlib import contextmanager
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

env = os.getenv
demo = env("DEMO") == "1"
hooks = env("EVAL_HOOKS") == "1"
gateway = env("GATEWAY", "http://127.0.0.1:8000")
models = {
    "openai": (env("OPENAI_MODEL", "gpt-4o-mini"), "https://api.openai.com/v1"),
    "gemini": (
        env("GEMINI_MODEL", "gemini-3.1-flash-lite"),
        "https://generativelanguage.googleapis.com/v1beta/openai",
    ),
}
rates = {
    "openai": (float(env("OPENAI_IN", "13")), float(env("OPENAI_OUT", "52"))),
    "gemini": (float(env("GEMINI_IN", "22")), float(env("GEMINI_OUT", "130"))),
}


if not demo and env("OPENAI_ONLY", "0") == "1":
    models.pop("gemini")
    rates.pop("gemini")
else:
    models.pop("openai")
    rates.pop("openai")
    models["groq"] = (
        env("GROQ_MODEL", "openai/gpt-oss-20b"),
        "https://api.groq.com/openai/v1",
    )
    rates["groq"] = (float(env("GROQ_IN", "7")), float(env("GROQ_OUT", "26")))


def digest(x):
    return hashlib.sha256(x.encode()).hexdigest()


local = threading.local()
postgres_url = env("DATABASE_URL")
if postgres_url:
    from postgres import Postgres


def child_python(environment):
    if os.name == "nt" and sys.prefix != sys.base_prefix:
        environment["PYTHONPATH"] = os.path.join(sys.prefix, "Lib", "site-packages")
        return sys._base_executable
    return sys.executable


@contextmanager
def db(write=False):
    if postgres_url:
        if not hasattr(local, "db") or local.db.conn.closed:
            local.db = Postgres(postgres_url)
    elif not hasattr(local, "db"):
        local.db = sqlite3.connect(env("DB", "tomato.db"), timeout=5)
        local.db.row_factory = sqlite3.Row
        local.db.execute("pragma synchronous=normal")
    c = local.db
    try:
        if write:
            if postgres_url:
                c.begin_write()
            else:
                c.execute("begin immediate")
        yield c
        c.commit()
    except BaseException:
        c.rollback()
        raise


def init():
    with db() as c:
        c.executescript("""
        pragma journal_mode=wal;
        create table if not exists teams(id integer primary key, config text, tokens integer default 0, spend real default 0);
        create table if not exists keys(hash text primary key, team int, hits text default '[]');
        create table if not exists holds(id text primary key, team int, tokens int, cost real, expires real);
        create table if not exists cache(team int, scope text, vector blob, answer text, expires real);
        create index if not exists lookup on cache(team,scope,expires);
        create table if not exists traces(ts real, team int, data text);
        create index if not exists recent on traces(ts);
        create table if not exists prompts(name text, version int, body text, live int, primary key(name,version));
        create table if not exists jobs(id integer primary key, spec text, result text);
        insert into prompts values('intent',1,'Label the request refund or other. Request: {text}',1) on conflict do nothing;
        insert into prompts values('intent',2,'Return only refund for a money-back request, otherwise other. Input: {text}',0) on conflict do nothing;
        """)
    local.db.close()
    del local.db


class Team(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    name: str = Field(default="Sandbox", max_length=80)
    rpm: int = Field(default=60, ge=0)
    budget_inr: float = Field(default=100, ge=0)
    token_budget: int = Field(default=1000000, ge=0)
    blocked_topics: list[str] = []
    policy: Literal["cheapest", "fastest", "quality", "best quality"] = "cheapest"
    threshold: float = Field(default=0.97, ge=0, le=1)
    ttl: int = Field(default=600, ge=0)
    experiment_enabled: bool = False
    shadow_percent: int = Field(default=0, ge=0, le=100)
    candidate_percent: int = Field(default=0, ge=0, le=100)


def issue(c, i):
    k = "tom_" + secrets.token_urlsafe(32)
    c.execute("insert into keys(hash,team) values(?,?)", (digest(k), i))
    return dict(team=i, api_key=k)


def create(t: Team = Team()):
    with db(True) as c:
        return issue(
            c,
            c.execute(
                "insert into teams(config) values(?) returning id",
                (t.model_dump_json(),),
            ).fetchone()[0],
        )


def admin(r: Request):
    token = env("ADMIN_TOKEN")
    if not token or not secrets.compare_digest(
        r.headers.get("authorization", "").encode(), ("Bearer " + token).encode()
    ):
        raise HTTPException(401, "Admin token required")


patterns = [
    (
        "PHONE",
        r"(?<!\w)(?:(?:शून्य|ज़ीरो|जीरो|एक|दो|तीन|चार|पाँच|पांच|छह|छः|सात|आठ|नौ)[ -]*){10,12}",
    ),
    ("PAN", r"(?i)(?:पैन(?: कार्ड)?(?: नंबर)?)[ :–-]*[a-z]{5}\d{4}[a-z]"),
    ("EMAIL", r"[\w\u0900-\u097f.+-]+@[\w\u0900-\u097f.-]+\.[\w\u0900-\u097f]+"),
    ("PAN", r"(?i)\b[a-z]{5}\d{4}[a-z]\b"),
    ("AADHAAR", r"(?<!\d)\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)"),
    ("PHONE", r"(?<!\d)\+?(?:\d[(). \-]*){8,14}\d(?!\d)|\(\d{3}\)\s*\d{3}-\d{4}"),
]


def clean(v):
    if isinstance(v, str):
        for label, p in patterns:
            v = re.sub(p, "[" + label + "]", v)
    elif isinstance(v, list):
        return list(map(clean, v))
    elif isinstance(v, dict):
        return {clean(k): clean(x) for k, x in v.items()}
    return v


def render(c, name, v, values):
    row = c.execute(
        "select body,version from prompts where name=? and "
        + ("version=?" if v else "live=?"),
        (name, v or 1),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Unknown prompt version")
    try:
        return re.sub(r"\{(\w+)\}", lambda m: str(values[m[1]]), row[0]), row[1]
    except KeyError:
        raise HTTPException(400, "Missing prompt variable")

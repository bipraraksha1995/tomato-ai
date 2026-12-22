"""Read-only local stdio MCP server for daily spend queries."""

import datetime
import json
import sys

from core import db, postgres_url


def ranking(day):
    start = datetime.datetime.combine(
        day, datetime.time(), tzinfo=datetime.timezone.utc
    ).timestamp()
    with db() as c:
        return [
            dict(x)
            for x in c.execute(
                """
        select team,config::jsonb->>'name' as name,sum((data::jsonb->>'cost')::double precision) as inr
        from traces join teams on teams.id=traces.team where ts>=? and ts<?
        group by team,config order by inr desc"""
                if postgres_url
                else """
        select team,json_extract(config,'$.name') name,sum(json_extract(data,'$.cost')) inr
        from traces join teams on teams.id=traces.team where ts>=? and ts<?
        group by team order by inr desc""",
                (start, start + 86400),
            )
        ]


def dispatch(method, params):
    if method == "initialize":
        return dict(
            protocolVersion="2025-03-26",
            capabilities={"tools": {}},
            serverInfo={"name": "tomato-spend", "version": "1.0.0"},
        )
    if method == "ping":
        return {}
    if method == "tools/list":
        return {
            "tools": [
                dict(
                    name="team_spend",
                    description="Rank teams by INR spend on a UTC day, default yesterday",
                    inputSchema={
                        "type": "object",
                        "properties": {"day": {"type": "string", "format": "date"}},
                        "additionalProperties": False,
                    },
                )
            ]
        }
    if method == "tools/call" and params.get("name") == "team_spend":
        yesterday = datetime.datetime.now(
            datetime.timezone.utc
        ).date() - datetime.timedelta(days=1)
        day = datetime.date.fromisoformat(
            params.get("arguments", {}).get("day", str(yesterday))
        )
        return {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps({"day": str(day), "teams": ranking(day)}),
                }
            ]
        }
    raise LookupError()


if __name__ == "__main__":
    for line in sys.stdin:
        msg = {}
        try:
            msg = json.loads(line)
            if "id" not in msg:
                continue
            response = dict(result=dispatch(msg["method"], msg.get("params", {})))
        except LookupError:
            response = dict(error={"code": -32601, "message": "Unknown method"})
        except Exception:
            response = dict(error={"code": -32602, "message": "Check date and DB path"})
        print(json.dumps(dict(jsonrpc="2.0", id=msg.get("id"), **response)), flush=True)

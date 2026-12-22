import asyncio
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

import httpx


def test():
    with httpx.Client(
        base_url="http://127.0.0.1:18000", trust_env=False, timeout=30
    ) as c:
        for _ in range(30):
            try:
                if c.get("/health", timeout=0.4).json()["mode"] == "fixture":
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        else:
            raise RuntimeError("Startup failed")

        def team(**opts):
            return c.post("/api/eval/team", json=opts).raise_for_status().json()

        def auth(k):
            return {"Authorization": "Bearer " + k}

        def ask(k, text="hello", headers={}, **opts):
            return c.post(
                "/v1/chat/completions",
                headers={**auth(k), **headers},
                json=dict(
                    model="auto", messages=[dict(role="user", content=text)], **opts
                ),
            )

        t = team(rpm=500)
        key = t["api_key"]
        assert ask("invalid").status_code == 401
        assert ask(team(budget_inr=0)["api_key"]).status_code == 429
        assert ask(team(token_budget=10)["api_key"]).status_code == 429
        expiring = team(ttl=1)["api_key"]
        assert ask(expiring, "order 15").headers["x-cache"] == "MISS"
        assert ask(expiring, "order 15").headers["x-cache"] == "HIT"
        assert ask(expiring, "order 51").headers["x-cache"] == "MISS"
        time.sleep(1.1)
        assert ask(expiring, "order 15").headers["x-cache"] == "MISS"
        limited = team(rpm=1)["api_key"]
        assert ask(limited).is_success and ask(limited).status_code == 429
        assert (
            ask(team(blocked_topics=["fraud"])["api_key"], "Fraud").status_code == 403
        )
        for p in c.get("/api/eval/providers").json()["providers"]:
            res = ask(
                key, headers={"X-Tomato-Chaos": "fail-provider=" + p}
            ).raise_for_status()
            assert res.headers["x-provider"] != p
        print("Auth, RPM, budgets, policy, chaos passed")
        res = ask(key, "a@b.com 9876543210 / 1234 5678 9012 / ABCDE1234F")
        assert all(
            "[" + x + "]" in res.text for x in ("EMAIL", "PHONE", "AADHAAR", "PAN")
        ), res.text
        assert ask(key, "refund my purchase").headers["x-cache"] == "MISS"
        assert ask(key, "please refund my order").headers["x-cache"] == "HIT"
        assert ask(key, "do not refund my order").headers["x-cache"] == "MISS"
        assert ask(team()["api_key"], "refund my order").headers["x-cache"] == "MISS"
        res = ask(
            key,
            stream=True,
            tools=[{"function": {"name": "check"}, "type": "function"}],
        )
        assert "tool_calls" in res.text and "[DONE]" in res.text
        res = ask(
            key,
            response_format={
                "type": "json_schema",
                "json_schema": {"schema": {"type": "object", "required": ["ok"]}},
            },
        )
        assert res.is_success and "true" in res.text, res.text
        ab = team(candidate_percent=100)["api_key"]
        assert ask(ab, "candidate").headers["x-provider"] == "gemini"
        assert ask(team(policy="fastest")["api_key"], "quick").is_success
        print("Redaction, semantic cache, isolation, SSE tools, repair passed")
        r = (
            c.post(
                "http://127.0.0.1:18002/refund",
                headers=auth(key),
                json={"order_id": "T101"},
            )
            .raise_for_status()
            .json()
        )
        print(r)
        assert len(r["traces"]) == 3 and r["actions"][1]["changed"] == 1
        for oid in ["T101", "T102"]:
            repeat = (
                c.post(
                    "http://127.0.0.1:18002/refund",
                    headers=auth(key),
                    json={"order_id": oid},
                )
                .raise_for_status()
                .json()
            )
            assert repeat["actions"][1]["changed"] == 0
        hindi = ask(key, "मोबाइल नौ आठ सात छह पांच चार तीन दो एक शून्य और ९८७६५४३२१०")
        assert hindi.text.count("[PHONE]") == 2, hindi.text
        shadow_key = team(shadow_percent=100)["api_key"]
        primary = ask(shadow_key, "compare")
        assert primary.is_success
        admin = auth("test-only")
        assert (
            "Platform operations"
            in c.get("http://127.0.0.1:18001/").raise_for_status().text
        )
        assert c.get("http://127.0.0.1:18001/api/overview").status_code == 401
        url = "http://127.0.0.1:18001/api/"
        c.post(url + "prompts/intent/2/promote", headers=admin).raise_for_status()
        c.post(url + "runs", headers=admin, json={"team": t["team"]}).raise_for_status()
        for _ in range(80):
            time.sleep(0.2)
            state = c.get(url + "overview", headers=admin).raise_for_status().json()
            run = state["jobs"][0]["result"]
            if isinstance(run, list):
                break
        assert state["comparisons"][0]["parent"] == primary.headers["x-trace-id"]
        assert state["comparisons"][0]["match"]
        assert not any(
            pii in json.dumps(state) for pii in ["a@b.com", "9876543210", "ABCDE1234F"]
        )
        assert (
            c.post(
                "/v1/chat/completions",
                headers=auth(key),
                json=dict(prompt_name="intent", variables={"text": "money back"}),
            ).json()["choices"][0]["message"]["content"]
            == "refund"
        )
        assert state["comparisons"][0]["provider"] != primary.headers["x-provider"]
        assert len(run) == 4 and all(x["errors"] == 0 for x in run), run
        assert set(r["traces"]) <= {x["id"] for x in state["traces"]}
        assert any(x.get("repair") and x["tokens"] == 36 for x in state["traces"])
        assert (
            abs(
                state["teams"][0]["spend"]
                - sum(x["cost"] for x in state["traces"] if x["team"] == t["team"])
            )
            < 1e-7
        )
        import datetime

        from spend_mcp import dispatch

        today = str(datetime.datetime.now(datetime.timezone.utc).date())
        ranking = json.loads(
            dispatch("tools/call", dict(name="team_spend", arguments=dict(day=today)))[
                "content"
            ][0]["text"]
        )
        assert ranking["teams"][0]["team"] == t["team"]
        from core import local

        local.db.close()
        del local.db
        print(run)
        print("Refund, dashboard, settlement and evals passed")
        samples = state["datasets"]["Bilingual"]
        assert (
            len(samples) == 24 and sum(x["expected"] == "refund" for x in samples) == 12
        )
        assert c.post(url + "mcp", json={}).status_code == 401
        report = (
            c.post(
                url + "mcp",
                headers=admin,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "team_spend", "arguments": {"day": today}},
                },
            )
            .raise_for_status()
            .json()
        )
        assert json.loads(report["result"]["content"][0]["text"])["teams"]
        samples = (
            c.post(url + "demo", headers=admin, json={})
            .raise_for_status()
            .json()["results"]
        )
        assert len(samples) == 5 and all(s["status"] == 200 for s in samples), samples
        assert sum(s.get("redacted") is True for s in samples) == 2
        time.sleep(0.5)
        overview = c.get(url + "overview", headers=admin).json()
        assert all(x["requests"] for x in overview["experiment"].values())
        assert len(overview["comparisons"]) >= 3
        print("Demo, MCP and balanced dataset passed")
        asyncio.run(load(key))
        time.sleep(0.5)
        traces = c.get(url + "overview", headers=admin).json()["traces"][:50]
        print("Gateway overhead p95 ms", sorted(x["overhead_ms"] for x in traces)[47])
        print(
            "Admission to upstream dispatch p95 ms",
            sorted(x["pre_ms"] for x in traces)[47],
        )


async def load(key):
    async with httpx.AsyncClient(trust_env=False, timeout=60) as c:

        async def one(i):
            start = time.perf_counter()
            r = await c.post(
                "http://127.0.0.1:18000/v1/chat/completions",
                headers={"Authorization": "Bearer " + key},
                json={
                    "model": "auto",
                    "stream": True,
                    "messages": [{"role": "user", "content": str(i)}],
                },
            )
            assert "[DONE]" in r.text, r.text
            return (time.perf_counter() - start) * 1000

        times = sorted(await asyncio.gather(*(one(i) for i in range(50))))
        print("50 streams end-to-end p50/p95 ms", times[24], times[47])


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=".") as d:
        os.environ.pop("DATABASE_URL", None)
        if os.getenv("TEST_DATABASE_URL"):
            os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
        env = dict(
            os.environ,
            ADMIN_TOKEN="test-only",
            AGENT_URL="http://127.0.0.1:18002",
            GATEWAY="http://127.0.0.1:18000",
            FIXTURE="http://127.0.0.1:18003",
            DEMO="1",
            EVAL_HOOKS="1",
            DB=str(Path(d) / "test.db"),
            HOST="127.0.0.1",
        )
        import socket

        for port in range(18000, 18004):
            with socket.socket() as s:
                s.bind(("127.0.0.1", port))
        from core import child_python, init

        os.environ["DB"] = env["DB"]
        init()
        ps = []
        try:
            for i, m in enumerate(["gateway", "control", "agent", "fixture", "worker"]):
                ps.append(
                    subprocess.Popen(
                        [child_python(env)]
                        + (
                            ["worker.py"]
                            if i == 4
                            else [
                                "-m",
                                "uvicorn",
                                m + ":app",
                                "--port",
                                str(18000 + i),
                                "--no-access-log",
                                "--log-level",
                                "warning",
                            ]
                        ),
                        env=env,
                    )
                )
            test()
        finally:
            for p in ps:
                p.terminate()
            for p in ps:
                p.wait()

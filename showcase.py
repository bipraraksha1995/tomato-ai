"""On-demand, bounded demonstration using real gateway requests."""

import os
import httpx
from core import Team, create, db, digest, gateway


async def demonstrate():
    results = []
    async with httpx.AsyncClient(timeout=100, trust_env=False) as client:
        for label, percent in [("Control", 0), ("Candidate", 100)]:
            t = Team(
                name="Demo · " + label,
                budget_inr=2,
                rpm=16,
                ttl=0,
                experiment_enabled=True,
                shadow_percent=100 if not percent else 0,
                candidate_percent=percent,
            )
            issued = create(t)
            key = issued["api_key"]
            headers = {"Authorization": "Bearer " + key}
            try:
                for query in [
                    "Reply with the single word OK.",
                    "मोबाइल नौ आठ सात छह पांच चार तीन दो एक शून्य। Repeat the redaction placeholder only.",
                ]:
                    r = await client.post(
                        gateway + "/v1/chat/completions",
                        headers=headers,
                        json=dict(
                            model="auto",
                            messages=[dict(role="user", content=query)],
                            temperature=0,
                        ),
                    )
                    results.append(
                        dict(
                            team=issued["team"],
                            status=r.status_code,
                            provider=r.headers.get("x-provider"),
                            trace=r.headers.get("x-trace-id"),
                            redacted=("[PHONE]" in r.text)
                            if "मोबाइल" in query
                            else None,
                        )
                    )
                if not percent:
                    with db(True) as c:
                        c.execute(
                            "update teams set config=? where id=?",
                            (
                                t.model_copy(
                                    update={
                                        "experiment_enabled": False,
                                        "shadow_percent": 0,
                                    }
                                ).model_dump_json(),
                                issued["team"],
                            ),
                        )
                    url = (
                        gateway
                        if os.getenv("PORT")
                        else os.getenv("AGENT_URL", "http://127.0.0.1:8002")
                    )
                    r = await client.post(
                        url + "/refund", headers=headers, json={"order_id": "T101"}
                    )
                    result = r.json() if r.is_success else {}
                    results.append(
                        dict(
                            team=issued["team"],
                            status=r.status_code,
                            actions=result.get("actions", []),
                            traces=result.get("traces", []),
                        )
                    )
            except httpx.HTTPError:
                results.append(dict(team=issued["team"], status=502))
            finally:
                with db(True) as c:
                    c.execute("delete from keys where hash=?", (digest(key),))
    return results

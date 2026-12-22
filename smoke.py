"""Check a running fixture container or a live evaluation deployment."""

import sys
import time

import httpx

url = sys.argv[1].rstrip("/")
mode = sys.argv[2]
if mode not in ("fixture", "live"):
    raise SystemExit("Expected fixture or live")
if mode == "live" and "--paid" not in sys.argv:
    raise SystemExit("Add --paid for live checks")
with httpx.Client(base_url=url, timeout=90, trust_env=False) as c:
    for _ in range(60):
        try:
            r = c.get("/health", timeout=3)
            if r.is_success:
                break
        except httpx.HTTPError:
            pass
        time.sleep(1)
    else:
        raise SystemExit("Gateway unavailable")
    status = r.json()
    assert status["mode"] == mode and status["encoder"] == "potion-base-2M", status
    assert c.get("/api/overview").status_code == 401
    assert "Platform operations" in c.get("/").raise_for_status().text
    assert c.post("/v1/chat/completions", json={}).status_code == 401
    names = c.get("/api/eval/providers").raise_for_status().json()["providers"]
    assert set(names) == {"gemini", "groq"}
    key = (
        c.post(
            "/api/eval/team",
            json={"name": "Deployment check", "rpm": 2, "budget_inr": 1},
        )
        .raise_for_status()
        .json()["api_key"]
    )
    c.headers["Authorization"] = "Bearer " + key
    for p in names:
        body = {
            "model": "auto",
            "messages": [{"role": "user", "content": "Say OK"}],
            "stream": True,
        }
        res = c.post(
            "/v1/chat/completions",
            headers={"X-Tomato-Chaos": "fail-provider=" + p},
            json=body,
        ).raise_for_status()
        assert res.headers["x-provider"] in set(names) - {p} and "[DONE]" in res.text
    assert c.post("/v1/chat/completions", json=body).status_code == 429
    print("Deployment passed", mode, names)

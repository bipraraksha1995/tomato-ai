import json
import os
import time

import httpx

from core import db, digest, gateway, init, issue, models, rates


def run(spec):
    with db(True) as c:
        k = issue(c, spec["team"])["api_key"]
    results = []
    try:
        with httpx.Client(
            timeout=120, trust_env=False, headers={"Authorization": "Bearer " + k}
        ) as client:
            for v in spec["versions"]:
                for provider, (model, _) in models.items():
                    correct = errors = elapsed = cost = 0
                    misses = []
                    durations = []
                    for index, sample in enumerate(spec["dataset"], 1):
                        if index > 1 and not os.getenv("DEMO") == "1":
                            time.sleep(float(os.getenv("EVAL_DELAY", "6.2")))
                        start = time.perf_counter()
                        try:
                            res = client.post(
                                gateway + "/v1/chat/completions",
                                json=dict(
                                    model=model,
                                    prompt_name=spec["prompt"],
                                    prompt_version=v,
                                    variables=sample,
                                    temperature=0,
                                    no_cache=True,
                                ),
                            )
                            res.raise_for_status()
                            actual = res.headers["x-provider"]
                            data = res.json()
                            u = data["usage"]
                            a, b = rates[actual]
                            cost += (
                                a * u["prompt_tokens"] + b * u["completion_tokens"]
                            ) / 1e6
                            if actual != provider:
                                misses.append(dict(sample=index, reason="fallback"))
                                errors += 1
                            else:
                                matched = (
                                    data["choices"][0]["message"]["content"]
                                    .strip()
                                    .casefold()
                                    == sample["expected"].casefold()
                                )
                                correct += matched
                                if not matched:
                                    misses.append(dict(sample=index, reason="label"))
                        except Exception:
                            errors += 1
                            misses.append(dict(sample=index, reason="request"))
                        durations.append((time.perf_counter() - start) * 1000)
                        elapsed += durations[-1]
                    n = len(spec["dataset"])
                    results.append(
                        dict(
                            version=v,
                            model=model,
                            accuracy=correct / n,
                            count=n,
                            correct=correct,
                            misses=misses,
                            p95_ms=round(sorted(durations)[(95 * n - 1) // 100], 2),
                            mean_ms=round(elapsed / n, 2),
                            cost_inr=cost,
                            errors=errors,
                        )
                    )
        return results
    finally:
        with db(True) as c:
            c.execute("delete from keys where hash=?", (digest(k),))


if __name__ == "__main__":
    init()
    while True:
        with db(True) as c:
            job = c.execute(
                "select id,spec from jobs where result is null limit 1"
            ).fetchone()
            if job:
                c.execute("update jobs set result=? where id=?", ('"running"', job[0]))
        if not job:
            time.sleep(0.5)
            continue
        try:
            result = run(json.loads(job[1]))
        except Exception:
            result = "failed"
        with db(True) as c:
            c.execute(
                "update jobs set result=? where id=?", (json.dumps(result), job[0])
            )

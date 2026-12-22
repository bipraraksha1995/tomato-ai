"""Explicitly run paid smoke checks against an already running live stack."""

import os
import sys

import httpx

os.environ.setdefault("OPENAI_ONLY", "0")
from core import gateway, models

if __name__ == "__main__":
    if sys.argv[1:] != ["--paid"]:
        sys.exit("Pass --paid to allow real model calls")
    with httpx.Client(timeout=120, trust_env=False) as c:
        health = c.get(gateway + "/health").raise_for_status().json()
        if health["mode"] != "live":
            sys.exit("Live gateway required")
        c.headers["Authorization"] = "Bearer " + os.environ["TOMATO_KEY"]
        for provider in health["providers"]:
            model = models[provider][0]
            body = dict(
                model=model,
                messages=[
                    dict(role="user", content="Use lookup_order with order_id T101.")
                ],
                tool_choice="required",
                tools=[
                    dict(
                        type="function",
                        function=dict(
                            name="lookup_order",
                            parameters=dict(
                                type="object",
                                properties={"order_id": {"type": "string"}},
                                required=["order_id"],
                            ),
                        ),
                    )
                ],
            )
            for stream in (False, True):
                res = c.post(
                    gateway + "/v1/chat/completions", json=dict(body, stream=stream)
                ).raise_for_status()
                if res.headers["x-provider"] != provider:
                    sys.exit(provider + " failed over")
                if "tool_calls" not in res.text or (
                    stream and "[DONE]" not in res.text
                ):
                    sys.exit("Tool check failed")
                print(
                    provider, "stream" if stream else "JSON", res.headers["x-trace-id"]
                )
        result = (
            c.post("http://127.0.0.1:8002/refund", json={"order_id": "T101"})
            .raise_for_status()
            .json()
        )
        actions = result["actions"]
        if (
            not actions
            or actions[0]["tool"] != "lookup_order"
            or not actions[-1]["refunded"]
            or (
                not actions[0]["refunded"]
                and not any(
                    a["tool"] == "refund_order" and a["changed"] for a in actions
                )
            )
        ):
            sys.exit("Refund confirmation missing")
        print("Confirmed mock refund", result["traces"])

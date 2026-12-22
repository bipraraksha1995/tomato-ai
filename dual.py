"""Start a loopback-only Gemini and Groq gateway."""

import getpass
import os
import runpy
import secrets

if __name__ == "__main__":
    for provider in ("GEMINI", "GROQ"):
        name = provider + "_API_KEY"
        key = (
            os.getenv(name) or getpass.getpass(provider + " API key (hidden): ").strip()
        )
        if not key:
            raise SystemExit(name + " required")
        os.environ[name] = key
    os.environ.update(
        OPENAI_ONLY="0",
        DEMO="0",
        EVAL_HOOKS="1",
        DB="openai.db",
        HOST="127.0.0.1",
        GATEWAY="http://127.0.0.1:8000",
        ADMIN_TOKEN=secrets.token_urlsafe(24),
    )
    print("Admin token for http://127.0.0.1:8001", os.environ["ADMIN_TOKEN"])
    runpy.run_path("run.py", run_name="__main__")

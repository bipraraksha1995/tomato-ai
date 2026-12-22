"""Launch the local live stack with a session-only provider key."""

import getpass
import os
import runpy
import secrets

if __name__ == "__main__":
    key = (
        os.getenv("OPENAI_API_KEY")
        or getpass.getpass("OpenAI API key (hidden): ").strip()
    )
    if not key:
        raise SystemExit("OpenAI API key required")
    os.environ.update(
        OPENAI_API_KEY=key,
        OPENAI_ONLY="1",
        DEMO="0",
        EVAL_HOOKS="0",
        DB="openai.db",
        HOST="127.0.0.1",
        GATEWAY="http://127.0.0.1:8000",
        ADMIN_TOKEN=secrets.token_urlsafe(24),
    )
    print("Admin token for http://127.0.0.1:8001", os.environ["ADMIN_TOKEN"])
    runpy.run_path("run.py", run_name="__main__")

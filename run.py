import os
import subprocess
import sys
import time

from core import child_python, demo, env, init

if __name__ == "__main__":
    if not env("ADMIN_TOKEN"):
        sys.exit("Set ADMIN_TOKEN first")
    init()
    hosted = bool(env("PORT"))
    if hosted:
        os.environ["GATEWAY"] = "http://127.0.0.1:" + env("PORT")
        if not demo and not all(env(k) for k in ("GEMINI_API_KEY", "GROQ_API_KEY")):
            sys.exit("Set both provider keys")
    processes = []
    try:
        for port, module in enumerate(
            ["gateway", "control", "agent"] + (["fixture"] if demo else []), 8000
        ):
            if hosted and module in ("control", "agent"):
                continue
            host = env("HOST", "127.0.0.1")
            if hosted:
                if module == "gateway":
                    module = "deployment"
                    port = int(env("PORT"))
                    host = "0.0.0.0"
                else:
                    host = "127.0.0.1"
            processes.append(
                subprocess.Popen(
                    [
                        child_python(os.environ),
                        "-m",
                        "uvicorn",
                        module + ":app",
                        "--port",
                        str(port),
                        "--host",
                        host,
                        "--no-access-log",
                    ]
                )
            )
        processes.append(subprocess.Popen([child_python(os.environ), "worker.py"]))
        while all(p.poll() is None for p in processes):
            time.sleep(0.5)
    finally:
        for p in processes:
            p.terminate()
        for p in processes:
            p.wait()

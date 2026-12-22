"""Single ingress for hosted deployments. Keep admin APIs behind the admin token."""

from fastapi.responses import FileResponse

from agent import refund
from control import api
from gateway import app

app.include_router(api)
app.post("/refund")(refund)


@app.get("/", include_in_schema=False)
def console():
    return FileResponse(
        "index.html", headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"}
    )

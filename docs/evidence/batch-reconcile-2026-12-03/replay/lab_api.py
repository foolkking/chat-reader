"""Isolated receiver. Count real requests and inject one GET failure on demand."""
import os, re
from pathlib import Path
from app.main import app
from starlette.responses import Response

d = Path(os.environ["BATCH_LAB"])

@app.middleware("http")
async def count(request, call_next):
    path = request.url.path
    fault = d / "fail-one-read"
    if fault.exists() and request.method == "GET" and re.fullmatch(r"/api/extension/v1/imports/[\da-f-]{36}", path):
        fault.unlink()
        (d / "503-observed").touch()
        return Response(status_code=503)
    response = await call_next(request)
    if request.method == "POST" and path.startswith("/api/extension/v1/") and path.endswith(("/finish", "/commit")):
        with (d/"writes.tsv").open("a",encoding="ascii") as stream:
            stream.write(f"{path}\t{response.status_code}\n")
    return response

"""Apply response headers in place without relaying bodies through extra tasks."""
from collections.abc import Callable

from starlette.responses import Response
from starlette.types import Message, Send


LOGIN_POLL_PATH = "/api/auth/login/admission"


def on_response_start(send: Send, prepare: Callable[[Response], None]) -> Send:
    async def forward(message: Message) -> None:
        if message["type"] == "http.response.start":
            # Preserve repeated headers (notably Set-Cookie) and ASGI extensions.
            response = Response(status_code=message["status"])
            response.raw_headers = list(message.get("headers", ()))
            prepare(response)
            message = {**message, "headers": response.raw_headers}
        await send(message)

    return forward

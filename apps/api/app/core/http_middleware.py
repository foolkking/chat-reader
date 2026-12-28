"""Keep anonymous login polling on the request task."""
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import Message, Receive, Scope, Send


LOGIN_POLL_PATH = "/api/auth/login/admission"


class ReaderHTTPMiddleware(BaseHTTPMiddleware):
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (scope["type"] != "http" or scope["method"] != "POST"
                or scope["path"] != LOGIN_POLL_PATH):
            return await super().__call__(scope, receive, send)

        # This endpoint accepts no body and returns one short JSON response.
        # Two streaming middleware bridges per poll otherwise schedule thousands
        # of extra tasks before the first clients can receive their places.
        # Keep dispatch (origin checks, cache policy, logging) and the ASGI
        # router (CORS, validation, exception handlers) in their original order.
        async def call_next(request: Request) -> Response:
            start: Message | None = None
            response: Response | None = None

            async def collect(message: Message) -> None:
                nonlocal start, response
                if message["type"] == "http.response.start" and start is None:
                    start = message
                elif (message["type"] == "http.response.body" and start is not None
                      and response is None and not message.get("more_body", False)):
                    response = Response(message.get("body", b""), status_code=start["status"])
                    response.raw_headers = list(start.get("headers", []))
                else:
                    raise RuntimeError("Expected a single login poll response.")

            await self.app(request.scope, request.receive, collect)
            if response is None:
                raise RuntimeError("Missing login poll response.")
            return response

        result = await self.dispatch_func(Request(scope, receive), call_next)
        await result(scope, receive, send)

"""Security headers on API responses (#103), defence in depth next to nginx: every /api
response gets `X-Content-Type-Options: nosniff` and `Cache-Control: no-store`. Personal
data must not sit in browser, proxy or back/forward caches, whatever the format (JSON,
CSV and spreadsheet exports, redirects); the installable app (#133) caches no API
response either."""

from starlette.types import ASGIApp, Message, Receive, Scope, Send


class ApiSecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api"):
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                replaced = {b"x-content-type-options", b"cache-control"}
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() not in replaced
                ]
                headers.append((b"x-content-type-options", b"nosniff"))
                headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)

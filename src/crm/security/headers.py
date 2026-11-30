"""Security headers on API responses (#103), defence in depth next to nginx: every /api
response gets `X-Content-Type-Options: nosniff`, and JSON responses `Cache-Control:
no-store` (personal data must not sit in browser or proxy caches)."""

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
                json = _is_json(message)
                replaced = {b"x-content-type-options"} | ({b"cache-control"} if json else set())
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() not in replaced
                ]
                headers.append((b"x-content-type-options", b"nosniff"))
                if json:
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def _is_json(message: Message) -> bool:
    for key, value in message.get("headers", []):
        if key.lower() == b"content-type":
            return value.split(b";", 1)[0].strip().lower() == b"application/json"
    return False

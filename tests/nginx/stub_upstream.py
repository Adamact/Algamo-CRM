"""A stand-in for uvicorn on port 8100 for the nginx config test: JSON 200 for any
path, with the X-CRM-Staging-Gate header it was sent (null without one), so check.py can
see that nginx adds it on staging only. Standard library only; started by run.sh."""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def _reply(self) -> None:
        body = json.dumps(
            {
                "status": "ok",
                "path": self.path.split("?", 1)[0],
                "gate": self.headers.get("X-CRM-Staging-Gate"),
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _reply

    def log_message(self, format: str, *args: object) -> None:
        pass


if __name__ == "__main__":
    # run.sh binds it to the Docker bridge's gateway, where the nginx container reaches it.
    host = os.environ.get("STUB_HOST", "127.0.0.1")  # noqa: TID251 - test harness input
    ThreadingHTTPServer((host, 8100), Handler).serve_forever()

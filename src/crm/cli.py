"""The `crm` command line entry point. Later issues add subcommands here."""

import argparse
from collections.abc import Sequence


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run(
        "crm.main:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="crm", description="Älgamo CRM")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the API server")
    serve.add_argument("--host", default="127.0.0.1")
    # 8020, not 8000: Attestro's local dev server uses 8000.
    serve.add_argument("--port", type=int, default=8020)
    serve.add_argument("--reload", action="store_true", help="reload on code changes (dev)")
    serve.set_defaults(func=_serve)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

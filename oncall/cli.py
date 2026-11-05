"""`oncall` command line: serve, eval, openapi."""

import argparse
import json
import sys
import tempfile
from pathlib import Path

OPENAPI_PATH = Path("docs/openapi.json")
GATE_PASS_RATE = 1.0  # every scenario/seed must pass; tuned on these scenarios, so a regression gate only


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="oncall")
    sv = (sub := p.add_subparsers(dest="cmd", required=True)).add_parser("serve", help="run the HTTP API")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    e = sub.add_parser("eval", help="run the fault-injection scenario suite")
    e.add_argument("--seeds", type=int, default=10)
    e.add_argument("--gate", action="store_true", help="exit 1 below the pass-rate threshold")
    e.add_argument("--out", help="write the JSON result here")
    o = sub.add_parser("openapi", help="write docs/openapi.json")
    o.add_argument("--check", action="store_true", help="exit 1 if the committed spec drifted")
    args = p.parse_args(argv)

    if args.cmd == "serve":
        import logging

        import uvicorn

        logging.basicConfig(level=logging.INFO, format="%(message)s")

        from .api import create_app

        uvicorn.run(create_app(), host=args.host, port=args.port)
        return 0
    if args.cmd == "eval":
        from . import db, retrieval, scenarios
        from .config import Settings

        with tempfile.TemporaryDirectory() as tmp:
            s = Settings(database_url="sqlite://", report_dir=tmp, chat_webhook_url="")
            engine = db.make_engine(s.database_url)
            db.init(engine)
            retrieval.seed_postmortems(s.knowledge_dir, engine)
            res = scenarios.evaluate(engine, s, seeds=args.seeds)
        summary = {k: v for k, v in res.items() if k != "failures"}
        summary["pass_rate"] = round(res["total_passed"] / res["total_runs"], 4)
        text = json.dumps(summary, indent=2)
        print(text)
        if args.out:
            Path(args.out).write_text(text + "\n")
        if args.gate and summary["pass_rate"] < GATE_PASS_RATE:
            print(f"GATE FAILED: pass_rate {summary['pass_rate']} < {GATE_PASS_RATE}", file=sys.stderr)
            return 1
        return 0
    from .api import create_app
    from .config import Settings

    spec = json.dumps(create_app(Settings(database_url="sqlite://")).openapi(), indent=2) + "\n"
    if args.check:
        if not OPENAPI_PATH.exists() or OPENAPI_PATH.read_text() != spec:
            print("docs/openapi.json is stale; run `oncall openapi`", file=sys.stderr)
            return 1
        return 0
    OPENAPI_PATH.parent.mkdir(exist_ok=True)
    OPENAPI_PATH.write_text(spec)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

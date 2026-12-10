import argparse
import logging
import time
from pathlib import Path

from dotenv import load_dotenv

from rackroom_integration.rackroom import RackRoom

from .config import Settings
from .language import ALIASES
from .storage import Store
from .web import create_app


def main():
    load_dotenv(".env.disaster", override=False)
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["start", "migrate", "worker", "serve", "ingest", "provider-check", "audit-corpus"])
    parser.add_argument("--path", type=Path)
    parser.add_argument("--hazard", choices=sorted(ALIASES))
    parser.add_argument("--authority")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--tokenizer")
    args = parser.parse_args()
    if args.command == "audit-corpus":
        from .corpus import inventory

        if not args.path or not args.path.is_dir() or not args.output:
            parser.error("audit-corpus requires an existing --path and a new --output file")
        report = inventory(args.path, args.output, tokenizer_path=args.tokenizer or "")
        print(f"Inventoried {len(report['files'])} files; prepared "
              f"{len(report['evaluation_candidates'])} questions for manual review.")
        return
    try:
        settings = Settings.from_env()
    except (ValueError, KeyError):
        parser.error("Check the chatbot settings in .env.disaster.")
    if args.command == "start":
        from .local_start import start_local

        start_local(settings)
        return
    if args.command == "provider-check":
        with RackRoom(settings.gateway) as provider:
            print("Available model IDs:", ", ".join(provider.models()))
        return
    store = Store(settings)
    try:
        if args.command == "migrate":
            store.migrate()
        elif args.command == "serve":
            if not settings.development:
                parser.error("Use the production WSGI server when development mode is off")
            create_app(settings, store).run(host="127.0.0.1", port=5050)
        elif args.command == "ingest":
            from .corpus import discover, infer_hazard

            if not args.path or not args.path.is_dir() or not args.authority:
                parser.error("ingest requires an existing --path and --authority")
            for path in discover(args.path):
                hazard = args.hazard or infer_hazard(path.name)
                if not hazard:
                    logging.warning("Skipped a file with unknown hazard; select --hazard explicitly")
                    continue
                with path.open("rb") as stream:
                    try:
                        version = store.upload(path.name, stream.read(settings.max_upload + 1),
                                               path.stem, hazard, args.authority)
                    except ValueError:
                        logging.warning("Skipped invalid bulk upload")
                        continue
                logging.info("Queued version %s", version)
        else:
            with RackRoom(settings.gateway) as provider:
                next_maintenance = 0
                while True:
                    if time.monotonic() >= next_maintenance:
                        store.recover()
                        store.retention()
                        next_maintenance = time.monotonic() + 300
                    job = store.claim()
                    if job:
                        store.process(job, provider)
                    else:
                        time.sleep(2)
    finally:
        store.pool.close()
        if store.vectors:
            store.vectors.client.close()


if __name__ == "__main__":
    main()

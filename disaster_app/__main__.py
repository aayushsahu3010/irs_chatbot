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
    parser.add_argument("command", choices=["migrate", "worker", "serve", "ingest", "provider-check"])
    parser.add_argument("--path", type=Path)
    parser.add_argument("--hazard", choices=sorted(ALIASES))
    parser.add_argument("--authority")
    args = parser.parse_args()
    settings = Settings.from_env()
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
            from .ingestion import FORMATS

            if not args.path or not args.path.is_dir() or not args.hazard or not args.authority:
                parser.error("ingest requires an existing --path, --hazard and --authority")
            for path in sorted(args.path.rglob("*")):
                if path.is_file() and not path.is_symlink() and path.suffix.lower() in FORMATS:
                    with path.open("rb") as stream:
                        try:
                            version = store.upload(path.name, stream.read(settings.max_upload + 1),
                                                   path.stem, args.hazard, args.authority)
                        except ValueError:
                            logging.warning("Skipped invalid bulk upload")
                            continue
                    logging.info("Queued version %s", version)
        else:
            with RackRoom(settings.gateway) as provider:
                while True:
                    store.recover()
                    job = store.claim()
                    if job:
                        store.process(job, provider)
                    else:
                        time.sleep(2)
    finally:
        store.pool.close()


if __name__ == "__main__":
    main()

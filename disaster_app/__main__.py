import argparse
import json
import logging
import threading
import time
from pathlib import Path
from uuid import UUID

from dotenv import load_dotenv
from rackroom_integration.rackroom import GatewayError

from .inference import Inference

from .config import Settings
from .language import ALIASES
from .storage import Store
from .web import create_app


def _run_worker_loop(store, settings, concurrency, interval, stop_event):
    recovered = store.recover(recover_interrupted=True)
    if recovered["requeued"] or recovered["failed"]:
        logging.info("Recovered interrupted jobs on startup: %s", recovered)

    reconcile_summary = store.reconcile_incoming()
    if any(reconcile_summary.values()):
        logging.info("Initial incoming directory reconciliation: %s", reconcile_summary)

    maintenance_lock = threading.Lock()
    state = {"next_maintenance": 0.0, "next_reconcile": time.monotonic() + interval}

    def worker_thread(worker_idx):
        worker_id = f"worker-{worker_idx}"
        with Inference(settings) as provider:
            while not stop_event.is_set():
                now = time.monotonic()
                if now >= state["next_maintenance"] or now >= state["next_reconcile"]:
                    if maintenance_lock.acquire(blocking=False):
                        try:
                            now = time.monotonic()
                            if now >= state["next_maintenance"]:
                                store.recover(stale_seconds=60)
                                store.retention()
                                state["next_maintenance"] = now + 300
                            if now >= state["next_reconcile"]:
                                res = store.reconcile_incoming()
                                if res["queued"] or res["updated"] or res["quarantined"]:
                                    logging.info("Reconciled incoming directory: %s", res)
                                state["next_reconcile"] = now + interval
                        finally:
                            maintenance_lock.release()
                job = store.claim(worker_id=worker_id)
                if job:
                    store.process(job, provider, worker_id=worker_id)
                else:
                    stop_event.wait(1.5)

    threads = [
        threading.Thread(target=worker_thread, args=(idx + 1,), daemon=True, name=f"disaster-worker-{idx + 1}")
        for idx in range(concurrency)
    ]
    for thread in threads:
        thread.start()
    try:
        while not stop_event.is_set():
            time.sleep(0.5)
    except KeyboardInterrupt:
        stop_event.set()
    for thread in threads:
        thread.join(timeout=5)


def main():
    load_dotenv(".env.disaster", override=False)
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(prog="python -m disaster_app")
    parser.add_argument(
        "command",
        choices=[
            "start",
            "migrate",
            "worker",
            "serve",
            "ingest",
            "reconcile",
            "watch",
            "status",
            "retry",
            "publish",
            "withdraw",
            "provider-check",
            "audit-corpus",
        ],
    )
    parser.add_argument("--path", type=Path)
    parser.add_argument("--hazard", choices=sorted(ALIASES))
    parser.add_argument("--authority")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--tokenizer")
    parser.add_argument("--version")
    parser.add_argument("--all", action="store_true", help="Apply action to all matching jobs")
    parser.add_argument("--approve-trusted", action="store_true", help="Auto-approve explicitly authorized trusted documents")
    parser.add_argument("--concurrency", type=int)
    parser.add_argument("--interval", type=int)
    args = parser.parse_args()

    if args.command == "audit-corpus":
        from .corpus import inventory

        if not args.path or not args.path.is_dir() or not args.output:
            parser.error("audit-corpus requires an existing --path and a new --output file")
        report = inventory(args.path, args.output, tokenizer_path=args.tokenizer or "")
        print(
            f"Inventoried {len(report['files'])} files; prepared "
            f"{len(report['evaluation_candidates'])} questions for manual review."
        )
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
        with Inference(settings) as provider:
            try:
                models = provider.models()
                model = (settings.ollama_chat_model if settings.chat_backend == "ollama"
                         else (settings.chat_gateway or settings.gateway).chat_model)
                if model not in models:
                    raise GatewayError("Configured chat model was not listed", status=404)
                backend = provider.local if settings.chat_backend == "ollama" else provider.remote_chat
                backend.chat([{"role": "user", "content": "Reply with the word ready."}], max_tokens=16)
                vectors = provider.embed(["synthetic connectivity check"])
                if len(vectors) != 1 or len(vectors[0]) != 1024:
                    raise GatewayError("Unexpected embedding dimensions")
                print(f"{settings.chat_backend}: {model} responded. Embeddings: {len(vectors[0])} dimensions.")
            except GatewayError as error:
                raise SystemExit(f"Provider check failed (HTTP {error.status or 'unavailable'}).") from None
        return

    store = Store(settings)
    try:
        if args.command == "migrate":
            store.migrate()
            print("Database and vector migrations applied.")

        elif args.command == "serve":
            if not settings.development:
                parser.error("Use the production WSGI server when development mode is off")
            create_app(settings, store).run(host="127.0.0.1", port=5050)

        elif args.command in {"ingest", "reconcile"}:
            target_dir = args.path or settings.incoming_path
            if not target_dir.is_dir():
                parser.error(f"{args.command} requires an existing directory (got {target_dir})")
            if args.hazard:
                from .corpus import discover

                issuer = (args.authority or settings.default_authority).strip()
                queued = 0
                for path in discover(target_dir):
                    with path.open("rb") as stream:
                        try:
                            rel_path = path.relative_to(target_dir).as_posix()
                            stat = path.stat()
                            store.upload(
                                path.name,
                                stream.read(settings.max_upload + 1),
                                path.stem.replace("_", " "),
                                args.hazard,
                                issuer,
                                source_path=rel_path,
                                file_size=stat.st_size,
                                source_mtime=int(stat.st_mtime),
                                auto_approve=args.approve_trusted,
                            )
                            queued += 1
                        except ValueError:
                            logging.warning("Skipped invalid file: %s", path.name)
                print(json.dumps({"scanned_hazard": args.hazard, "queued_or_matched": queued}))
            else:
                summary = store.reconcile_incoming(
                    incoming_dir=target_dir,
                    authority=args.authority,
                    auto_approve=True if args.approve_trusted else None,
                )
                print(json.dumps(summary))

        elif args.command == "watch":
            interval = max(2, args.interval or settings.reconcile_interval)
            target_dir = args.path or settings.incoming_path
            logging.info("Watching %s every %ss", target_dir, interval)
            try:
                while True:
                    summary = store.reconcile_incoming(
                        incoming_dir=target_dir,
                        authority=args.authority,
                        auto_approve=True if args.approve_trusted else None,
                    )
                    if summary["queued"] or summary["updated"] or summary["quarantined"]:
                        logging.info("Reconciliation update: %s", summary)
                    time.sleep(interval)
            except KeyboardInterrupt:
                logging.info("Stopped directory watcher.")

        elif args.command == "status":
            print(json.dumps(store.ingestion_status(), default=str, indent=2))

        elif args.command == "retry":
            if not args.all and not args.version:
                parser.error("retry requires --version <uuid> or --all")
            count = store.retry_failed(UUID(args.version) if args.version else None)
            print(json.dumps({"requeued": count}))

        elif args.command == "publish":
            if not args.version:
                parser.error("publish requires --version <uuid>")
            ok = store.transition(UUID(args.version), "approve")
            if not ok:
                raise SystemExit("Document version could not be published (check that it is pending_review and effective).")
            print(json.dumps({"published": args.version}))

        elif args.command == "withdraw":
            if not args.version:
                parser.error("withdraw requires --version <uuid>")
            ok = store.transition(UUID(args.version), "withdraw")
            if not ok:
                raise SystemExit("Document version could not be withdrawn.")
            print(json.dumps({"withdrawn": args.version}))

        elif args.command == "worker":
            concurrency = max(1, min(8, args.concurrency or settings.worker_concurrency))
            interval = max(5, args.interval or settings.reconcile_interval)
            stop_event = threading.Event()
            _run_worker_loop(store, settings, concurrency, interval, stop_event)
    finally:
        store.pool.close()


if __name__ == "__main__":
    main()

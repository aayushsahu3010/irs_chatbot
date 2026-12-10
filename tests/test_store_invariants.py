"""Guards for the vector-store invariants — the rules that keep the lock bug fixed.

Run:  uv run python tests/test_store_invariants.py

The "Storage folder ... is already accessed by another instance" failures were not a
tuning problem, they were an architecture problem: several modules each opened the
single-writer embedded store, from several processes, with nothing enforcing an owner.
Each test below pins one rule that, together, make that class of failure impossible:

  1. exactly one place in the codebase may construct a QdrantClient;
  2. importing a module must never open the store (module-level opens seized the store
     merely because something imported the file);
  3. many threads in one process share ONE client;
  4. a second process is refused promptly, and told who holds the store;
  5. closing hands ownership back, so tools and the backend can take turns;
  6. a failed open leaves no lock behind.

No project data is touched: everything runs against a throwaway store.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CORE = REPO / "core"

TMP = tempfile.mkdtemp(prefix="storeinv_")
os.environ["CHIPPY_QDRANT_LOCAL_PATH"] = TMP
os.environ["CHIPPY_QDRANT_COLLECTION"] = "testcol"
os.environ.setdefault("PIPELINE", "chips")
# Keep the contention test quick; production defaults to 10s to ride out a restart.
os.environ["QDRANT_LOCK_WAIT"] = "2"

sys.path.insert(0, str(CORE))
import qdrant_store as qs                                    # noqa: E402

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"PASS: {label}")


# ── 1. one construction site ───────────────────────────────────────────────────

def test_single_construction_site():
    """Only qdrant_store may build a client. This is the whole invariant in one grep.

    If this fails, someone added a second opener — the exact shape of the original
    bug — and the fix is to route it through qdrant_store.get_client()/session().
    """
    pattern = re.compile(r"QdrantClient\s*\(")
    # The standalone chunking CLI (core/03_chunking/run_pipeline.py) may connect to the
    # Qdrant SERVER (host/port) for its status report and field indexes: a server takes
    # any number of clients. It must never open the embedded store by path — that is
    # the two-openers bug this test exists for — so a path= / location= there fails.
    server_only = {CORE / "03_chunking" / "run_pipeline.py"}
    offenders = []
    for path in list(CORE.rglob("*.py")) + list((REPO / "scripts").rglob("*.py")) + \
            list((REPO / "tests").rglob("*.py")):
        if path.name == "qdrant_store.py" or "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for i, line in enumerate(text.splitlines(), 1):
            if pattern.search(line) and not line.lstrip().startswith("#"):
                if path in server_only and "host=" in line and "path=" not in line and "location=" not in line:
                    continue
                offenders.append(f"{path.relative_to(REPO)}:{i}")
    check(not offenders, f"QdrantClient is constructed in exactly one module (found: {offenders})")


# ── 2. importing must not open ─────────────────────────────────────────────────

def test_import_does_not_open_store():
    """Importing the RAG modules must leave the store free.

    embeddings.py and index_new_chunks.py used to connect at import time, so merely
    importing them took the single-writer lock for the life of the process.
    """
    probe = (
        "import os, sys\n"
        f"sys.path.insert(0, r'{CORE}')\n"
        f"sys.path.insert(0, r'{CORE / '04_embeddings_and_kg' / 'scripts'}')\n"
        f"os.environ['CHIPPY_QDRANT_LOCAL_PATH'] = r'{TMP}'\n"
        "import qdrant_store, rag_pipeline, doc_pipeline\n"
        f"print('HOLDER', qdrant_store.holder_of(r'{TMP}'))\n"
    )
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                         timeout=600, cwd=str(REPO))
    check("HOLDER None" in out.stdout,
          f"importing rag_pipeline/doc_pipeline does not open the store "
          f"({(out.stdout or out.stderr).strip()[-200:]})")


# ── 3-6. runtime ownership ─────────────────────────────────────────────────────

def test_threads_share_one_client():
    seen, errs = [], []

    def grab():
        try:
            seen.append(id(qs.get_client()))
        except Exception as e:               # pragma: no cover - failure detail
            errs.append(repr(e))

    threads = [threading.Thread(target=grab) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check(not errs, f"8 concurrent opens raise nothing ({errs[:1]})")
    check(len(set(seen)) == 1, f"8 concurrent opens share ONE client ({len(set(seen))} distinct)")


def test_second_process_is_refused_with_a_named_holder():
    """The failure mode that mattered: a CLI started while the backend is running.

    It must fail fast and name the holder — not hang, and not fall through to an
    empty retrieval that the answer path would paper over.
    """
    probe = (
        "import os, sys, time\n"
        f"sys.path.insert(0, r'{CORE}')\n"
        f"os.environ['CHIPPY_QDRANT_LOCAL_PATH'] = r'{TMP}'\n"
        "os.environ['QDRANT_LOCK_WAIT'] = '2'\n"
        "import qdrant_store as qs\n"
        "try:\n"
        "    qs.get_client(); print('OPENED')\n"
        "except qs.StoreUnavailable as e:\n"
        "    print('REFUSED', (e.holder or {}).get('pid'))\n"
    )
    t0 = time.time()
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                         timeout=600, cwd=str(REPO))
    elapsed = time.time() - t0
    check(f"REFUSED {os.getpid()}" in out.stdout,
          f"a second process is refused and names the holder "
          f"({(out.stdout or out.stderr).strip()[-200:]})")
    # Generous bound: this asserts "bounded and prompt", not a benchmark. The old path
    # re-loaded the whole collection once per retry before failing.
    check(elapsed < 120, f"refusal is prompt, not a hang ({elapsed:.1f}s)")


def test_close_hands_ownership_back():
    qs.close_client()
    check(qs.holder_of(TMP) is None, "close_client() releases ownership")
    probe = (
        "import os, sys\n"
        f"sys.path.insert(0, r'{CORE}')\n"
        f"os.environ['CHIPPY_QDRANT_LOCAL_PATH'] = r'{TMP}'\n"
        "import qdrant_store as qs\n"
        "qs.get_client(); print('OPENED')\n"
    )
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                         timeout=600, cwd=str(REPO))
    check("OPENED" in out.stdout,
          f"another process can take the store once released "
          f"({(out.stdout or out.stderr).strip()[-200:]})")


def test_session_scopes_ownership():
    with qs.session(role="writer") as outer:
        with qs.session(role="reader") as inner:
            check(outer is inner, "nested session reuses the open client")
        check(qs.describe()["open_in_this_process"], "inner session exit keeps the store open")
    check(qs.holder_of(TMP) is None, "outer session exit releases the store")


def test_killed_owner_does_not_wedge_the_store():
    """A hard-killed owner must leave the store usable — no manual lock cleanup.

    This is the crash path: atexit never runs, so `.owner.json` is left behind. The
    OS drops both flocks when the process dies, and holder_of() reads the sidecar
    only when the lock is genuinely held, so the orphan is inert. Getting this wrong
    is what "clear the stale .lock by hand" workarounds exist to paper over.
    """
    holder_src = (
        "import os, sys, time\n"
        f"sys.path.insert(0, r'{CORE}')\n"
        f"os.environ['CHIPPY_QDRANT_LOCAL_PATH'] = r'{TMP}'\n"
        "import qdrant_store as qs\n"
        "qs.get_client(); print('HOLDING', flush=True)\n"
        "time.sleep(120)\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", holder_src], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, cwd=str(REPO))
    try:
        while (proc.stdout.readline() or "").strip() != "HOLDING":
            if proc.poll() is not None:
                raise AssertionError("holder process exited before taking the store")
        check(qs.holder_of(TMP) is not None, "a live owner is reported as holding the store")
        proc.kill()
        proc.wait(timeout=60)
    finally:
        if proc.poll() is None:            # pragma: no cover - cleanup safety
            proc.kill()

    check((Path(TMP) / ".owner.json").exists(),
          "a killed owner leaves its sidecar behind (atexit never ran)")

    # Windows releases the dead process's file handles asynchronously — measured at
    # ~0.27s after wait() returns. Production never notices, because acquiring
    # ownership BLOCKS for lock_wait (10s by default) and simply waits the window
    # out; only an instantaneous probe like this one can race it.
    deadline = time.time() + 30
    while qs.holder_of(TMP) is not None and time.time() < deadline:
        time.sleep(0.25)
    check(qs.holder_of(TMP) is None,
          "the orphaned sidecar is NOT reported as a live owner once the OS frees the lock")

    client = qs.get_client()               # must not need any manual lock cleanup
    check(client is not None, "the store reopens after its owner was killed")
    qs.close_client()


def test_describe_is_non_invasive():
    info = qs.describe()
    check(info["open_in_this_process"] is False and qs.holder_of(TMP) is None,
          "describe() reports state without opening the store")
    check(info["mode"] == "local" and info["collection"] == "testcol",
          "describe() reports the resolved mode and collection")


def test_server_collections_are_per_bot():
    """On one Qdrant server the bots must not share a collection: they all default to
    "db3" (pipelines.json), which was safe only with a directory per bot."""
    local = qs.config(mode="local").collection
    remote = qs.config(mode="remote").collection
    check(remote == f"{qs.pc.PIPELINE}__{local}" and qs.config(mode="remote", collection=remote).collection == remote
          and qs.config(mode="remote", collection="eval_x").collection == f"{qs.pc.PIPELINE}__eval_x",
          f"server mode names the collection per bot ({remote}); local mode keeps {local}")


def main():
    test_server_collections_are_per_bot()
    test_single_construction_site()
    test_import_does_not_open_store()
    test_threads_share_one_client()
    test_second_process_is_refused_with_a_named_holder()
    test_close_hands_ownership_back()
    test_session_scopes_ownership()
    test_killed_owner_does_not_wedge_the_store()
    test_describe_is_non_invasive()
    print(f"\nALL {len(PASSED)} STORE INVARIANT TESTS PASSED")


if __name__ == "__main__":
    try:
        main()
    finally:
        qs.close_all()
        shutil.rmtree(TMP, ignore_errors=True)

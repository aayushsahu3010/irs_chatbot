import hmac
import time
import logging
import unicodedata
from datetime import timedelta
from datetime import date
from pathlib import Path
from uuid import UUID, uuid4
from zipfile import BadZipFile

from flask import Flask, abort, g, jsonify, render_template, request, send_file, session
from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout
from werkzeug.exceptions import HTTPException

from rackroom_integration.rackroom import GatewayError, RackRoom

from .answers import answer
from .config import Settings
from .language import ALIASES, LANGUAGES
from .storage import Store
from .vector_store import VectorStoreError


def create_app(settings=None, store=None, provider=None):
    settings = settings or Settings.from_env()
    store = store or Store(settings)
    provider = provider or RackRoom(settings.gateway)
    app = Flask(__name__)
    app.config.update(
        MAX_CONTENT_LENGTH=settings.max_upload + 65536,
        SECRET_KEY=hmac.digest(settings.admin_token.encode(), b"disaster-browser-session", "sha256"),
        SESSION_COOKIE_NAME="disaster_session", SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=not getattr(settings, "development", False),
        PERMANENT_SESSION_LIFETIME=timedelta(days=getattr(settings, "conversation_days", 7)),
    )
    logger = logging.getLogger(__name__)

    def owner():
        if "owner" not in session:
            session["owner"] = str(uuid4())
            session.permanent = True
        return UUID(session["owner"])

    def admin():
        supplied = request.headers.get("Authorization", "").encode()
        expected = ("Bearer " + settings.admin_token).encode()
        return hmac.compare_digest(supplied, expected)

    @app.before_request
    def authorize_admin():
        g.request_id = uuid4().hex
        g.started = time.monotonic()
        if request.path.startswith("/api/admin/") and not admin():
            abort(401)
        uses_session = request.path.startswith("/api/conversations") or request.path == "/api/chat"
        if uses_session and request.method in {"POST", "DELETE"} and (
            request.headers.get("Sec-Fetch-Site") == "cross-site"
            or request.path.startswith("/api/conversations")
            and request.headers.get("X-Disaster-Request") != "1"
        ):
            abort(403)

    @app.after_request
    def headers(response):
        response.headers["X-Request-ID"] = g.request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        response.headers["Cache-Control"] = "no-store"
        logger.info("request_id=%s method=%s endpoint=%s status=%s latency_ms=%d",
                    g.request_id, request.method, request.endpoint, response.status_code,
                    (time.monotonic() - g.started) * 1000)
        return response

    @app.errorhandler(GatewayError)
    @app.errorhandler(DatabaseError)
    @app.errorhandler(PoolTimeout)
    @app.errorhandler(VectorStoreError)
    def unavailable(_error):
        return {"status": "service_unavailable", "error": "A required service is unavailable. Try again later."}, 503

    @app.errorhandler(ValueError)
    @app.errorhandler(BadZipFile)
    def invalid(_error):
        return {"error": "Invalid input or unsupported document."}, 400

    @app.errorhandler(HTTPException)
    def http_error(error):
        if request.path.startswith("/api/"):
            return {"error": error.name}, error.code
        return error

    @app.get("/")
    def index():
        return render_template("index.html", hazards=ALIASES)

    @app.get("/admin")
    def dashboard():
        return render_template("admin.html", hazards=ALIASES)

    @app.get("/health/live")
    def live():
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready():
        with store.pool.connection() as conn:
            migration = conn.execute(
                "SELECT 1 FROM disaster_schema_migrations WHERE version='003_vector_generations'"
            ).fetchone()
            if not migration:
                return {"status": "migration_required"}, 503
        vectors = getattr(store, "vectors", None)
        if vectors and not vectors.check():
            return {"status": "vector_collection_required"}, 503
        return {"status": "ok"}

    @app.get("/api/documents")
    def documents():
        return jsonify(store.catalog())

    @app.get("/api/admin/documents")
    def admin_documents():
        return jsonify(store.catalog(admin=True))

    @app.post("/api/admin/documents")
    def upload():
        file = request.files.get("file")
        authority = request.form.get("authority", "").strip()
        hazard = request.form.get("hazard")
        if not file or not authority or len(authority) > 200 or hazard not in ALIASES:
            abort(400)
        filename = unicodedata.normalize("NFC", (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1])
        if not 1 <= len(filename) <= 240 or any(unicodedata.category(char).startswith("C") for char in filename):
            abort(400)
        title = request.form.get("title", "").strip() or Path(filename).stem
        if not title or len(title) > 250:
            abort(400)
        ids = request.form.get("document_id")
        version = store.upload(
            filename, file.read(settings.max_upload + 1), title, hazard, authority,
            UUID(ids) if ids else None,
            date.fromisoformat(request.form["published_on"]) if request.form.get("published_on") else None,
            date.fromisoformat(request.form["effective_on"]) if request.form.get("effective_on") else None,
        )
        return {"version_id": str(version)}, 202

    @app.post("/api/admin/documents/<uuid:version>/<action>")
    def transition(version, action):
        if not store.transition(version, action):
            return {"error": "The document version cannot take that action."}, 409
        return {"status": "ok"}

    @app.patch("/api/admin/documents/<uuid:version>")
    def edit_metadata(version):
        body = request.get_json()
        if not isinstance(body, dict):
            abort(400)
        title, hazard, authority, notes = (body.get(key, "") for key in ("title", "hazard", "authority", "notes"))
        if (not all(isinstance(item, str) for item in (title, hazard, authority, notes))
                or not 1 <= len(title.strip()) <= 250 or hazard not in ALIASES
                or not 1 <= len(authority.strip()) <= 200 or len(notes) > 1000):
            abort(400)
        if not store.edit_metadata(version, title.strip(), hazard, authority.strip(), notes.strip()):
            return {"error": "Metadata can be edited before publication."}, 409
        return {"status": "ok"}

    @app.get("/api/admin/documents/<uuid:version>/review")
    def review(version):
        return jsonify(store.review(version))

    @app.get("/api/admin/analytics")
    def analytics():
        with store.pool.connection() as conn:
            metrics = conn.execute(
                """SELECT language,status,count(*) AS queries,round(avg(latency_ms)) AS mean_ms,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_ms
                   FROM query_metrics GROUP BY language,status"""
            ).fetchall()
            ratings = conn.execute("SELECT rating,count(*) AS count FROM feedback GROUP BY rating").fetchall()
            daily = conn.execute("""SELECT created_at::date AS day,hazard,count(*) AS queries
                                    FROM query_metrics WHERE created_at>=now()-interval '30 days'
                                    GROUP BY day,hazard ORDER BY day""").fetchall()
            jobs = conn.execute("SELECT state,count(*) AS count FROM ingestion_jobs GROUP BY state").fetchall()
            kb = conn.execute("SELECT state,count(*) AS count FROM document_versions GROUP BY state").fetchall()
        return jsonify({"query_metrics": metrics, "daily": daily, "jobs": jobs, "knowledge_base": kb, "feedback": ratings})

    @app.get("/api/admin/provider")
    def check_provider():
        return {"models": provider.models()}

    @app.get("/sources/<uuid:version>")
    def source(version):
        row = store.source(version, admin=admin())
        if not row:
            abort(404)
        path = settings.storage / str(version)
        if not path.is_file():
            abort(404)
        pdf = Path(row["filename"]).suffix.lower() == ".pdf"
        return send_file(path, download_name=row["filename"], as_attachment=not pdf,
                         mimetype="application/pdf" if pdf else "application/octet-stream")

    @app.get("/api/conversations")
    def conversations():
        return jsonify(store.conversations(owner()))

    @app.post("/api/conversations")
    def new_conversation():
        return {"id": str(store.new_conversation(owner()))}, 201

    @app.get("/api/conversations/<uuid:identifier>")
    def history(identifier):
        rows = store.history(owner(), identifier)
        if rows is None:
            abort(404)
        for row in rows:
            if any(not store.source(UUID(source["version_id"])) for source in row["response"]["sources"]):
                row["response"] = {"status": "source_unavailable", "answer": "An original source is no longer available.",
                                   "language": row["response"]["language"], "sources": []}
        return jsonify(rows)

    @app.delete("/api/conversations/<uuid:identifier>")
    def delete_conversation(identifier):
        if not store.delete_conversation(owner(), identifier):
            abort(404)
        return "", 204

    @app.post("/api/chat")
    def chat():
        if request.content_length and request.content_length > 16384:
            abort(413)
        body = request.get_json()
        if not isinstance(body, dict):
            abort(400)
        question, previous = body.get("question"), body.get("previous_question", "")
        mode, hazard = body.get("language", "auto"), body.get("hazard")
        ids = body.get("document_ids", [])
        if (not isinstance(question, str) or not 1 <= len(question.strip()) <= 1500
                or not isinstance(previous, str) or len(previous) > 1500
                or not isinstance(mode, str) or mode not in LANGUAGES
                or hazard is not None and (not isinstance(hazard, str) or hazard not in ALIASES)
                or not isinstance(ids, list) or len(ids) > 3 or any(not isinstance(i, str) for i in ids)):
            abort(400)
        started = time.monotonic()
        identifier = body.get("conversation_id")
        if identifier is not None:
            if not isinstance(identifier, str) or request.headers.get("X-Disaster-Request") != "1":
                abort(400)
            identifier = UUID(identifier)
            saved = store.history(owner(), identifier)
            if saved is None:
                abort(404)
            # User turns are context, never evidence. Keep an earlier topic for a short follow-up.
            turns = [row["question"] for row in saved[-3:]]
            if turns and turns[-1] == question.strip():
                turns.pop()
            previous = "\n".join(turns)[-1500:]
        out = answer(store, provider, question.strip(), mode, hazard, list(dict.fromkeys(map(UUID, ids))), previous)
        if any(not store.source(UUID(source["version_id"])) for source in out["sources"]):
            return {"status": "source_unavailable", "error": "A source changed. Please try again."}, 409
        if identifier is not None and not store.save_message(owner(), identifier, question.strip(), out):
            abort(404)
        with store.pool.connection() as conn:
            conn.execute("INSERT INTO query_metrics(language,status,latency_ms,hazard) VALUES (%s,%s,%s,%s)",
                         (out["language"], out["status"], int((time.monotonic() - started) * 1000), hazard))
        return jsonify(out)

    @app.post("/api/feedback")
    def feedback():
        body = request.get_json()
        if not isinstance(body, dict) or type(body.get("rating")) is not int or body["rating"] not in {-1, 1}:
            abort(400)
        with store.pool.connection() as conn:
            conn.execute("INSERT INTO feedback(rating) VALUES (%s)", (body["rating"],))
        return {"status": "ok"}

    return app

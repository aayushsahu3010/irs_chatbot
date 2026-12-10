import hmac
import time
from datetime import date
from pathlib import Path
from uuid import UUID
from zipfile import BadZipFile

from flask import Flask, abort, jsonify, render_template, request, send_file
from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout
from werkzeug.utils import secure_filename
from werkzeug.exceptions import HTTPException

from rackroom_integration.rackroom import GatewayError, RackRoom

from .answers import answer
from .config import Settings
from .language import ALIASES, LANGUAGES
from .storage import Store


def create_app(settings=None, store=None, provider=None):
    settings = settings or Settings.from_env()
    store = store or Store(settings)
    provider = provider or RackRoom(settings.gateway)
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = settings.max_upload + 65536

    def admin():
        supplied = request.headers.get("Authorization", "").encode()
        expected = ("Bearer " + settings.admin_token).encode()
        return hmac.compare_digest(supplied, expected)

    @app.before_request
    def authorize_admin():
        if request.path.startswith("/api/admin/") and not admin():
            abort(401)

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(GatewayError)
    @app.errorhandler(DatabaseError)
    @app.errorhandler(PoolTimeout)
    def unavailable(_error):
        return {"error": "A required service is unavailable. Try again later."}, 503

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
        return render_template("index.html")

    @app.get("/admin")
    def dashboard():
        return render_template("admin.html")

    @app.get("/health/live")
    def live():
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready():
        with store.pool.connection() as conn:
            conn.execute("SELECT id FROM documents LIMIT 1")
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
        filename = secure_filename(file.filename or "")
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
        return jsonify({"query_metrics": metrics, "feedback": ratings})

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
        out = answer(store, provider, question.strip(), mode, hazard, list(dict.fromkeys(map(UUID, ids))), previous)
        with store.pool.connection() as conn:
            conn.execute("INSERT INTO query_metrics(language,status,latency_ms) VALUES (%s,%s,%s)",
                         (out["language"], out["status"], int((time.monotonic() - started) * 1000)))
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

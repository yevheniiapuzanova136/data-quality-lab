"""FastAPI application: local HTTP interface of Data Quality Lab."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.formparsers import MultiPartParser

from . import config
from .engine import analyse
from .ingest import RawUpload, UploadError, safe_file_name
from .reporting import findings_csv, scan_report_pdf
from .rules import rule_catalogue
from .storage import EventRepository, ScanRepository
from .stream import PayloadError, validate_events
import json

STATIC_DIR = Path(__file__).resolve().parent / "static"

# Keep uploaded files in memory: the spool threshold is raised above the per-file limit,
# so Starlette does not write upload content to a temporary file on disk.
MultiPartParser.spool_max_size = config.MAX_FILE_BYTES + 64 * 1024


def create_app(db_path: Path | str | None = None) -> FastAPI:
    app = FastAPI(
        title="Data Quality Lab",
        version="1.2.0",
        description="Local web application for data quality assessment and anomaly detection. "
        "CSV exports are checked with POST /api/scans; individual web analytics events can be sent "
        "as JSON to POST /api/events.",
        # The default /docs page loads Swagger UI from a CDN, which the Content-Security-Policy
        # below blocks. A locally bundled copy is served instead (see app/static/swagger).
        docs_url=None,
        redoc_url=None,
    )
    repo = ScanRepository(db_path or config.DEFAULT_DB_PATH)
    app.state.repo = repo
    events_repo = EventRepository(db_path or config.DEFAULT_DB_PATH)
    app.state.events_repo = events_repo
    if config.EVENT_ALLOWED_ORIGINS:
        # Lets other websites (named in DQL_EVENT_ORIGINS) send events from the browser.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(config.EVENT_ALLOWED_ORIGINS),
            allow_methods=["POST"],
            allow_headers=["Content-Type"],
        )
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; frame-ancestors 'none'"
        )
        return response

    @app.exception_handler(UploadError)
    async def upload_error_handler(_request: Request, exc: UploadError):
        return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/demo", include_in_schema=False)
    def demo() -> FileResponse:
        return FileResponse(STATIC_DIR / "demo.html")

    @app.get("/docs", include_in_schema=False)
    def api_docs() -> FileResponse:
        return FileResponse(STATIC_DIR / "swagger" / "index.html")

    @app.get("/api/health", tags=["service"])
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/api/rules", tags=["service"])
    def rules() -> dict:
        return {
            "rules": rule_catalogue(),
            "limits": {
                "max_files": config.MAX_FILES_PER_SCAN,
                "max_file_bytes": config.MAX_FILE_BYTES,
                "max_scan_bytes": config.MAX_SCAN_BYTES,
                "max_rows": config.MAX_DATA_ROWS,
                "max_columns": config.MAX_COLUMNS,
            },
        }

    @app.post("/api/scans", status_code=201, tags=["CSV scans"])
    async def create_scan(
        files: Annotated[list[UploadFile], File(description="Up to five UTF-8 CSV files")],
    ) -> dict:
        if len(files) > config.MAX_FILES_PER_SCAN:
            raise UploadError(f"A scan accepts at most {config.MAX_FILES_PER_SCAN} files.", 400)
        uploads, total = [], 0
        for upload in files:
            # Read one byte more than allowed so that oversized files are rejected early.
            content = await upload.read(config.MAX_FILE_BYTES + 1)
            name = safe_file_name(upload.filename)
            if len(content) > config.MAX_FILE_BYTES:
                raise UploadError(f"{name}: file exceeds the 6 MiB limit.", 413)
            total += len(content)
            if total > config.MAX_SCAN_BYTES:
                raise UploadError("The selected files exceed the 20 MiB limit per scan.", 413)
            uploads.append(RawUpload(name, content))
        result = analyse(uploads)
        scan_id = repo.save(result)
        return repo.get_scan(scan_id)

    @app.post(
        "/api/events",
        tags=["events (JSON)"],
        summary="Receive web analytics events as JSON",
        responses={
            200: {"description": "Validation result of every event and of the request as a whole"},
            400: {"description": "Body is not valid JSON, or is not an event object or a non-empty array"},
            413: {"description": "More than 500 events or a body larger than 1 MiB"},
        },
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {
                        "schema": {
                            "oneOf": [
                                {"$ref": "#/components/schemas/AnalyticsEvent"},
                                {"type": "array", "items": {"$ref": "#/components/schemas/AnalyticsEvent"},
                                 "minItems": 1, "maxItems": config.MAX_EVENTS_PER_REQUEST},
                            ]
                        },
                        "examples": {
                            "one_event": {
                                "summary": "One valid purchase event",
                                "value": {"event_id": "EVT-1001", "event_type": "purchase", "user_id": "U-501",
                                          "timestamp": "2026-11-26T10:15:00Z", "object_id": "OBJ-004", "value": 49.9},
                            },
                            "batch": {
                                "summary": "A batch with an invalid event",
                                "value": [
                                    {"event_id": "EVT-1002", "event_type": "page_view", "user_id": "U-502",
                                     "timestamp": "2026-11-26T10:16:00Z"},
                                    {"event_id": "EVT-1003", "event_type": "purchase", "user_id": "",
                                     "timestamp": "2026-09-31T10:00:00Z", "value": "24,50"},
                                ],
                            },
                        },
                    }
                },
            }
        },
    )
    async def receive_events(request: Request) -> dict:
        """Validate events sent directly by a website or another application.

        Accepts one event object or an array of up to 500 events. Every event is checked with
        the rules of the events dataset (required fields, types, ISO 8601 timestamp, numeric
        value, identifiers with spaces, duplicates within the request and with earlier events,
        unexpected fields, timestamps in the future) and its value is compared with earlier
        accepted values by the outlier detector. Accepted events are stored; rejected events
        are stored with their findings but are not used as history. The CSV upload is not affected.
        """
        body = await request.body()
        if len(body) > config.MAX_EVENT_BODY_BYTES:
            raise UploadError("The request body exceeds the 1 MiB limit.", 413)
        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise UploadError(f"The request body is not valid JSON: {exc}.", 400) from exc
        try:
            items = payload if isinstance(payload, list) else [payload]
            ids = [str(e.get("event_id")).strip() for e in items if isinstance(e, dict) and isinstance(e.get("event_id"), str)]
            batch = validate_events(payload, events_repo.known_ids(ids), events_repo.history_values())
        except PayloadError as exc:
            raise UploadError(str(exc), exc.status_code) from exc
        request_no = events_repo.save_batch(batch)
        return {"request": request_no, **batch.as_dict()}

    @app.get("/api/events", tags=["events (JSON)"], summary="Summary and recent results of received events")
    def events_summary(limit: int = Query(config.EVENT_RECENT_LIMIT, ge=1, le=500)) -> dict:
        return events_repo.summary(limit)

    @app.delete("/api/events", tags=["events (JSON)"], summary="Delete the history of received events")
    def clear_events() -> dict:
        return {"deleted": events_repo.clear()}

    @app.get("/api/scans", tags=["CSV scans"])
    def list_scans(limit: int = Query(config.HISTORY_LIMIT, ge=1, le=100)) -> dict:
        return {"scans": repo.list_scans(limit)}

    def _scan_or_404(scan_id: int) -> dict:
        scan = repo.get_scan(scan_id)
        if scan is None:
            raise HTTPException(status_code=404, detail="Scan not found.")
        return scan

    @app.get("/api/scans/{scan_id}", tags=["CSV scans"])
    def get_scan(scan_id: int) -> dict:
        return _scan_or_404(scan_id)

    @app.get("/api/scans/{scan_id}/findings", tags=["CSV scans"])
    def get_findings(
        scan_id: int,
        severity: str | None = Query(None, pattern="^(critical|warning|anomaly)$"),
        rule: str | None = Query(None, max_length=40),
        dataset: str | None = Query(None, pattern="^(events|postbacks|mapping|generic)$"),
        q: str | None = Query(None, max_length=100),
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=500),
    ) -> dict:
        _scan_or_404(scan_id)
        total, items = repo.findings(scan_id, severity, rule, dataset, q, offset, limit)
        return {"total": total, "offset": offset, "limit": limit, "items": items}

    @app.get("/api/scans/{scan_id}/findings.csv", tags=["CSV scans"])
    def export_csv(scan_id: int) -> Response:
        _scan_or_404(scan_id)
        _total, items = repo.findings(scan_id, limit=None)
        return Response(
            findings_csv(items),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="scan-{scan_id}-findings.csv"'},
        )

    @app.get("/api/scans/{scan_id}/report.pdf", tags=["CSV scans"])
    def export_pdf(scan_id: int) -> Response:
        scan = _scan_or_404(scan_id)
        _total, items = repo.findings(scan_id, limit=None)
        return Response(
            scan_report_pdf(scan, items),
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="scan-{scan_id}-report.pdf"'},
        )

    def openapi_with_event_schema():
        if app.openapi_schema:
            return app.openapi_schema
        from fastapi.openapi.utils import get_openapi
        schema = get_openapi(title=app.title, version=app.version, description=app.description, routes=app.routes)
        schema.setdefault("components", {}).setdefault("schemas", {})["AnalyticsEvent"] = {
            "type": "object",
            "description": "One web analytics event. Fields outside the schema are reported as warnings.",
            "required": list(config.EVENTS.required),
            "properties": {
                "event_id": {"type": "string", "description": "Unique identifier of the event"},
                "event_type": {"type": "string", "description": "For example page_view, sign_up, purchase"},
                "user_id": {"type": "string"},
                "timestamp": {"type": "string", "format": "date-time", "description": "ISO 8601; UTC if no offset"},
                "object_id": {"type": "string", "description": "Optional internal object identifier"},
                "value": {"type": "number", "description": "Optional monetary value"},
            },
        }
        app.openapi_schema = schema
        return schema

    app.openapi = openapi_with_event_schema
    return app


app = create_app()

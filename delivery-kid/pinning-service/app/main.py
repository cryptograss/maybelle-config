"""FastAPI application for delivery-kid pinning service."""

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from .config import get_settings
from .routes import health, albums, drafts, content, enrich, torrent, staging, peaks, repackage, upload, download, plays, ticket_stubs
from .routes.content import log_pre_handler_failure

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Lifespan context manager for startup/shutdown tasks.

    On startup:
    - Ensure the staging directories exist
    - Mark finalizes cut off by the last shutdown as failed

    The BitTorrent seeder is not started here: it runs in its own container
    (app/seeder_main.py), so the web service never loads libtorrent.

    Nothing here deletes drafts. Orphaned and stalled ones are reported by the
    nightly storage audit (maybelle/scripts/audit-storage.py) for a person to
    decide on; the automatic cleanup this used to promise was removed (#84).
    """
    settings = get_settings()
    staging_dir = Path(settings.staging_dir)

    # Ensure staging directory exists
    staging_dir.mkdir(parents=True, exist_ok=True)
    (staging_dir / "drafts").mkdir(exist_ok=True)

    # Finalizes in flight when the last process ended can't resume: say so on
    # their drafts rather than leave them "finalizing" for ever.
    stranded = content.fail_stranded_finalizes(staging_dir)
    if stranded:
        logger.warning("Marked %d stranded finalize(s) failed: %s", len(stranded), ", ".join(stranded))

    logger.info("Delivery Kid pinning service started")
    yield

    logger.info("Delivery Kid pinning service stopped")


app = FastAPI(
    title="Delivery Kid Pinning Service",
    description="IPFS pinning and album upload service for CryptoGrass",
    version="1.0.0",
    lifespan=lifespan
)

# Configure CORS
settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_origin_regex=settings.cors_origin_regex,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS", "DELETE"],
    allow_headers=["*"],
    expose_headers=["*"]
)

# Persist pre-handler upload failures into draft.upload_log.
#
# Body-parse errors, request-too-large, and any HTTPException raised before
# the /draft-content POST handler runs are otherwise invisible: the handler
# never gets the chance to call its own fail() helper. This middleware
# observes the response status, and when an /init-created draft exists it
# leaves an entry on the draft's upload_log so the ReleaseDraft page can
# show what blew up. Dedup against the handler's own fail() is handled by
# log_pre_handler_failure itself.
@app.middleware("http")
async def log_draft_request_failures(request: Request, call_next):
    response = await call_next(request)
    if (
        request.url.path == "/draft-content"
        and request.method == "POST"
        and response.status_code >= 400
    ):
        draft_id = request.headers.get("x-draft-id") or request.headers.get("X-Draft-Id")
        if draft_id:
            try:
                log_pre_handler_failure(
                    draft_id,
                    response.status_code,
                    dict(request.headers),
                    get_settings(),
                )
            except Exception:
                logger.exception(
                    "[middleware] Failed to log pre-handler upload failure"
                )
    return response


# Include routers
app.include_router(health.router)
app.include_router(albums.router)
app.include_router(drafts.router)
app.include_router(content.router)
app.include_router(upload.router)
app.include_router(enrich.router)
app.include_router(torrent.router)
app.include_router(staging.router)
app.include_router(peaks.router)
app.include_router(repackage.router)
app.include_router(download.router)
app.include_router(plays.router)
app.include_router(ticket_stubs.router)


@app.get("/")
async def root():
    """Root endpoint."""
    return {"service": "delivery-kid-pinning", "status": "running"}

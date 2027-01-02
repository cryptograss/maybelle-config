"""A video Release's picture and sound, or its sound alone, as one file each.
See services/download.py."""

from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from ..services import download

router = APIRouter(prefix="/download", tags=["download"])


@router.get("/{cid}/{kind}")
async def get_download(cid: str, kind: str, name: Optional[str] = None):
    """
    /download/<cid>/video or /download/<cid>/audio. ?name= is the file's
    name without its extension (the wiki passes the Release's title);
    without it, the title the release was made with, or the CID.
    """
    if kind not in download.KINDS:
        raise HTTPException(404, "Ask for video or audio")
    try:
        plan, title = await download.prepare(cid, kind)
    except ValueError:
        raise HTTPException(400, "Not a CID")
    except download.NotLocal:
        raise HTTPException(404, "Not held on this node")
    except download.NotAVideo:
        raise HTTPException(404, "Not a video release")
    filename = download.filename(name or title, cid, kind, plan.extension)
    return StreamingResponse(
        download.stream(cid, plan),
        media_type=plan.media_type,
        headers={
            "Content-Disposition": download.content_disposition(filename),
            # A CID's content never changes.
            "Cache-Control": "public, max-age=31536000, immutable",
            "Access-Control-Allow-Origin": "*",
        },
    )

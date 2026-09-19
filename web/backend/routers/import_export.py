"""M5 Import / Export router."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import Response

from .. import auth, database
from ..deps import DB_PATH
from ..schemas import ImportResult

router = APIRouter(prefix="/api", tags=["import-export"])


@router.get("/export")
def export_endpoint(
    format: str = Query("json", pattern="^(json|csv|pocket|html|markdown|karakeep|netscape)$"),
    user: dict = Depends(auth.get_current_user),
):
    from .. import importer
    fmt = "karakeep" if format == "karakeep" else format
    if format in ("html", "netscape"):
        fmt = "netscape"
    rows = database.list_bookmarks(DB_PATH, limit=10000)
    content, media_type, filename = importer.export(rows, fmt)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/import", response_model=ImportResult)
async def import_endpoint(
    format: str = Query("json", pattern="^(json|csv|pocket|html|markdown|karakeep|netscape)$"),
    file: UploadFile = File(...),
    user: dict = Depends(auth.get_current_user),
) -> ImportResult:
    from .. import importer
    raw = await file.read()
    fmt = "karakeep" if format == "karakeep" else ("netscape" if format == "html" else format)
    items = importer.import_(raw, fmt)
    created = 0
    failed = 0
    errors: list[str] = []
    for it in items:
        try:
            bid = database.create_bookmark(DB_PATH,
                url=it.get("url"), title=it.get("title"),
                description=it.get("description"),
                image_url=it.get("image_url"),
                type=it.get("type", "link"),
                source_domain=it.get("source_domain"),
            )
            if it.get("tags"):
                database.set_bookmark_tags(DB_PATH, bid, it["tags"])
            created += 1
        except Exception as e:
            failed += 1
            if len(errors) < 10:
                errors.append(f"{it.get('url', '?')}: {type(e).__name__}: {e}")
    return ImportResult(imported=created, failed=failed, errors=errors)


@router.get("/import/sample/{format}")
def import_sample(
    format: str,
    user: dict = Depends(auth.get_current_user),
):
    from .. import importer
    fmt = "karakeep" if format == "karakeep" else ("netscape" if format == "html" else format)
    content, media_type, filename = importer.sample(fmt)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

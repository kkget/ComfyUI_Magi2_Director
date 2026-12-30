"""Local ComfyUI endpoints for portable timelines, isolated from H3 routes."""
import asyncio
import json
import tempfile
from pathlib import Path
from zipfile import BadZipFile

from aiohttp import web

from .packs import MAX_BYTES, MAX_TIMELINE, export_pack, import_pack

CHUNK = 1024 * 1024


async def _private_upload(request, path, limit):
    size = 0
    with path.open("wb") as out:
        async for block in request.content.iter_chunked(CHUNK):
            size += len(block)
            if size > limit:
                raise web.HTTPRequestEntityTooLarge(max_size=limit, actual_size=size)
            out.write(block)


async def _import(request):
    import folder_paths
    if request.content_type != "application/zip":
        raise web.HTTPUnsupportedMediaType()
    root = Path(folder_paths.get_input_directory())
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "upload.zip"
        await _private_upload(request, archive, MAX_BYTES)
        try:
            timeline, files = await asyncio.to_thread(import_pack, archive, root)
        except (OSError, ValueError, BadZipFile, RuntimeError, TypeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"timeline": timeline, "files": files})


async def _export(request):
    import folder_paths
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType()
    root = Path(folder_paths.get_input_directory())
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "timeline.zip"
        body = Path(tmp) / "data.json"
        await _private_upload(request, body, MAX_TIMELINE)
        try:
            data = json.loads(body.read_bytes())
            await asyncio.to_thread(export_pack, data, root, archive)
        except (OSError, ValueError, BadZipFile, RuntimeError, TypeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        response = web.StreamResponse(headers={
            "Content-Type": "application/zip",
            "Content-Disposition": 'attachment; filename="MAGI-2.timeline.zip"',
            "Content-Length": str(archive.stat().st_size),
            "Cache-Control": "no-store",
        })
        await response.prepare(request)
        with archive.open("rb") as src:
            while block := src.read(CHUNK):
                await response.write(block)
        await response.write_eof()
        return response


def register(server):
    server.routes.post("/magi2_director/import")(_import)
    server.routes.post("/magi2_director/export")(_export)

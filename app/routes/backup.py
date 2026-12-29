"""Download a copy of the data, restore one, keep a daily copy, and export CSV files."""
import threading
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from .. import alerts, backup
from ..jobs import Job

EXPORTS = ("executions", "plans", "journal", "watchlists")


def jobs(ctx):
    return [Job("daily_backup", every=3600, run=lambda: backup.daily(ctx.db.path, ctx.now().date()), delay=60)]


def router(ctx):
    api = APIRouter()
    restoring = threading.Lock()

    def kept(name):
        if not backup.NAME.fullmatch(name) or not (path := backup.folder(ctx.db.path) / name).is_file():
            raise HTTPException(404, "No such backup file")
        return path

    def run_restore(upload):
        if not restoring.acquire(blocking=False):
            raise HTTPException(409, "A restore is already running.")
        try:
            with alerts.LOCK:  # no alert is judged against half old, half new rows
                out = backup.restore(ctx.db.path, upload, ctx.now().strftime("%Y%m%d-%H%M%S"))
        except backup.Refused as e:
            raise HTTPException(422, str(e))
        finally:
            restoring.release()
        return out | {"restored_at": ctx.now().isoformat(timespec="seconds")}

    @api.get("/api/backup")
    def download(prices: bool = Query(True)):
        temp = backup.temp_path(backup.folder(ctx.db.path))
        try:
            backup.export(ctx.db.path, temp, prices)
        except Exception:
            backup.remove(temp)
            raise
        name = f"swingdesk-{ctx.now().date()}{'' if prices else '-no-prices'}.db"
        return FileResponse(temp, filename=name, media_type="application/vnd.sqlite3",
                            background=BackgroundTask(backup.remove, temp))

    @api.get("/api/backups")
    def listing():
        out = []
        for path in backup.files(ctx.db.path):
            stat = path.stat()
            out.append({"name": path.name, "kind": "Daily" if path.name.startswith("auto-") else "Before a restore",
                        "size_mb": round(stat.st_size / 1e6, 2),
                        "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds")})
        return {"folder": str(backup.folder(ctx.db.path)), "files": out}

    @api.get("/api/backups/{name}")
    def fetch(name: str):
        return FileResponse(kept(name), filename=name, media_type="application/vnd.sqlite3")

    @api.post("/api/backups/{name}/restore")
    def restore_kept(name: str):
        source = kept(name)
        temp = backup.temp_path(source.parent)
        try:
            temp.write_bytes(source.read_bytes())  # restore may rewrite its input
            return run_restore(temp)
        finally:
            backup.remove(temp)

    @api.post("/api/restore")
    async def restore(request: Request):
        # This content type cannot be sent by a plain form on another website.
        if request.headers.get("content-type", "").split(";")[0] != "application/octet-stream":
            raise HTTPException(415, "Send the backup file as application/octet-stream.")
        temp = backup.temp_path(backup.folder(ctx.db.path))
        try:
            size = 0
            with open(temp, "wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > backup.MAX_UPLOAD:
                        raise HTTPException(413, "The file is larger than 1 GB.")
                    f.write(chunk)
            return await run_in_threadpool(run_restore, temp)
        finally:
            backup.remove(temp)

    @api.get("/api/export/{what}.csv")
    def export(what: str):
        if what not in EXPORTS:
            raise HTTPException(404, "No such export")
        with ctx.db.connect() as con:
            header, rows = backup.csv_export(con, what)
        return Response(backup.to_csv(header, rows), media_type="text/csv; charset=utf-8", headers={
            "Content-Disposition": f'attachment; filename="swingdesk-{what}-{ctx.now().date()}.csv"'})

    return api

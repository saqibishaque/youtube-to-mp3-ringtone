"""FastAPI backend for the YouTube to MP3 ringtone downloader."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time
import unicodedata
from urllib.parse import quote
import uuid

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.audio_service import (
    MAX_RINGTONE_SECONDS,
    AudioConversionError,
    InvalidTrimRangeError,
    extract_youtube_audio,
    trim_mp3_segment,
    validate_trim_bounds,
)
from backend.url_validator import URLValidationError, validate_youtube_url

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
TEMP_ROOT = Path(tempfile.gettempdir()) / "youtube-to-mp3-jobs"

JOB_TTL_SECONDS = int(os.environ.get("JOB_TTL_SECONDS", "600"))
MAX_SOURCE_SECONDS = int(os.environ.get("MAX_SOURCE_SECONDS", "1800"))
SWEEP_INTERVAL_SECONDS = 60
STREAM_CHUNK_SIZE = 64 * 1024
HEX_ID_PATTERN = re.compile(r"^[a-f0-9]{32}$")


@dataclass
class AudioJob:
    job_dir: Path
    source_path: Path
    title: str
    filename: str
    duration: float
    last_accessed_at: float


class ProcessRequest(BaseModel):
    url: str


class ProcessResponse(BaseModel):
    jobId: str
    title: str
    filename: str
    duration: float
    maxRingtoneDuration: float
    peaks: list[float]
    previewUrl: str


_jobs_lock = threading.Lock()
_active_jobs: dict[str, AudioJob] = {}


def _parse_allowed_origins() -> list[str]:
    raw = os.environ.get("ALLOWED_ORIGINS", "").strip()
    if not raw:
        return ["*"]
    origins = [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]
    return origins or ["*"]


def _cleanup_dir(path: Path) -> None:
    """Remove a temporary directory without raising on missing files."""
    shutil.rmtree(path, ignore_errors=True)


def _cleanup_expired_jobs(now: float | None = None) -> None:
    """Delete inactive jobs older than JOB_TTL_SECONDS and orphan temp folders."""
    current = now if now is not None else time.time()
    expired_dirs: list[Path] = []

    with _jobs_lock:
        expired_ids = [
            job_id
            for job_id, item in _active_jobs.items()
            if current - item.last_accessed_at > JOB_TTL_SECONDS
        ]
        for job_id in expired_ids:
            expired_dirs.append(_active_jobs.pop(job_id).job_dir)

    for folder in expired_dirs:
        _cleanup_dir(folder)

    if TEMP_ROOT.is_dir():
        for entry in TEMP_ROOT.iterdir():
            if not entry.is_dir():
                continue
            with _jobs_lock:
                tracked = entry.name in _active_jobs
            if not tracked:
                try:
                    age = current - entry.stat().st_mtime
                    if age > JOB_TTL_SECONDS:
                        _cleanup_dir(entry)
                except OSError:
                    pass


async def _periodic_cleanup(stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=SWEEP_INTERVAL_SECONDS)
        except asyncio.TimeoutError:
            _cleanup_expired_jobs()


@asynccontextmanager
async def lifespan(_: FastAPI):
    _cleanup_dir(TEMP_ROOT)
    TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    stop_event = asyncio.Event()
    sweeper = asyncio.create_task(_periodic_cleanup(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        await sweeper
        with _jobs_lock:
            _active_jobs.clear()
        _cleanup_dir(TEMP_ROOT)


app = FastAPI(title="YouTube to MP3", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_parse_allowed_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=[
        "Content-Disposition",
        "Content-Length",
        "Accept-Ranges",
        "Content-Range",
    ],
)


def _ascii_fallback_filename(filename: str) -> str:
    """Produce a safe ASCII fallback filename for Content-Disposition."""
    normalized = unicodedata.normalize("NFKD", filename)
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
    ascii_only = re.sub(r'["\\;\r\n]', "_", ascii_only).strip(" .")
    if not ascii_only or not ascii_only.lower().endswith(".mp3"):
        return "audio.mp3"
    stem = ascii_only[:-4].strip(" .")
    return f"{stem}.mp3" if stem else "audio.mp3"


def _build_content_disposition(filename: str) -> str:
    ascii_name = _ascii_fallback_filename(filename)
    utf8_quoted = quote(filename, safe="")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{utf8_quoted}"


@app.get("/api/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/process", response_model=ProcessResponse)
async def process_video(payload: ProcessRequest) -> ProcessResponse:
    try:
        validated = validate_youtube_url(payload.url)
    except URLValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    job_id = uuid.uuid4().hex
    job_dir = TEMP_ROOT / job_id

    try:
        extracted = await asyncio.to_thread(
            extract_youtube_audio,
            validated.canonical_url,
            job_dir,
            MAX_SOURCE_SECONDS,
        )
    except AudioConversionError as exc:
        _cleanup_dir(job_dir)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        _cleanup_dir(job_dir)
        raise HTTPException(
            status_code=500, detail="An unexpected server error occurred."
        ) from exc

    with _jobs_lock:
        _active_jobs[job_id] = AudioJob(
            job_dir=job_dir,
            source_path=extracted.source_path,
            title=extracted.title,
            filename=extracted.download_filename,
            duration=extracted.duration,
            last_accessed_at=time.time(),
        )

    return ProcessResponse(
        jobId=job_id,
        title=extracted.title,
        filename=extracted.download_filename,
        duration=extracted.duration,
        maxRingtoneDuration=MAX_RINGTONE_SECONDS,
        peaks=extracted.peaks,
        previewUrl=f"/api/jobs/{job_id}/preview",
    )


@app.get("/api/jobs/{job_id}/preview")
def preview_audio(job_id: str) -> FileResponse:
    if not HEX_ID_PATTERN.match(job_id):
        raise HTTPException(status_code=400, detail="Invalid audio job token.")

    with _jobs_lock:
        job = _active_jobs.get(job_id)
        if job:
            job.last_accessed_at = time.time()

    if not job or not job.source_path.is_file():
        raise HTTPException(
            status_code=404,
            detail="This audio session has expired. Please convert the URL again.",
        )

    return FileResponse(
        job.source_path,
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/jobs/{job_id}/download")
async def download_ringtone(
    job_id: str,
    start: float = Query(..., ge=0.0),
    end: float = Query(..., gt=0.0),
) -> StreamingResponse:
    if not HEX_ID_PATTERN.match(job_id):
        raise HTTPException(status_code=400, detail="Invalid audio job token.")

    with _jobs_lock:
        job = _active_jobs.get(job_id)

    if not job or not job.source_path.is_file():
        if job:
            with _jobs_lock:
                _active_jobs.pop(job_id, None)
            _cleanup_dir(job.job_dir)
        raise HTTPException(
            status_code=404,
            detail="This audio session has expired or was already downloaded. Please convert the URL again.",
        )

    try:
        safe_start, safe_end = validate_trim_bounds(start, end, job.duration)
    except InvalidTrimRangeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    with _jobs_lock:
        job = _active_jobs.pop(job_id, None)

    if not job or not job.source_path.is_file():
        raise HTTPException(
            status_code=404,
            detail="This audio session has expired or was already downloaded. Please convert the URL again.",
        )

    trimmed_path = job.job_dir / "ringtone.mp3"
    try:
        await asyncio.to_thread(
            trim_mp3_segment, job.source_path, trimmed_path, safe_start, safe_end
        )
    except AudioConversionError as exc:
        _cleanup_dir(job.job_dir)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        _cleanup_dir(job.job_dir)
        raise HTTPException(
            status_code=500, detail="An unexpected server error occurred."
        ) from exc

    file_size = trimmed_path.stat().st_size

    def file_iterator():
        try:
            with open(trimmed_path, "rb") as fh:
                while True:
                    chunk = fh.read(STREAM_CHUNK_SIZE)
                    if not chunk:
                        break
                    yield chunk
        finally:
            _cleanup_dir(job.job_dir)

    headers = {
        "Content-Disposition": _build_content_disposition(job.filename),
        "Content-Length": str(file_size),
        "Cache-Control": "no-store",
    }
    return StreamingResponse(file_iterator(), media_type="audio/mpeg", headers=headers)


if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")

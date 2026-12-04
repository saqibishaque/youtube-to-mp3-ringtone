"""Audio extraction, waveform peak analysis, and MP3 ringtone trimming."""

from array import array
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import yt_dlp

MP3_BITRATE_KBPS = "192"
MAX_RINGTONE_SECONDS = 60.0
MIN_RINGTONE_SECONDS = 0.5
MAX_TITLE_LENGTH = 180
DEFAULT_WAVEFORM_BARS = 120

# Invalid Windows filename characters plus ASCII control chars.
_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_WHITESPACE_RUN = re.compile(r"\s+")

_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


class AudioConversionError(RuntimeError):
    """Raised when audio extraction, analysis, or MP3 trimming fails."""


class InvalidTrimRangeError(ValueError):
    """Raised when the requested start/end trim range is invalid."""


@dataclass(frozen=True)
class ExtractedAudio:
    """Processed source MP3 and metadata ready for preview and trimming."""

    title: str
    download_filename: str
    source_path: Path
    duration: float
    peaks: list[float]


def find_ffmpeg_executable() -> str | None:
    """Locate ffmpeg on PATH, via FFMPEG_PATH, or in common install locations."""
    env_path = os.environ.get("FFMPEG_PATH")
    if env_path and Path(env_path).is_file():
        return env_path

    on_path = shutil.which("ffmpeg")
    if on_path:
        return on_path

    local_appdata = os.environ.get("LOCALAPPDATA", "")
    common_candidates = [
        Path(r"C:\ffmpeg\bin\ffmpeg.exe"),
        Path(r"C:\Program Files\ffmpeg\bin\ffmpeg.exe"),
        Path(r"C:\Program Files\Shotcut\ffmpeg.exe"),
    ]
    if local_appdata:
        common_candidates.append(
            Path(local_appdata) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe"
        )

    for candidate in common_candidates:
        if candidate.is_file():
            return str(candidate)

    return None


def find_ffprobe_executable(ffmpeg_exe: str | None = None) -> str | None:
    """Locate ffprobe alongside ffmpeg or on PATH."""
    env_path = os.environ.get("FFPROBE_PATH")
    if env_path and Path(env_path).is_file():
        return env_path

    on_path = shutil.which("ffprobe")
    if on_path:
        return on_path

    if ffmpeg_exe:
        ffprobe_name = "ffprobe.exe" if os.name == "nt" else "ffprobe"
        sibling = Path(ffmpeg_exe).with_name(ffprobe_name)
        if sibling.is_file():
            return str(sibling)

    return None


def sanitize_windows_filename(title: str) -> str:
    """Sanitize a video title into a safe filename stem without extension."""
    if not isinstance(title, str):
        return "audio"

    # Replace invalid Windows characters and path separators to prevent traversal.
    cleaned = _INVALID_FILENAME_CHARS.sub("_", title)
    cleaned = _WHITESPACE_RUN.sub(" ", cleaned)
    # Windows forbids trailing spaces and trailing periods on filenames.
    cleaned = cleaned.strip(" .")

    if not cleaned:
        return "audio"

    if len(cleaned) > MAX_TITLE_LENGTH:
        cleaned = cleaned[:MAX_TITLE_LENGTH].rstrip(" .") or "audio"

    if cleaned.upper() in _WINDOWS_RESERVED_NAMES:
        cleaned = f"{cleaned}_"

    return cleaned


def get_audio_duration(mp3_path: Path, ffmpeg_exe: str) -> float:
    """Return accurate audio duration in seconds using ffprobe."""
    ffprobe_exe = find_ffprobe_executable(ffmpeg_exe)
    if not ffprobe_exe:
        raise AudioConversionError("FFprobe was not found on the server.")

    try:
        proc = subprocess.run(
            [
                ffprobe_exe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(mp3_path),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=20,
        )
        duration = float(proc.stdout.strip())
    except (subprocess.SubprocessError, ValueError) as exc:
        raise AudioConversionError("Could not determine audio duration.") from exc

    if duration <= 0:
        raise AudioConversionError("The extracted audio file is empty.")

    return round(duration, 3)


def extract_waveform_peaks(
    mp3_path: Path, ffmpeg_exe: str, num_bars: int = DEFAULT_WAVEFORM_BARS
) -> list[float]:
    """Generate normalized waveform peak bars [0.08..1.0] for timeline display."""
    try:
        proc = subprocess.run(
            [
                ffmpeg_exe,
                "-v",
                "error",
                "-i",
                str(mp3_path),
                "-ac",
                "1",
                "-ar",
                "2000",
                "-f",
                "s16le",
                "pipe:1",
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )
    except subprocess.SubprocessError:
        return [0.35] * num_bars

    samples = array("h")
    usable_bytes = len(proc.stdout) - (len(proc.stdout) % 2)
    samples.frombytes(proc.stdout[:usable_bytes])
    if sys.byteorder != "little":
        samples.byteswap()

    total = len(samples)
    if total == 0:
        return [0.2] * num_bars

    raw_peaks: list[int] = []
    for i in range(num_bars):
        start_idx = (i * total) // num_bars
        end_idx = max(start_idx + 1, ((i + 1) * total) // num_bars)
        chunk = samples[start_idx:end_idx]
        peak = max((abs(v) for v in chunk), default=0)
        raw_peaks.append(peak)

    max_peak = max(raw_peaks) or 1
    return [round(0.08 + 0.92 * (p / max_peak), 3) for p in raw_peaks]


def extract_youtube_audio(
    canonical_url: str, job_dir: Path, max_source_seconds: int | None = 1800
) -> ExtractedAudio:
    """Download authorized YouTube audio as 192 kbps MP3 and compute waveform metadata."""
    ffmpeg_exe = find_ffmpeg_executable()
    if not ffmpeg_exe:
        raise AudioConversionError(
            "FFmpeg was not found on the server. Please install FFmpeg before running."
        )

    job_dir.mkdir(parents=True, exist_ok=True)
    output_template = str(job_dir / "source.%(ext)s")
    expected_mp3 = job_dir / "source.mp3"

    ydl_opts = {
        "format": "bestaudio/best",
        "noplaylist": True,
        "outtmpl": output_template,
        "ffmpeg_location": str(Path(ffmpeg_exe).parent),
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": MP3_BITRATE_KBPS,
            }
        ],
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "socket_timeout": 30,
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(canonical_url, download=False)
            if not info:
                raise AudioConversionError("Could not retrieve video information.")

            if info.get("is_live") or info.get("live_status") == "is_live":
                raise AudioConversionError(
                    "Live streams are not supported for MP3 conversion."
                )

            reported_duration = info.get("duration")
            if (
                max_source_seconds
                and isinstance(reported_duration, (int, float))
                and reported_duration > max_source_seconds
            ):
                limit_minutes = max_source_seconds // 60
                raise AudioConversionError(
                    f"Source audio exceeds the {limit_minutes}-minute server processing limit."
                )

            raw_title = (info.get("title") or "audio").strip()
            ydl.download([canonical_url])
    except AudioConversionError:
        raise
    except yt_dlp.utils.DownloadError as exc:
        raise AudioConversionError(_map_ytdlp_error(str(exc))) from exc
    except Exception as exc:
        raise AudioConversionError(
            "An unexpected error occurred while processing the audio."
        ) from exc

    if not expected_mp3.is_file() or expected_mp3.stat().st_size == 0:
        raise AudioConversionError("Failed to generate the source MP3 file.")

    duration = get_audio_duration(expected_mp3, ffmpeg_exe)
    peaks = extract_waveform_peaks(expected_mp3, ffmpeg_exe)
    safe_stem = sanitize_windows_filename(raw_title)

    return ExtractedAudio(
        title=raw_title,
        download_filename=f"{safe_stem}.mp3",
        source_path=expected_mp3,
        duration=duration,
        peaks=peaks,
    )


def validate_trim_bounds(
    start: float, end: float, total_duration: float
) -> tuple[float, float]:
    """Validate and clamp start/end timestamps for ringtone generation."""
    if not isinstance(start, (int, float)) or not isinstance(end, (int, float)):
        raise InvalidTrimRangeError("Start and end times must be valid numbers.")

    if start < 0:
        raise InvalidTrimRangeError("Start time cannot be negative.")

    if start >= total_duration:
        raise InvalidTrimRangeError("Start time must be within the audio duration.")

    clamped_end = min(float(end), float(total_duration))
    if clamped_end <= start:
        raise InvalidTrimRangeError("End time must be after start time.")

    segment_length = clamped_end - start
    min_required = min(MIN_RINGTONE_SECONDS, total_duration)
    if segment_length < min_required:
        raise InvalidTrimRangeError(
            f"Ringtone selection must be at least {min_required:.1f} seconds long."
        )

    if segment_length > MAX_RINGTONE_SECONDS + 0.05:
        raise InvalidTrimRangeError(
            f"Ringtone selection cannot exceed {int(MAX_RINGTONE_SECONDS)} seconds."
        )

    return round(float(start), 3), round(clamped_end, 3)


def trim_mp3_segment(
    source_path: Path, output_path: Path, start: float, end: float
) -> Path:
    """Trim source_path from start to end seconds and encode a 192 kbps MP3."""
    ffmpeg_exe = find_ffmpeg_executable()
    if not ffmpeg_exe:
        raise AudioConversionError("FFmpeg was not found on the server.")

    segment_length = max(0.1, end - start)
    fast_seek = max(0.0, start - 2.0)
    accurate_offset = start - fast_seek

    cmd = [
        ffmpeg_exe,
        "-y",
        "-v",
        "error",
        "-ss",
        f"{fast_seek:.3f}",
        "-i",
        str(source_path),
        "-ss",
        f"{accurate_offset:.3f}",
        "-t",
        f"{segment_length:.3f}",
        "-vn",
        "-acodec",
        "libmp3lame",
        "-b:a",
        f"{MP3_BITRATE_KBPS}k",
        str(output_path),
    ]

    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=60)
    except subprocess.SubprocessError as exc:
        raise AudioConversionError("Failed to trim the selected MP3 segment.") from exc

    if not output_path.is_file() or output_path.stat().st_size == 0:
        raise AudioConversionError("Generated ringtone MP3 file was empty.")

    return output_path


def _map_ytdlp_error(message: str) -> str:
    """Convert raw yt-dlp error strings into clear user-facing messages."""
    lowered = message.lower()

    if "private video" in lowered:
        return "This video is private and cannot be downloaded."
    if "video unavailable" in lowered or "this video has been removed" in lowered:
        return "This video is unavailable or has been removed."
    if "members-only" in lowered or "join this channel" in lowered:
        return "Members-only videos cannot be accessed."
    if "sign in" in lowered or "age" in lowered or "confirm you're not a bot" in lowered:
        return "This video requires authentication or is restricted and cannot be processed."
    if "drm" in lowered or "protected" in lowered:
        return "DRM-protected content cannot be processed."
    if "http error 404" in lowered or "not found" in lowered:
        return "The requested video could not be found."
    if (
        "timed out" in lowered
        or "failed to resolve" in lowered
        or "unable to download webpage" in lowered
    ):
        return "Could not connect to YouTube. Please check your connection and try again."
    if "ffmpeg" in lowered or "ffprobe" in lowered:
        return "Audio conversion failed because FFmpeg encountered an error."

    return "Could not process this YouTube video. Verify the URL is valid and accessible."

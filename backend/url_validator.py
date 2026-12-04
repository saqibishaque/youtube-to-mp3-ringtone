"""Validation and canonicalization for supported YouTube video URLs."""

from dataclasses import dataclass
import re
from urllib.parse import parse_qs, urlparse

VIDEO_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")
MAX_URL_LENGTH = 2048

YOUTUBE_DOMAINS = frozenset(
    {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
    }
)
SHORT_DOMAINS = frozenset({"youtu.be", "www.youtu.be"})


@dataclass(frozen=True)
class ValidatedYouTubeURL:
    """Validated YouTube video reference."""

    video_id: str
    canonical_url: str


class URLValidationError(ValueError):
    """Raised when a submitted URL is not a supported YouTube video URL."""


def validate_youtube_url(raw_url: str) -> ValidatedYouTubeURL:
    """Validate a YouTube video URL and return its canonical watch URL.

    Supports:
    - https://www.youtube.com/watch?v=VIDEO_ID
    - https://youtu.be/VIDEO_ID
    - https://www.youtube.com/shorts/VIDEO_ID
    (including http://, mobile m.youtube.com, and bare youtube.com)
    """
    if not isinstance(raw_url, str):
        raise URLValidationError("Please enter a valid YouTube video URL.")

    cleaned = raw_url.strip()
    if not cleaned:
        raise URLValidationError("Please paste a YouTube video URL.")

    if len(cleaned) > MAX_URL_LENGTH:
        raise URLValidationError("The provided URL is too long.")

    if any(ch.isspace() for ch in cleaned):
        raise URLValidationError("The URL contains invalid whitespace.")

    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise URLValidationError(
            "Please enter a complete URL starting with http:// or https://."
        )

    if parsed.username or parsed.password:
        raise URLValidationError("Invalid YouTube URL format.")

    host = (parsed.hostname or "").lower()
    if not host:
        raise URLValidationError("Invalid URL hostname.")

    video_id = _extract_video_id(host, parsed.path, parsed.query)
    if not video_id or not VIDEO_ID_PATTERN.match(video_id):
        raise URLValidationError(
            "Unsupported or invalid YouTube URL. Use a valid watch, youtu.be, or shorts video URL."
        )

    return ValidatedYouTubeURL(
        video_id=video_id,
        canonical_url=f"https://www.youtube.com/watch?v={video_id}",
    )


def _extract_video_id(host: str, path: str, query: str) -> str | None:
    """Extract a YouTube video ID from recognized hosts and paths."""
    segments = [seg for seg in path.split("/") if seg]

    if host in SHORT_DOMAINS:
        if len(segments) == 1:
            return segments[0]
        return None

    if host in YOUTUBE_DOMAINS:
        if path == "/watch" or (len(segments) == 1 and segments[0] == "watch"):
            params = parse_qs(query, keep_blank_values=False)
            values = params.get("v")
            if values and len(values) == 1:
                return values[0]
            return None

        if len(segments) == 2 and segments[0] in {"shorts", "live", "embed"}:
            return segments[1]

        return None

    raise URLValidationError(
        "Only YouTube video URLs (youtube.com or youtu.be) are supported."
    )

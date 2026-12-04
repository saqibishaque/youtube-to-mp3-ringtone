"""Tests for URL validation, filename sanitization, trimming, download, and cleanup."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.app import TEMP_ROOT, app
from backend.audio_service import (
    InvalidTrimRangeError,
    find_ffmpeg_executable,
    find_ffprobe_executable,
    sanitize_windows_filename,
    validate_trim_bounds,
)
from backend.url_validator import URLValidationError, validate_youtube_url


class URLValidationTests(unittest.TestCase):
    def test_valid_youtube_urls(self):
        cases = [
            "https://www.youtube.com/watch?v=jNQXAC9IVRw",
            "http://youtube.com/watch?v=jNQXAC9IVRw&t=5s",
            "https://m.youtube.com/watch?v=jNQXAC9IVRw&list=PL12345",
            "https://youtu.be/jNQXAC9IVRw",
            "https://youtu.be/jNQXAC9IVRw?si=abc123",
            "https://www.youtube.com/shorts/jNQXAC9IVRw",
            "https://www.youtube.com/shorts/jNQXAC9IVRw?feature=share",
        ]
        for url in cases:
            with self.subTest(url=url):
                result = validate_youtube_url(url)
                self.assertEqual(result.video_id, "jNQXAC9IVRw")
                self.assertEqual(
                    result.canonical_url, "https://www.youtube.com/watch?v=jNQXAC9IVRw"
                )

    def test_invalid_non_youtube_and_malformed_urls(self):
        bad_cases = [
            "",
            "   ",
            "not a url",
            "youtube.com/watch?v=jNQXAC9IVRw",
            "ftp://www.youtube.com/watch?v=jNQXAC9IVRw",
            "javascript:alert(1)",
            "https://vimeo.com/123456",
            "https://example.com/watch?v=jNQXAC9IVRw",
            "https://notyoutube.com/watch?v=jNQXAC9IVRw",
            "https://youtube.com.evil.com/watch?v=jNQXAC9IVRw",
            "https://www.youtube.com/",
            "https://www.youtube.com/watch",
            "https://www.youtube.com/watch?v=too_short",
            "https://youtu.be/jNQXAC9IVRw/extra",
            "https://www.youtube.com/playlist?list=PL1234567890",
        ]
        for url in bad_cases:
            with self.subTest(url=url):
                with self.assertRaises(URLValidationError):
                    validate_youtube_url(url)


class FilenameSanitizationTests(unittest.TestCase):
    def test_windows_invalid_chars_and_traversal(self):
        self.assertEqual(
            sanitize_windows_filename('My Video: Part 1? <2026> "Best" / Mix\\Test|*'),
            "My Video_ Part 1_ _2026_ _Best_ _ Mix_Test__",
        )
        self.assertEqual(sanitize_windows_filename("../../etc/passwd"), "_.._etc_passwd")
        self.assertEqual(sanitize_windows_filename(".."), "audio")
        self.assertEqual(sanitize_windows_filename("Wait... What?"), "Wait... What_")
        self.assertEqual(sanitize_windows_filename("...   "), "audio")
        self.assertEqual(sanitize_windows_filename("Title... "), "Title")

    def test_windows_reserved_device_names(self):
        for reserved in ["CON", "con", "PRN", "AUX", "NUL", "COM1", "LPT9"]:
            with self.subTest(reserved=reserved):
                self.assertEqual(sanitize_windows_filename(reserved), f"{reserved}_")


class TrimValidationTests(unittest.TestCase):
    def test_valid_trim_bounds(self):
        self.assertEqual(validate_trim_bounds(5.0, 25.0, 120.0), (5.0, 25.0))
        self.assertEqual(validate_trim_bounds(0.0, 60.0, 120.0), (0.0, 60.0))
        self.assertEqual(validate_trim_bounds(10.0, 25.0, 19.0), (10.0, 19.0))

    def test_invalid_trim_bounds(self):
        invalid_cases = [
            (-1.0, 10.0, 60.0),
            (10.0, 10.0, 60.0),
            (15.0, 10.0, 60.0),
            (65.0, 70.0, 60.0),
            (10.0, 10.2, 60.0),
            (0.0, 61.0, 120.0),
        ]
        for start, end, total in invalid_cases:
            with self.subTest(start=start, end=end, total=total):
                with self.assertRaises(InvalidTrimRangeError):
                    validate_trim_bounds(start, end, total)


class LiveEndToEndTests(unittest.TestCase):
    def test_ffmpeg_detected(self):
        self.assertIsNotNone(find_ffmpeg_executable())

    def test_health_and_error_cleanup(self):
        with TestClient(app) as client:
            health = client.get("/api/health")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json(), {"status": "ok"})

            for bad_url in [
                "not-a-url",
                "https://vimeo.com/12345",
                "https://www.youtube.com/watch?v=bad",
            ]:
                resp = client.post("/api/process", json={"url": bad_url})
                self.assertEqual(resp.status_code, 400)
                self.assertIn("detail", resp.json())

            unavailable = client.post(
                "/api/process",
                json={"url": "https://www.youtube.com/watch?v=___________"},
            )
            self.assertEqual(unavailable.status_code, 422)
            self.assertIn("detail", unavailable.json())
            self.assertEqual(list(TEMP_ROOT.iterdir()), [])

    def test_process_preview_trim_download_and_cleanup(self):
        test_url = "https://www.youtube.com/watch?v=jNQXAC9IVRw"
        with TestClient(app) as client:
            resp = client.post("/api/process", json={"url": test_url})
            self.assertEqual(resp.status_code, 200, resp.text)
            data = resp.json()

            self.assertEqual(data["title"], "Me at the zoo")
            self.assertEqual(data["filename"], "Me at the zoo.mp3")
            self.assertGreater(data["duration"], 15.0)
            self.assertEqual(data["maxRingtoneDuration"], 60.0)
            self.assertEqual(len(data["peaks"]), 120)
            self.assertTrue(all(0.0 <= p <= 1.0 for p in data["peaks"]))

            # Verify preview audio supports HTTP Range requests (required for mobile seeking)
            preview = client.get(
                data["previewUrl"], headers={"Range": "bytes=0-1023"}
            )
            self.assertIn(preview.status_code, (200, 206))
            self.assertEqual(preview.headers["content-type"], "audio/mpeg")

            # Invalid trim range returns 400 and preserves the job
            job_id = data["jobId"]
            bad_trim = client.get(
                f"/api/jobs/{job_id}/download?start=10&end=5"
            )
            self.assertEqual(bad_trim.status_code, 400)
            self.assertEqual(len(list(TEMP_ROOT.iterdir())), 1)

            # Valid 8-second ringtone download
            dl_resp = client.get(
                f"/api/jobs/{job_id}/download?start=3.5&end=11.5"
            )
            self.assertEqual(dl_resp.status_code, 200)
            self.assertEqual(dl_resp.headers["content-type"], "audio/mpeg")
            self.assertIn(
                'filename="Me at the zoo.mp3"',
                dl_resp.headers["content-disposition"],
            )

            # Verify MP3 codec, 192 kbps bitrate, and ~8.0s trimmed duration
            ffmpeg_exe = find_ffmpeg_executable()
            ffprobe_exe = find_ffprobe_executable(ffmpeg_exe)
            if ffprobe_exe:
                with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
                    tmp.write(dl_resp.content)
                    tmp_path = Path(tmp.name)
                try:
                    probe = subprocess.run(
                        [
                            ffprobe_exe,
                            "-v",
                            "error",
                            "-select_streams",
                            "a:0",
                            "-show_entries",
                            "stream=codec_name,bit_rate:format=duration",
                            "-of",
                            "default=noprint_wrappers=1",
                            str(tmp_path),
                        ],
                        capture_output=True,
                        text=True,
                        check=True,
                    )
                    self.assertIn("codec_name=mp3", probe.stdout)
                    self.assertIn("bit_rate=192000", probe.stdout)
                    dur_line = [
                        line for line in probe.stdout.splitlines() if line.startswith("duration=")
                    ][0]
                    trimmed_duration = float(dur_line.split("=", 1)[1])
                    self.assertGreaterEqual(trimmed_duration, 7.5)
                    self.assertLessEqual(trimmed_duration, 8.5)
                finally:
                    tmp_path.unlink(missing_ok=True)

            # Temp job folder must be deleted immediately after download completes
            self.assertEqual(list(TEMP_ROOT.iterdir()), [])

            # Re-requesting cleaned-up job fails cleanly with 404
            second_dl = client.get(
                f"/api/jobs/{job_id}/download?start=3.5&end=11.5"
            )
            self.assertEqual(second_dl.status_code, 404)


if __name__ == "__main__":
    unittest.main()

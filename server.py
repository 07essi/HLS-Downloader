#!/usr/bin/env python3
"""
Local web downloader for direct MPEG-TS files and HLS playlists.

Usage:
    python server.py
    python server.py --port 8080

Open:
    http://127.0.0.1:8000/

What it does:
    - Serves index.html as a small local web interface.
    - Starts download jobs in the background.
    - Accepts directly accessible .m3u8 playlist URLs or .ts media URLs.
    - Can try to find a sibling playlist when a numbered segment URL is pasted,
      for example 360p398.ts -> 360p.m3u8.
    - Saves completed files under the local downloads/ folder.
    - Reports local FFmpeg status and can run the portable installer.

Dependencies:
    - Python 3.8+
    - Standard library only
    - ffmpeg on PATH or tools/ffmpeg/bin/ffmpeg.exe if MP4 remux is requested

Limits:
    - This tool does not decrypt DRM-protected streams.
    - This tool does not bypass logins, tokens, paywalls, or access controls.
"""

import argparse
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid
from collections import deque
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, Iterable, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urljoin, urlparse
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
INDEX_FILE = ROOT / "index.html"
DOWNLOAD_SCRIPT = ROOT / "download_video.py"
INSTALL_FFMPEG_SCRIPT = ROOT / "install_ffmpeg.py"
DOWNLOADS_DIR = ROOT / "downloads"
TOOLS_DIR = ROOT / "tools"
LOCAL_FFMPEG_ROOT = TOOLS_DIR / "ffmpeg"
USER_AGENT = "Local-HLS-Web-Downloader/1.0"
MAX_LOG_LINES = 900

JOBS: Dict[str, "DownloadJob"] = {}
JOBS_LOCK = threading.Lock()
INSTALL_LOCK = threading.Lock()
FFMPEG_INSTALL = {
    "status": "idle",
    "error": "",
    "return_code": None,
    "started_at": None,
    "finished_at": None,
    "logs": deque(maxlen=220),
}


def safe_print(text: str) -> None:
    try:
        print(text)
    except Exception:
        pass


def now_text() -> str:
    return time.strftime("%H:%M:%S")


def is_http_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def is_m3u8_url(value: str) -> bool:
    return urlparse(value).path.lower().endswith(".m3u8")


def is_ts_url(value: str) -> bool:
    return urlparse(value).path.lower().endswith(".ts")


def resolve_ffmpeg_path() -> Optional[Path]:
    env_binary = os.environ.get("FFMPEG_BINARY", "").strip()
    candidates = []

    if env_binary:
        candidates.append(Path(env_binary))

    if LOCAL_FFMPEG_ROOT.exists():
        names = ["ffmpeg.exe"] if os.name == "nt" else ["ffmpeg", "ffmpeg.exe"]
        for name in names:
            candidates.extend(LOCAL_FFMPEG_ROOT.rglob(name))

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()

    path_binary = shutil.which("ffmpeg")
    if path_binary:
        return Path(path_binary).resolve()

    return None


def ffmpeg_version(ffmpeg_path: Path) -> str:
    try:
        result = subprocess.run(
            [str(ffmpeg_path), "-version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""

    first_line = (result.stdout or result.stderr).splitlines()
    return first_line[0] if first_line else ""


def append_install_log(text: str) -> None:
    cleaned = text.strip()
    if not cleaned:
        return

    with INSTALL_LOCK:
        FFMPEG_INSTALL["logs"].append(f"[{now_text()}] {cleaned}")


def install_snapshot() -> dict:
    with INSTALL_LOCK:
        return {
            "status": FFMPEG_INSTALL["status"],
            "error": FFMPEG_INSTALL["error"],
            "return_code": FFMPEG_INSTALL["return_code"],
            "started_at": FFMPEG_INSTALL["started_at"],
            "finished_at": FFMPEG_INSTALL["finished_at"],
            "logs": list(FFMPEG_INSTALL["logs"]),
        }


def ffmpeg_status() -> dict:
    ffmpeg_path = resolve_ffmpeg_path()
    installed = ffmpeg_path is not None

    return {
        "installed": installed,
        "path": str(ffmpeg_path) if ffmpeg_path else "",
        "version": ffmpeg_version(ffmpeg_path) if ffmpeg_path else "",
        "installer_available": INSTALL_FFMPEG_SCRIPT.exists() and os.name == "nt",
        "install": install_snapshot(),
    }


def sanitize_output_name(value: str, use_ffmpeg: bool) -> str:
    name = Path(value.strip()).name if value and value.strip() else ""

    if not name:
        name = "download.mp4" if use_ffmpeg else "download.ts"

    name = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip(" .")

    if not name:
        name = "download.mp4" if use_ffmpeg else "download.ts"

    suffix = Path(name).suffix.lower()
    if not suffix:
        name += ".mp4" if use_ffmpeg else ".ts"

    return name


def output_path_for(name: str) -> Path:
    DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
    candidate = (DOWNLOADS_DIR / name).resolve()

    if not str(candidate).lower().startswith(str(DOWNLOADS_DIR.resolve()).lower()):
        raise ValueError("Output path escapes downloads folder.")

    return candidate


def request_text_sample(url: str, size: int = 8192) -> Optional[str]:
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Range": f"bytes=0-{size - 1}",
        },
    )

    try:
        with urlopen(request, timeout=12) as response:
            return response.read(size).decode("utf-8", errors="replace")
    except (HTTPError, URLError, TimeoutError, OSError):
        return None


def unique(values: Iterable[str]) -> Iterable[str]:
    seen = set()

    for value in values:
        if value in seen:
            continue
        seen.add(value)
        yield value


def playlist_candidates_from_segment(segment_url: str) -> Iterable[str]:
    parsed = urlparse(segment_url)
    folder = segment_url.rsplit("/", 1)[0] + "/"
    parent = folder.rstrip("/").rsplit("/", 1)[0] + "/"
    filename = Path(parsed.path).name
    candidate_names = []

    match = re.match(r"(.+?)(\d+)\.ts$", filename, re.IGNORECASE)
    if match:
        candidate_names.append(match.group(1) + ".m3u8")

    candidate_names.extend(
        [
            "index.m3u8",
            "playlist.m3u8",
            "master.m3u8",
            "main.m3u8",
            "prog_index.m3u8",
            "hls.m3u8",
        ]
    )

    same_folder = [urljoin(folder, name) for name in candidate_names]
    parent_folder = [urljoin(parent, name) for name in candidate_names]
    return unique(same_folder + parent_folder)


def discover_playlist(segment_url: str, job: "DownloadJob") -> Optional[str]:
    if not is_ts_url(segment_url):
        return None

    job.add_log("Checking for a sibling playlist next to the segment URL...")

    for candidate in playlist_candidates_from_segment(segment_url):
        sample = request_text_sample(candidate)

        if sample and "#EXTM3U" in sample and ".ts" in sample:
            job.add_log(f"Found playlist: {candidate}")
            return candidate

    job.add_log("No sibling playlist found. Downloading the pasted .ts file directly.")
    return None


class DownloadJob:
    def __init__(self, source_url: str, output_name: str, use_ffmpeg: bool, auto_playlist: bool):
        self.id = uuid.uuid4().hex[:12]
        self.source_url = source_url
        self.resolved_url = source_url
        self.output_name = output_name
        self.output_path = output_path_for(output_name)
        self.use_ffmpeg = use_ffmpeg
        self.auto_playlist = auto_playlist
        self.status = "queued"
        self.error = ""
        self.return_code: Optional[int] = None
        self.stage = "queued"
        self.progress = 0.0
        self.detail = ""
        self.started_at = time.time()
        self.finished_at: Optional[float] = None
        self.logs = deque(maxlen=MAX_LOG_LINES)
        self.lock = threading.Lock()

    def add_log(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned:
            return

        with self.lock:
            self.update_progress_from_log(cleaned)
            self.logs.append(f"[{now_text()}] {cleaned}")

    def update_progress_from_log(self, line: str) -> None:
        download_segment = re.search(
            r"Downloading segment (\d+)/(\d+):\s+([0-9.]+)%",
            line,
        )

        if download_segment:
            index = int(download_segment.group(1))
            total = max(int(download_segment.group(2)), 1)
            percent = float(download_segment.group(3))
            self.stage = "downloading"
            self.progress = min(80.0, ((index - 1 + percent / 100.0) / total) * 80.0)
            self.detail = f"Downloading segment {index} of {total}"
            return

        direct_download = re.search(r"Downloading .+:\s+([0-9.]+)%", line)

        if direct_download:
            self.stage = "downloading"
            self.progress = min(88.0, float(direct_download.group(1)) * 0.88)
            self.detail = "Downloading media file"
            return

        merge = re.search(r"Merging segment (\d+)/(\d+)", line)

        if merge:
            index = int(merge.group(1))
            total = max(int(merge.group(2)), 1)
            self.stage = "merging"
            self.progress = min(95.0, 80.0 + (index / total) * 15.0)
            self.detail = f"Merging segment {index} of {total}"
            return

        if "Running ffmpeg" in line or "Remuxing into:" in line:
            self.stage = "remuxing"
            self.progress = max(self.progress, 96.0)
            self.detail = "Remuxing with FFmpeg"
            return

        if line.startswith("Fetching playlist"):
            self.stage = "playlist"
            self.progress = max(self.progress, 2.0)
            self.detail = "Fetching playlist"
            return

        if line.startswith("Found ") and "segment" in line:
            self.stage = "playlist"
            self.progress = max(self.progress, 4.0)
            self.detail = line
            return

        if line.startswith("Done:"):
            self.stage = "done"
            self.progress = 100.0
            self.detail = "Finished"

    def snapshot(self) -> dict:
        with self.lock:
            size = self.output_path.stat().st_size if self.output_path.exists() else 0
            return {
                "id": self.id,
                "status": self.status,
                "source_url": self.source_url,
                "resolved_url": self.resolved_url,
                "output_name": self.output_name,
                "download_url": f"/downloads/{self.output_name}" if self.status == "done" else "",
                "use_ffmpeg": self.use_ffmpeg,
                "auto_playlist": self.auto_playlist,
                "error": self.error,
                "return_code": self.return_code,
                "stage": self.stage,
                "progress": round(self.progress, 1),
                "detail": self.detail,
                "size": size,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "logs": list(self.logs),
            }

    def run(self) -> None:
        with self.lock:
            self.status = "running"

        try:
            if self.auto_playlist and not is_m3u8_url(self.source_url):
                found = discover_playlist(self.source_url, self)
                if found:
                    with self.lock:
                        self.resolved_url = found

            command = [
                sys.executable,
                str(DOWNLOAD_SCRIPT),
                self.resolved_url,
                str(self.output_path),
            ]

            if self.use_ffmpeg:
                command.append("--ffmpeg")

            self.add_log("Starting download job...")
            ffmpeg_path = resolve_ffmpeg_path()
            env = os.environ.copy()

            if ffmpeg_path:
                env["FFMPEG_BINARY"] = str(ffmpeg_path)

            creationflags = 0
            if os.name == "nt":
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

            process = subprocess.Popen(
                command,
                cwd=str(ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=0,
                env=env,
                creationflags=creationflags,
            )

            assert process.stdout is not None
            current = []

            while True:
                char = process.stdout.read(1)
                if char == "" and process.poll() is not None:
                    break
                if not char:
                    time.sleep(0.05)
                    continue
                if char in {"\r", "\n"}:
                    if current:
                        self.add_log("".join(current))
                        current = []
                else:
                    current.append(char)

            if current:
                self.add_log("".join(current))

            self.return_code = process.wait()

            with self.lock:
                self.finished_at = time.time()

                if self.return_code == 0:
                    self.status = "done"
                    self.error = ""
                    self.stage = "done"
                    self.progress = 100.0
                    self.detail = "Finished"
                else:
                    self.status = "error"
                    self.error = f"Downloader exited with code {self.return_code}."
                    self.detail = self.error

        except Exception as exc:
            with self.lock:
                self.status = "error"
                self.error = str(exc)
                self.detail = str(exc)
                self.finished_at = time.time()
            self.add_log(f"Error: {exc}")


def run_ffmpeg_install() -> None:
    with INSTALL_LOCK:
        FFMPEG_INSTALL["status"] = "running"
        FFMPEG_INSTALL["error"] = ""
        FFMPEG_INSTALL["return_code"] = None
        FFMPEG_INSTALL["started_at"] = time.time()
        FFMPEG_INSTALL["finished_at"] = None
        FFMPEG_INSTALL["logs"].clear()

    try:
        if not INSTALL_FFMPEG_SCRIPT.exists():
            raise RuntimeError(f"Missing installer script: {INSTALL_FFMPEG_SCRIPT}")

        append_install_log("Starting portable FFmpeg install...")

        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        process = subprocess.Popen(
            [sys.executable, str(INSTALL_FFMPEG_SCRIPT)],
            cwd=str(ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            creationflags=creationflags,
        )

        assert process.stdout is not None

        for line in process.stdout:
            append_install_log(line)

        return_code = process.wait()

        with INSTALL_LOCK:
            FFMPEG_INSTALL["return_code"] = return_code
            FFMPEG_INSTALL["finished_at"] = time.time()

            if return_code == 0 and resolve_ffmpeg_path():
                FFMPEG_INSTALL["status"] = "done"
                FFMPEG_INSTALL["error"] = ""
            else:
                FFMPEG_INSTALL["status"] = "error"
                FFMPEG_INSTALL["error"] = f"Installer exited with code {return_code}."

    except Exception as exc:
        with INSTALL_LOCK:
            FFMPEG_INSTALL["status"] = "error"
            FFMPEG_INSTALL["error"] = str(exc)
            FFMPEG_INSTALL["finished_at"] = time.time()
        append_install_log(f"Error: {exc}")


def start_ffmpeg_install() -> None:
    with INSTALL_LOCK:
        if FFMPEG_INSTALL["status"] == "running":
            return

    thread = threading.Thread(target=run_ffmpeg_install, name="ffmpeg-install", daemon=True)
    thread.start()


def start_job(payload: dict) -> DownloadJob:
    source_url = str(payload.get("url", "")).strip()
    use_ffmpeg = bool(payload.get("ffmpeg", False))
    auto_playlist = bool(payload.get("auto_playlist", True))
    output_name = sanitize_output_name(str(payload.get("output", "")), use_ffmpeg)

    if not is_http_url(source_url):
        raise ValueError("Enter a valid http or https URL.")

    if not DOWNLOAD_SCRIPT.exists():
        raise ValueError(f"Missing downloader script: {DOWNLOAD_SCRIPT}")

    job = DownloadJob(source_url, output_name, use_ffmpeg, auto_playlist)

    with JOBS_LOCK:
        JOBS[job.id] = job

    thread = threading.Thread(target=job.run, name=f"download-{job.id}", daemon=True)
    thread.start()
    return job


def list_downloads() -> list:
    DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
    items = []

    for path in sorted(DOWNLOADS_DIR.iterdir(), key=lambda item: item.stat().st_mtime, reverse=True):
        if not path.is_file():
            continue

        stat = path.stat()
        items.append(
            {
                "name": path.name,
                "size": stat.st_size,
                "modified": stat.st_mtime,
                "url": f"/downloads/{path.name}",
            }
        )

    return items


class AppHandler(SimpleHTTPRequestHandler):
    server_version = "HLSWebDownloader/1.0"

    def log_message(self, format: str, *args) -> None:
        return

    def send_json(self, data: dict, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(data, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path: Path, download_name: Optional[str] = None) -> None:
        if not path.exists() or not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return

        size = path.stat().st_size
        content_type = mimetypes.guess_type(str(path))[0] or "application/octet-stream"

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))

        if download_name:
            self.send_header(
                "Content-Disposition",
                f'attachment; filename="{download_name.replace(chr(34), "_")}"',
            )

        self.end_headers()

        with path.open("rb") as file_handle:
            shutil.copyfileobj(file_handle, self.wfile, length=1024 * 1024)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path in {"/", "/index.html"}:
            self.send_file(INDEX_FILE)
            return

        if path == "/api/downloads":
            self.send_json({"downloads": list_downloads()})
            return

        if path == "/api/ffmpeg":
            self.send_json(ffmpeg_status())
            return

        if path.startswith("/api/jobs/"):
            job_id = path.rsplit("/", 1)[-1]

            with JOBS_LOCK:
                job = JOBS.get(job_id)

            if not job:
                self.send_json({"error": "Job not found."}, HTTPStatus.NOT_FOUND)
                return

            self.send_json(job.snapshot())
            return

        if path.startswith("/downloads/"):
            name = Path(unquote(path.rsplit("/", 1)[-1])).name
            file_path = (DOWNLOADS_DIR / name).resolve()

            if not str(file_path).lower().startswith(str(DOWNLOADS_DIR.resolve()).lower()):
                self.send_error(HTTPStatus.BAD_REQUEST, "Bad download path")
                return

            self.send_file(file_path, download_name=name)
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self) -> None:
        parsed = urlparse(self.path)

        if parsed.path == "/api/ffmpeg/install":
            try:
                start_ffmpeg_install()
                self.send_json(ffmpeg_status(), HTTPStatus.ACCEPTED)
            except Exception as exc:
                self.send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        if parsed.path != "/api/download":
            self.send_error(HTTPStatus.NOT_FOUND, "Not found")
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            job = start_job(payload)
            self.send_json(job.snapshot(), HTTPStatus.CREATED)
        except json.JSONDecodeError:
            self.send_json({"error": "Request body must be JSON."}, HTTPStatus.BAD_REQUEST)
        except ValueError as exc:
            self.send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self.send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the local HLS downloader web app.")
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind")
    parser.add_argument("--port", type=int, default=8000, help="Port to bind")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)

    server = ThreadingHTTPServer((args.host, args.port), AppHandler)
    safe_print(f"Serving on http://{args.host}:{args.port}/")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        safe_print("\nStopping server...")
    finally:
        server.server_close()

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        try:
            (ROOT / "server.startup.err.log").write_text(
                traceback.format_exc(),
                encoding="utf-8",
            )
        except Exception:
            pass
        raise

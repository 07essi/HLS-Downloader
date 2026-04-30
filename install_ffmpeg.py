#!/usr/bin/env python3
"""
Install a portable FFmpeg build into this app's local tools/ffmpeg folder.

Usage:
    python install_ffmpeg.py

The script downloads a Windows portable build, extracts it inside the app
workspace, and leaves ffmpeg.exe at:
    tools/ffmpeg/bin/ffmpeg.exe

It does not modify the system PATH and does not install anything globally.
"""

import shutil
import sys
import zipfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
TOOLS_DIR = ROOT / "tools"
INSTALL_DIR = TOOLS_DIR / "ffmpeg"
TMP_DIR = TOOLS_DIR / "_ffmpeg_install"
ZIP_PATH = TMP_DIR / "ffmpeg.zip"
FFMPEG_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
CHUNK_SIZE = 1024 * 1024


def format_bytes(size: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(size)

    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.1f} {unit}"
        value /= 1024

    return f"{size} B"


def ensure_inside_workspace(path: Path) -> Path:
    resolved = path.resolve()
    root = ROOT.resolve()

    if resolved != root and root not in resolved.parents:
        raise RuntimeError(f"Refusing to write outside workspace: {resolved}")

    return resolved


def clean_path(path: Path) -> None:
    resolved = ensure_inside_workspace(path)

    if not resolved.exists():
        return

    if resolved.is_dir():
        shutil.rmtree(resolved)
    else:
        resolved.unlink()


def download_zip() -> None:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    request = Request(FFMPEG_URL, headers={"User-Agent": "Local-HLS-Web-Downloader/1.0"})

    print(f"Downloading FFmpeg from {FFMPEG_URL}", flush=True)

    try:
        with urlopen(request, timeout=60) as response:
            total_header = response.headers.get("Content-Length")
            total = int(total_header) if total_header and total_header.isdigit() else None
            downloaded = 0

            with ZIP_PATH.open("wb") as handle:
                while True:
                    chunk = response.read(CHUNK_SIZE)
                    if not chunk:
                        break

                    handle.write(chunk)
                    downloaded += len(chunk)

                    if total:
                        percent = downloaded * 100 / total
                        print(
                            f"Download {percent:5.1f}% "
                            f"({format_bytes(downloaded)} / {format_bytes(total)})",
                            flush=True,
                        )
                    else:
                        print(f"Download {format_bytes(downloaded)}", flush=True)

    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Could not download FFmpeg: {exc}") from exc


def extract_zip() -> Path:
    extract_dir = TMP_DIR / "extract"
    clean_path(extract_dir)
    extract_dir.mkdir(parents=True, exist_ok=True)

    print("Extracting FFmpeg archive...", flush=True)

    with zipfile.ZipFile(ZIP_PATH) as archive:
        archive.extractall(extract_dir)

    matches = list(extract_dir.rglob("ffmpeg.exe"))

    if not matches:
        raise RuntimeError("The downloaded archive did not contain ffmpeg.exe.")

    ffmpeg_exe = matches[0]
    top_dir = ffmpeg_exe.parent.parent

    if not (top_dir / "bin" / "ffmpeg.exe").exists():
        raise RuntimeError("Could not identify the FFmpeg build folder.")

    return top_dir


def install_build(build_dir: Path) -> Path:
    clean_path(INSTALL_DIR)
    INSTALL_DIR.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(build_dir), str(INSTALL_DIR))

    ffmpeg_exe = INSTALL_DIR / "bin" / "ffmpeg.exe"

    if not ffmpeg_exe.exists():
        raise RuntimeError("FFmpeg install finished, but ffmpeg.exe is missing.")

    return ffmpeg_exe


def main() -> int:
    if sys.platform != "win32":
        print("This installer currently downloads a Windows FFmpeg build.", file=sys.stderr)
        return 1

    try:
        clean_path(TMP_DIR)
        download_zip()
        build_dir = extract_zip()
        ffmpeg_exe = install_build(build_dir)
        print(f"Installed FFmpeg: {ffmpeg_exe}", flush=True)
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr, flush=True)
        return 1
    finally:
        try:
            clean_path(TMP_DIR)
        except Exception as exc:
            print(f"Warning: could not clean installer temp files: {exc}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())

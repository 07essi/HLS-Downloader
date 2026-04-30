#!/usr/bin/env python3
"""
HLS / MPEG-TS Downloader

Usage:
    python download_video.py <URL> <output> [--ffmpeg]

Arguments:
    <URL>       URL of either a direct media file, such as a .ts file,
                or an HLS .m3u8 playlist.
    <output>    Path to the final output file, for example:
                full_video.ts
                full_video.mp4
    --ffmpeg    Optional. If present, the script downloads or creates a
                temporary .ts file first, then runs:
                    ffmpeg -y -i <ts_file> -c copy <mp4_file>

Examples:
    python download_video.py "https://example.com/video.ts" full_video.ts

    python download_video.py "https://example.com/playlist.m3u8" full_video.ts

    python download_video.py "https://example.com/playlist.m3u8" full_video.mp4 --ffmpeg

Dependencies:
    - Python 3.8+
    - Standard library only
    - ffmpeg must be installed and available on PATH if --ffmpeg is used

Notes:
    - This script downloads only directly accessible media URLs.
    - It does not decrypt DRM-protected streams or bypass access controls.
"""

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import List
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen


CHUNK_SIZE = 1024 * 256
RETRIES = 3
RETRY_DELAY_SECONDS = 2
SEGMENT_DELAY_SECONDS = 0.05
USER_AGENT = "Python-HLS-Downloader/1.0"
SEGMENTS_DIR_NAME = "segments"
SEGMENTS_MARKER_NAME = ".download_video_tmp"
ROOT = Path(__file__).resolve().parent
LOCAL_FFMPEG_ROOT = ROOT / "tools" / "ffmpeg"


class DownloadError(Exception):
    """Raised when a download or remux step fails."""


def is_m3u8_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.path.lower().endswith(".m3u8")


def make_request(url: str) -> Request:
    return Request(url, headers={"User-Agent": USER_AGENT})


def format_bytes(size: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(size)

    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.1f} {unit}"
        value /= 1024

    return f"{size} B"


def download_file(url: str, destination: Path, label: str = "file") -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    last_error = None

    for attempt in range(1, RETRIES + 1):
        try:
            with urlopen(make_request(url), timeout=30) as response:
                total_header = response.headers.get("Content-Length")
                total = int(total_header) if total_header and total_header.isdigit() else None
                downloaded = 0

                with destination.open("wb") as out_file:
                    while True:
                        chunk = response.read(CHUNK_SIZE)
                        if not chunk:
                            break

                        out_file.write(chunk)
                        downloaded += len(chunk)

                        if total:
                            percent = downloaded * 100 / total
                            progress = (
                                f"\rDownloading {label}: "
                                f"{percent:6.2f}% "
                                f"({format_bytes(downloaded)} / {format_bytes(total)})"
                            )
                        else:
                            progress = f"\rDownloading {label}: {format_bytes(downloaded)}"

                        print(progress, end="", flush=True)

                print()
                return

        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            last_error = exc
            print(
                f"\nDownload failed for {label} "
                f"(attempt {attempt}/{RETRIES}): {exc}",
                file=sys.stderr,
            )

            try:
                if destination.exists():
                    destination.unlink()
            except OSError:
                pass

            if attempt < RETRIES:
                time.sleep(RETRY_DELAY_SECONDS)

    raise DownloadError(f"Failed to download {label}: {url}") from last_error


def fetch_text(url: str) -> str:
    last_error = None

    for attempt in range(1, RETRIES + 1):
        try:
            with urlopen(make_request(url), timeout=30) as response:
                charset = response.headers.get_content_charset() or "utf-8"
                return response.read().decode(charset, errors="replace")

        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            last_error = exc
            print(
                f"Failed to fetch playlist "
                f"(attempt {attempt}/{RETRIES}): {exc}",
                file=sys.stderr,
            )

            if attempt < RETRIES:
                time.sleep(RETRY_DELAY_SECONDS)

    raise DownloadError(f"Failed to fetch playlist: {url}") from last_error


def parse_playlist_segments(playlist_url: str, playlist_text: str) -> List[str]:
    segment_urls = []

    for raw_line in playlist_text.splitlines():
        line = raw_line.strip()

        if not line or line.startswith("#"):
            continue

        absolute_url = urljoin(playlist_url, line)
        parsed = urlparse(absolute_url)

        if parsed.path.lower().endswith(".ts"):
            segment_urls.append(absolute_url)

    return segment_urls


def merge_segments(segment_paths: List[Path], output_ts: Path) -> None:
    output_ts.parent.mkdir(parents=True, exist_ok=True)

    with output_ts.open("wb") as merged:
        for index, segment_path in enumerate(segment_paths, start=1):
            print(f"Merging segment {index}/{len(segment_paths)}: {segment_path.name}")
            with segment_path.open("rb") as segment:
                shutil.copyfileobj(segment, merged, length=CHUNK_SIZE)


def prepare_segments_dir(output_parent: Path) -> Path:
    segments_dir = output_parent / SEGMENTS_DIR_NAME
    marker = segments_dir / SEGMENTS_MARKER_NAME

    if segments_dir.exists():
        if marker.exists():
            shutil.rmtree(segments_dir)
        else:
            raise DownloadError(
                f"Temporary directory already exists and was not created by this "
                f"script: {segments_dir}"
            )

    segments_dir.mkdir(parents=True, exist_ok=False)
    marker.write_text("temporary download folder\n", encoding="utf-8")
    return segments_dir


def cleanup_segments_dir(segments_dir: Path) -> None:
    marker = segments_dir / SEGMENTS_MARKER_NAME

    if segments_dir.exists() and marker.exists():
        try:
            shutil.rmtree(segments_dir)
        except OSError as exc:
            print(
                f"Warning: could not remove temporary segments folder "
                f"{segments_dir}: {exc}",
                file=sys.stderr,
            )


def resolve_ffmpeg_binary() -> str:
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
            return str(candidate)

    path_binary = shutil.which("ffmpeg")
    if path_binary:
        return path_binary

    raise DownloadError(
        "ffmpeg was not found. Install ffmpeg from the web app or ensure it is "
        "available on PATH."
    )


def run_ffmpeg(input_ts: Path, output_mp4: Path) -> None:
    ffmpeg_binary = resolve_ffmpeg_binary()
    command = [
        ffmpeg_binary,
        "-y",
        "-i",
        str(input_ts),
        "-c",
        "copy",
        str(output_mp4),
    ]

    print(f"Running ffmpeg remux with: {ffmpeg_binary}")
    try:
        subprocess.run(command, check=True)
    except FileNotFoundError as exc:
        raise DownloadError(
            "ffmpeg was not found. Install ffmpeg and ensure it is available on PATH."
        ) from exc
    except subprocess.CalledProcessError as exc:
        raise DownloadError(f"ffmpeg failed with exit code {exc.returncode}.") from exc


def temporary_ts_path(final_output: Path) -> Path:
    final_output = final_output.resolve()
    candidate = final_output.with_suffix(".ts")

    if candidate == final_output:
        candidate = final_output.with_name(f"{final_output.stem}.download.ts")

    return candidate


def hls_download(url: str, output: Path, use_ffmpeg: bool) -> None:
    print(f"Fetching playlist: {url}")
    playlist_text = fetch_text(url)
    segment_urls = parse_playlist_segments(url, playlist_text)

    if not segment_urls:
        raise DownloadError("No .ts segments were found in the playlist.")

    output_parent = output.resolve().parent
    output_parent.mkdir(parents=True, exist_ok=True)

    segments_dir = prepare_segments_dir(output_parent)

    try:
        print(f"Found {len(segment_urls)} segment(s).")
        print(f"Saving temporary segments to: {segments_dir}")

        segment_paths = []

        for index, segment_url in enumerate(segment_urls, start=1):
            segment_path = segments_dir / f"segment_{index:08d}.ts"
            label = f"segment {index}/{len(segment_urls)}"
            download_file(segment_url, segment_path, label=label)
            segment_paths.append(segment_path)
            time.sleep(SEGMENT_DELAY_SECONDS)

        ts_output = temporary_ts_path(output) if use_ffmpeg else output

        print(f"Merging into: {ts_output}")
        merge_segments(segment_paths, ts_output)

        if use_ffmpeg:
            print(f"Remuxing into: {output}")
            run_ffmpeg(ts_output, output)

    finally:
        cleanup_segments_dir(segments_dir)
        print("Temporary segments folder cleaned up.")


def direct_download(url: str, output: Path, use_ffmpeg: bool) -> None:
    if not use_ffmpeg:
        print(f"Downloading direct media file: {url}")
        download_file(url, output, label=output.name)
        return

    ts_output = temporary_ts_path(output)
    print(f"Downloading direct media file to temporary TS: {url}")
    download_file(url, ts_output, label=ts_output.name)
    print(f"Remuxing into: {output}")
    run_ffmpeg(ts_output, output)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download a direct .ts media file or an HLS .m3u8 playlist."
    )
    parser.add_argument("url", help="URL of a direct media file or .m3u8 playlist")
    parser.add_argument("output", help="Path to the final output file")
    parser.add_argument(
        "--ffmpeg",
        action="store_true",
        help="Remux downloaded .ts output to MP4 using ffmpeg",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    url = args.url
    output = Path(args.output)

    try:
        if args.ffmpeg and output.suffix.lower() != ".mp4":
            print(
                "Warning: --ffmpeg remuxes to MP4, but the output path does not end "
                "with .mp4.",
                file=sys.stderr,
            )

        if is_m3u8_url(url):
            hls_download(url, output, args.ffmpeg)
        else:
            direct_download(url, output, args.ffmpeg)

        print(f"Done: {output}")
        return 0

    except KeyboardInterrupt:
        print("\nAborted by user.", file=sys.stderr)
        return 130
    except DownloadError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

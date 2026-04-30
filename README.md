# HLS Downloader

A small local web app for downloading directly accessible HLS `.m3u8` playlists and `.ts` media files. It includes a Python backend, an animated HTML front page, progress logs, sibling-playlist detection for numbered segment URLs, and optional FFmpeg remuxing to MP4.

Use it only with media URLs you are allowed to access. It does not decrypt DRM streams or bypass access controls.

## Features

- Paste a `.m3u8` playlist URL or a direct `.ts` URL.
- Paste a numbered segment URL like `360p398.ts` and let the app try to find a sibling playlist like `360p.m3u8`.
- Download segments sequentially and merge them into one `.ts` file.
- Optional MP4 remux using FFmpeg.
- Local animated browser UI with live progress and logs.
- Standard-library Python backend.

## Requirements

- Python 3.8+
- FFmpeg is optional. It is only needed when using the MP4 remux option.

No Python package install is needed:

```powershell
pip install -r requirements.txt
```

The file exists only to show that there are no third-party Python dependencies.

## Run Locally

On Windows, double-click or run:

```powershell
run_windows.bat
```

Or run directly:

```powershell
python server.py
```

Then open:

```text
http://127.0.0.1:8000/
```

## Install FFmpeg

From the web app, use the **Install FFmpeg** button. It installs a portable FFmpeg build under:

```text
tools/ffmpeg/
```

This folder is ignored by Git so the large binary is not uploaded to GitHub.

You can also run:

```powershell
python install_ffmpeg.py
```

## Command Line Downloader

The original script still works by itself:

```powershell
python download_video.py "<URL>" "full_video.ts"
```

With FFmpeg remux:

```powershell
python download_video.py "<M3U8_URL>" "full_video.mp4" --ffmpeg
```

## GitHub Upload Notes

This repo is ready to upload with Git. The `.gitignore` excludes:

- Downloaded videos
- Temporary segment folders
- Portable FFmpeg binaries
- Python cache files
- Logs and local runtime files

Recommended first commit:

```powershell
git init
git add .gitignore .gitattributes .vercelignore README.md requirements.txt run_windows.bat vercel.json app.py download_video.py install_ffmpeg.py server.py index.html
git commit -m "Initial HLS downloader app"
```


## Vercel Build Fix

Vercel requires a Python entrypoint named `app` or `handler`. This repo includes `app.py`, which exposes `handler` from the local backend so Vercel can build the project.

The Vercel config is intentionally minimal: it routes requests to `app.py` and leaves large files excluded through `.vercelignore`. Vercel can host the front page and lightweight routes, but long video downloads and local file storage are still better run locally with `python server.py`.
## Deployment Note

This is designed as a local desktop web app. Long video downloads and local file storage do not fit most serverless hosts. For a public hosted app, use a normal server or VPS with persistent storage and clear authorization rules for the media being downloaded.



# Contributing to HLS-Downloader

Thanks for helping improve HLS-Downloader.

## Before you start

- This project is for HLS streams you own or are allowed to download. Changes that bypass DRM, paywalls, or other access controls are out of scope.
- For larger changes, open an issue first so the approach can be discussed before you write code.

## Local setup

Requirements:

- Node.js 18 or newer
- `ffmpeg` on your `PATH` for local runs (the Docker image already includes it)

```bash
npm install
cp .env.example .env
npm run dev
```

The web UI runs at <http://localhost:3000> by default.

## Making a change

1. Create a branch with a descriptive name, for example `fix/segment-retry` or `docs/readme-setup`.
2. Keep each pull request focused on one change.
3. Do not commit `.env`, downloaded media, or files under `downloads/`.
4. If you add or change an environment variable, update `.env.example` and the README table in the same pull request.

## Checks before opening a pull request

```bash
npm run build
```

Also test the flow you changed end to end with a stream you are allowed to download, and note in the pull request what you tested.

## Reporting bugs

Include the playlist type (master or media), whether the stream was live or VOD, the relevant server log lines, and whether you ran the app locally or in Docker. Please do not post private stream URLs or tokens.

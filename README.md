# YouTube to MP3 Ringtone Downloader

A minimal web application that accepts an authorized YouTube video URL, lets users preview the audio on a visual waveform timeline, select up to a 60-second segment, preview that selection, and download it as a 192 kbps MP3 ringtone using the original video title as the filename.

Only use this tool for videos you own or have permission to download, in compliance with YouTube's terms and applicable copyright law.

## Architecture

- **Frontend (`frontend/`)**: Static HTML/CSS/JS deployed on **Vercel** (`vercel.json` + `scripts/build-vercel.mjs`).
- **Backend (`backend/`)**: **FastAPI** + `yt-dlp` + `ffmpeg` packaged with `Dockerfile` (and `render.yaml`) for a remote container host (such as Render, Railway, or Fly.io).

### Why a Separate Backend Instead of Vercel Serverless Functions?

Vercel Serverless Functions have strict bundle size limits (250 MB), short execution timeouts on the Hobby tier, and no persistent background process for `ffmpeg` + `yt-dlp` processing. Hosting the static frontend on Vercel and the `ffmpeg` + `yt-dlp` FastAPI backend in a Docker container on a dedicated backend host keeps the frontend fast on mobile while allowing reliable audio processing even when your personal computer is turned off.

### Free-Tier Limits & Potential Costs

- **Vercel (Hobby - Free)**: Free static hosting and global CDN for non-commercial personal/family use (100 GB bandwidth/month).
- **Render (Free Web Service via `render.yaml`)**:
  - **512 MB RAM / shared CPU**: `MAX_SOURCE_SECONDS` defaults to `1800` (30 minutes) to avoid memory/timeout issues on long videos.
  - **Sleep after inactivity**: Free Render web services spin down after ~15 minutes with no traffic, so the first request after idle takes ~30–50 seconds to wake up. Upgrading to Render Starter (~USD 7/month) removes sleep spin-down.
  - **750 free instance hours/month**: Sufficient for one always-available personal service.
- **Railway**: Trial/free credits are limited, after which usage-based plans typically start around USD 5/month (no sleep spin-down).

## Online Deployment Instructions

### Step 1: Deploy the Remote Backend (Render or Railway)

1. Push this repository to GitHub.
2. **On Render**:
   - Create a new **Blueprint** or **Web Service** connected to your repository (`render.yaml` configures Docker automatically).
   - Set environment variables:
     - `ALLOWED_ORIGINS`: Leave as `*` initially, then restrict to your Vercel URL (e.g., `https://your-app.vercel.app`) once Step 2 finishes.
     - `MAX_SOURCE_SECONDS`: `1800`
     - `JOB_TTL_SECONDS`: `600`
   - Wait for deploy and verify `https://your-backend.onrender.com/api/health` returns `{"status":"ok"}`.
3. **Or on Railway / Fly.io / any Docker host**:
   - Deploy using the included `Dockerfile`.
   - Configure `ALLOWED_ORIGINS`, `MAX_SOURCE_SECONDS=1800`, and `JOB_TTL_SECONDS=600`.

### Step 2: Deploy the Frontend on Vercel

1. Import the same GitHub repository in **Vercel** (`vercel.json` is detected automatically).
2. In **Project Settings -> Environment Variables**, add:
   - `BACKEND_URL` = `https://your-backend.onrender.com` (no trailing slash)
3. Deploy. Vercel runs `node scripts/build-vercel.mjs` to inject `BACKEND_URL` into `frontend/config.js` and publishes `frontend/`.
4. Copy your Vercel URL (e.g., `https://your-app.vercel.app`) and set `ALLOWED_ORIGINS=https://your-app.vercel.app` in your backend host's environment variables.

## Local Windows Usage

1. Ensure Python 3.10+ and FFmpeg (`winget install Gyan.FFmpeg`) are installed.
2. Install dependencies:
   ```powershell
   python -m pip install -r requirements.txt
   ```
3. Run `start.bat` (or `python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000`) and open `http://127.0.0.1:8000`.
4. Press `Ctrl+C` in the terminal to stop.

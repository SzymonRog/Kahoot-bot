# Deploying the bot

The bot is a single long-running process. It uses Telegram **long-polling**, so
it needs **no public URL, no webhook, no open inbound port** — anything that can
keep a Docker container or Python process alive works. The dashboard doubles as
the HTTP endpoint that web-service platforms health-check / keep-alive ping
(`GET /state` returns cheap JSON).

What the runtime needs:

| Requirement | Why |
|---|---|
| Python 3.12+ | the code |
| Node.js on PATH | private-quiz token decoding (`kahoot/session.py`) |
| Playwright Chromium | `PLAYER_MODE=browser` (result screenshots) |
| ~1 GB RAM | headless Chromium; ~256 MB is enough with `PLAYER_MODE=websocket` |

Everything is baked into the provided `Dockerfile` (the Playwright base image
ships Chromium + Node.js).

```bash
docker build -t kahoot-bot .
docker run --env-file .env -e DASHBOARD_HOST=0.0.0.0 -p 8080:8080 kahoot-bot
```

> **Note on settings persistence:** the Telegram settings commands
> (`/username`, `/autosubmit`, …) persist to `.env`. Containers have no `.env`
> file (it's ignored), so changes apply in-memory only and reset on restart.
> Set durable values as platform environment variables instead.

---

## Free hosting options, ranked

### 1. Oracle Cloud "Always Free" VM — best if you want browser mode ⭐

Truly free forever (no card charge, no sleeping): up to 4 ARM cores / 24 GB
RAM. Plenty for headless Chromium. It's a plain Ubuntu VM, so no platform
quirks.

1. Sign up at [oracle.com/cloud/free](https://www.oracle.com/cloud/free/),
   create an **Ampere A1** instance (Ubuntu 24.04).
2. SSH in, install Docker: `curl -fsSL https://get.docker.com | sh`
3. Clone the repo, create `.env` from `.env.example` (here a real `.env` works,
   so Telegram settings commands persist too — mount it):
   ```bash
   docker build -t kahoot-bot .
   docker run -d --restart unless-stopped --name kahoot \
     -v $(pwd)/.env:/app/.env kahoot-bot
   ```

Downside: sign-up is fussy (card verification, capacity in some regions).

### 2. Hugging Face Spaces (Docker, free CPU) — easiest free Docker host

Free CPU Spaces give 2 vCPU / 16 GB RAM — browser mode works. A Space sleeps
after ~48 h without HTTP traffic, so point a free pinger at it.

1. Create a **Docker** Space (visibility: private), push this repo to it.
2. Add to the top of the Space's `README.md` front-matter: `app_port: 8080`.
3. Set `TELEGRAM_TOKEN`, `OPENROUTER_API_KEY` (and friends) as **Secrets** in
   Space settings.
4. Keep-alive: free monitor (e.g. [uptimerobot.com](https://uptimerobot.com) or
   [cron-job.org](https://cron-job.org)) hitting
   `https://<you>-<space>.hf.space/state` every ~30 min.

### 3. Render (free web service)

`render.yaml` is included — "New → Blueprint", point at the repo, fill in the
secrets. Two free-tier caveats:

- **512 MB RAM** → Chromium won't fit; the blueprint pins
  `PLAYER_MODE=websocket` (answers still work, no result screenshot).
- Spins down after 15 min without traffic → same keep-alive ping trick on
  `https://<app>.onrender.com/state`.

### 4. Koyeb (free instance)

One free service (512 MB). Same story as Render: `PLAYER_MODE=websocket`,
scale-to-zero on idle, keep-alive ping. Deploy with "Docker → GitHub repo".

### Not actually free (skip)

- **Fly.io** — no free tier for new accounts anymore (pay-as-you-go).
- **Railway** — one-time trial credit, then paid.
- **GitHub Actions / Codespaces** — not meant for always-on processes; jobs get
  killed after a few hours.

### 0. A spare machine / Raspberry Pi

If you have anything that's always on at home, that beats all of the above:
real `.env` persistence, no sleeping, no RAM limits. `docker run --restart
unless-stopped` or a systemd unit around `python bot.py`.

---

## Platform environment variables (minimum)

```
TELEGRAM_TOKEN=...        # required
OPENROUTER_API_KEY=...    # required
TELEGRAM_CHAT_ID=...      # recommended — locks the bot to your chat
DASHBOARD_HOST=0.0.0.0    # required on web-service platforms (set in Dockerfile)
PLAYER_MODE=websocket     # only on 512 MB tiers (Render/Koyeb)
```

`PORT` (injected automatically by Render/Spaces/Koyeb) is picked up for the
dashboard port — no config needed.

# Running Tubes on a server

A Linux or macOS machine with a large disk and a residential connection (fetching needs both; on Windows the app serves cached copies but cannot fetch). The steps below use systemd user units and Caddy; adapt the paths.

## 1. Install

```bash
git clone https://github.com/jburnhams/tubes && cd tubes
uv sync --locked --no-dev                  # .venv from uv.lock (uv: https://docs.astral.sh/uv/)
(cd web && npm ci && npm run build)        # the web app
uv run strata-db new-app tubes                    # its own role and schema in the shared Postgres (strata_python.db)
./tubes set cache_dir /srv/tubes/cache     # on the big disk
./tubes set cache_limit_gb 1000
```

Signed in to YouTube in a browser on the server (a Premium account has no ad waits before downloads), `./tubes set cookies_from_browser chrome+gnomekeyring` (yt-dlp's `--cookies-from-browser` value; the keyring part is needed where the desktop keyring encrypts cookies, and it must be unlocked, as with autologin).

yt-dlp and ffmpeg must be on the service's `PATH` or set with `./tubes set ytdlp /full/path` (and `ffmpeg`). Keep yt-dlp current (`yt-dlp -U`, or the package manager's update): YouTube changes break old versions within weeks.

## 2. Credentials

The library comes from the YouTube Data API v3: a key from a Google Cloud project with that API enabled (10,000 units a day by default; a sync of an up-to-date channel costs about 2). If the key is restricted to HTTP referrers, `YOUTUBE_API_REFERER` is sent as the Referer header. Google offers no call that says how much of the quota is left, so Tubes counts each call it makes (Admin > YouTube quota, `./tubes quota`); if the key's quota is not 10,000, set `YOUTUBE_API_QUOTA`. Put them in a file only the service user can read, never in the repo or the settings file:

```
# ~/.config/<somewhere>/env  (chmod 600)
YOUTUBE_API_KEY=...
YOUTUBE_API_REFERER=https://<an allowed site>/    # only for a referrer-restricted key
YOUTUBE_API_QUOTA=10000                           # only if Google granted the key a different daily quota
```

The database is opt-in: `strata_python.db` refuses a real Postgres unless the process has `STRATA_DB_LIVE=1`, and needs the shared database's name in `STRATA_DB_DATABASE` (or a full `TUBES_DATABASE_URL`). Put both in the service's environment (a drop-in, or the env file), for `tubes.service` and `tubes-sync.service` alike; without them the server and the CLI refuse to open the database (they fail rather than serve an empty library). A hand-run CLI against the real database needs the same two variables.

Moving over from the storage service needed no import: the tables already held the library copied from it, so the first `./tubes sync` on the new code read each channel back to its first upload (about one quota unit per 50 videos) and added what was missing. Nothing reads storage's D1 any more, so no Cloudflare credentials are needed.

## 3. Service and timer

`~/.config/systemd/user/tubes.service`:

```ini
[Unit]
Description=Tubes video server
After=network-online.target postgresql.service

[Service]
WorkingDirectory=%h/src/tubes
EnvironmentFile=%h/.config/<somewhere>/env
# `--locked` refuses to start if uv.lock and pyproject.toml disagree, instead of silently changing the environment. systemd does not
# search ~/.local/bin, so give uv's full path (`command -v uv` shows it) or put its folder on the unit's PATH.
ExecStart=%h/.local/bin/uv run --locked --no-dev tubes serve --host 127.0.0.1 --port 8367
# uv run exits 143 when systemd stops it with SIGTERM (the app itself dies of the signal, which systemd counts as clean): a planned stop is not a failure.
SuccessExitStatus=143
Restart=on-failure

[Install]
WantedBy=default.target
```

`tubes-sync.service` (`Type=oneshot`, same `WorkingDirectory` and `EnvironmentFile`, `ExecStart=/bin/sh -c './tubes sync; ./tubes related; ./tubes embed; ./tubes evict'`; `./tubes` is `uv run tubes`, so uv must be on the unit's `PATH`) and `tubes-sync.timer` (`OnCalendar=*-*-* 00/4:00:00`, `Persistent=true`). Then `systemctl --user daemon-reload && systemctl --user enable --now tubes.service tubes-sync.timer`, and `loginctl enable-linger` so they run without a login.

## 4. Reverse proxy

The app works at the root or at a subpath (it writes a relative `<base>` into every page). With Caddy, behind whatever authentication the machine already uses:

```
handle_path /tubes/* {
	reverse_proxy 127.0.0.1:8367
}
```

## 5. Check

`./tubes doctor` (tools, database, the YouTube key, when the library was last synced), then System in the app: every line should say Found, Can fetch, Set and Answering.

## 6. Suggestions from a watch history (optional)

Export "YouTube and YouTube Music" from Google Takeout (history as JSON if offered) for each account, then import each history under its own name, on the server or from Admin > Suggestions:

```
./tubes history import "<takeout>/YouTube and YouTube Music/history/watch-history.json" --source <name>
./tubes history            # what is imported
./tubes history refresh    # regroup and ask YouTube about channels not looked up for 30 days
```

If another database already keeps the history (a table or view with the columns account, at, video_id, title, channel_id, channel_name), point Tubes at it instead and sync it with the library:

```
./tubes set history_url 'postgresql+psycopg:///<database>'
./tubes set history_table '<schema>.<table>'
./tubes history sync       # also worth adding to the sync timer: ./tubes sync; ./tubes history sync; ./tubes related; ./tubes embed; ./tubes evict
```

Similar videos (the Watch page) need a text embedding of each video: `./tubes embed` (strata-models' `text-embed` role, bge-m3; needs the service running) makes it for the videos that have none, newest first, and is the sync unit's step before `evict`; the first run over a library of 220,000 videos takes about 50 minutes through the queue (`--limit N` stops early; a second run carries on), and changing `similar.MODEL` means embedding again. The vectors are pgvector's `halfvec(1024)` (16-bit numbers: the table and index are 1.4 GB, not 2.9; the same top 10, checked on 500 videos) with an HNSW index (the extension is in `public`, as for the other apps; CI's Postgres image is `pgvector/pgvector`). The migrations that moved them there (`9b3d5f7a1c24`, then `c4e8a1b3d5f7` to halfvec) build the index, which takes minutes for 200,000 rows: run it by hand before restarting the service (`STRATA_DB_LIVE=1 STRATA_DB_DATABASE=omarchy uv run python -c 'from tubes import db; db.engine()'`).

Related channels add to the list: `./tubes related` asks YouTube which channels the followed ones and the history's 100 most watched point at (what their watch pages list next, read signed out from three videos each, and the channels each features itself, one quota unit), 40 channels a run and each again after a week, then looks up the new ones' details. Run it from the sync timer, as above; `./tubes related --all -v` asks about every one now (about a second a page). If YouTube changes its watch page so nothing can be read, the run exits 1 and says so per channel, and what was found before is kept.

A Takeout from a second account (a brand account included) is made after switching to it in Takeout; import it under another name. The import asks YouTube about every channel watched at least twice, 50 per quota unit.


## Logs

`journalctl --user -u tubes.service` has a line for each failed fetch (`tubes: fetching <id> failed: <reason>`); the yt-dlp and ffmpeg output of the last failed fetch of each video is in `failed-fetches/<id>.log` in the data folder (the copy itself is deleted).

## Oak National Academy

Put `OAK_API_KEY=...` (a free key, requested from https://open-api.thenational.academy/docs) in the server's environment, such as an `EnvironmentFile` of its systemd unit, then follow a subject in a year: `tubes add oak:maths-primary-year-1`. Tubes makes at most 750 requests of Oak an hour, so a large follow takes several runs: `tubes fetch oak` carries on any programme not all here, then fetches and pins every lesson; run it hourly.

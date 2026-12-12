# Chaturbate plugin for Streamlink

A single-file [Streamlink](https://streamlink.github.io/) plugin (`chaturbate.py`) that plays and records public
Chaturbate rooms.

```
streamlink https://chaturbate.com/<room> best
```

## Why this plugin

Since 11/12 December 2026 the Chaturbate CDN (`*.live.mmcdn.com`) rejects many clients. Measured on 2026-12-12:

- HTTP/1.1 gets `403` for the master playlist, the chunklists and the segments, with or without a user agent.
- HTTP/2 without a `User-Agent` header gets `200`.
- Whether a given user agent passes depended on the client and changed during the day. The CDN rules changed
  several times within one day, so the plugin may stop working again.

Streamlink's HTTP client (requests) only speaks HTTP/1.1. The plugin therefore mounts a transport adapter on the
Streamlink session: requests to hosts ending in `.mmcdn.com` go over HTTP/2 without a user agent, everything else
(the room status call to `chaturbate.com`) goes through Streamlink's normal adapter.

## How it works

1. `POST https://chaturbate.com/get_edge_hls_url_ajax/` with the room name, anonymous, over Streamlink's normal
   connection. If the room is not public, the plugin logs the room status and returns no streams.
2. The plugin reads the master playlist once (the token in its URL is valid for a single request) and hands the
   variants to Streamlink's HLS stream.
3. Chunklists and segments are fetched through the HTTP/2 backend.

### HTTP/2 backend

The plugin picks the backend once per Streamlink session and logs it at `info` level as `HTTP/2 via curl` or `HTTP/2 via WinHTTP`:

1. **curl** on the `PATH`, if `curl -V` lists `HTTP2`. This is the normal path on Linux (including WSL) and macOS.
   curl is called with `--http2 -A ""`, so no user agent is sent.
2. **WinHTTP** on Windows, if no curl with HTTP/2 was found. WinHTTP is part of Windows and is called through
   Python's `ctypes`; the session is opened without an agent string, so it sends no user agent. The `curl.exe`
   that ships with Windows has no HTTP/2 support, so on a stock Windows this backend is used. If WinHTTP does
   not accept its HTTP/2 option, the backend is not used (it would fall back to HTTP/1.1).
3. Otherwise the plugin stops with `Needs curl with HTTP/2 support on the PATH` (on Windows followed by
   `or WinHTTP with HTTP/2 support`). The reason is in the debug log (`--loglevel debug`).

If curl exits with an error (for example a timeout) or WinHTTP reports an error, Streamlink gets status `502` and
no data, so an incomplete segment is not written.

Note: on Windows a curl with HTTP/2 on the `PATH` takes precedence over WinHTTP. That combination has not been
tested.

No extra Python packages are needed; the plugin only uses the Python standard library plus what Streamlink already
ships (requests).

## Installation

Copy `chaturbate.py` into Streamlink's sideload directory (paths from the Streamlink documentation):

| System | Directory |
|---|---|
| Windows | `%APPDATA%\streamlink\plugins` |
| Linux, BSD, WSL | `${XDG_DATA_HOME:-$HOME/.local/share}/streamlink/plugins` |
| macOS | `$HOME/Library/Application Support/streamlink/plugins` |

Or load it from any directory:

```
streamlink --plugin-dir <directory-with-chaturbate.py> https://chaturbate.com/<room> best
```

A sideloaded plugin takes precedence over a built-in plugin with the same name. Streamlink 8.6.3 has no built-in
Chaturbate plugin. To make sure no other plugin from the default directory is loaded (for example an older
`chaturbate.py`), combine `--plugin-dir` with `--no-plugin-sideloading` (available since Streamlink 7.5.0).

### ffmpeg

Chaturbate delivers video and audio as separate HLS renditions. Streamlink needs ffmpeg to mux them. Without
ffmpeg Streamlink only offers video-only streams (seen on macOS: `1080p31`, video only).

- Windows: the Streamlink installer includes ffmpeg.
- Debian: the `streamlink` package recommends `ffmpeg`.
- macOS (Homebrew): `streamlink` does not depend on `ffmpeg`; install it separately. When Streamlink is started
  over SSH without a login shell, `/opt/homebrew/bin` may be missing from the `PATH`, and Streamlink does not find
  ffmpeg.

## Tested

2026-12-12 with commit `2ba8680`, each a 20-second recording at 1080p with video and audio. The review fixes in
commit `92a662a` were tested again on Windows only (WinHTTP, Streamlink 8.6.3, 20 s 1080p with video and audio);
the curl path has not been run with them yet.

| System | Streamlink | HTTP/2 backend |
|---|---|---|
| Windows | 8.6.3 | WinHTTP (playback in MPC-HC also checked) |
| WSL, Debian 13 | 7.3.0 | curl 8.14.1 (OpenSSL 3.5) |
| macOS, Homebrew | 8.6.3 | `/usr/bin/curl` 8.7.1, ffmpeg on the `PATH` |

## Known limitations

- No login. Only rooms whose status is `public` give streams; for any other status the plugin logs it and
  returns no streams.
- Only URLs of the form `https://chaturbate.com/<room>` (with or without `www.`) are matched.
- For CDN requests, Streamlink's HTTP options do not apply: custom headers, `--http-proxy` and TLS verification
  settings are ignored. curl uses its own environment (for example `https_proxy`), WinHTTP the system proxy
  settings. Only the timeouts (`--http-timeout`, `--stream-segment-timeout`) are passed on; with curl the
  timeout limits the whole transfer.
- Each CDN response is read completely into memory before it is passed on. With curl, one process is started per
  request.
- The chunklists are LL-HLS. Streamlink plays the full segments; partial segments (`EXT-X-PART`) are not used.
- Not tested: `--player-passthrough` and `--player-external-http` natively on Windows (`--player-external-http`
  was only tested from WSL with MPC-HC on Windows), and curl with HTTP/2 on Windows.
- The CDN behaviour is not documented and has changed several times; the plugin may break without notice.

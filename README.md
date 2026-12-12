# Chaturbate plugin for Streamlink

A small [Streamlink](https://streamlink.github.io/) plugin for watching and recording public Chaturbate rooms.
It's a single file, `chaturbate.py`, and needs nothing beyond Streamlink itself.

```
streamlink https://chaturbate.com/<room> best
```

## Why?

In December 2026 Chaturbate's video CDN started rejecting many clients with `403 Forbidden`. Plain HTTP/1.1 is
always refused, but HTTP/2 without a user agent still gets through. Streamlink can only do HTTP/1.1, so it stopped
working.

This plugin works around that: everything that goes to the video CDN is fetched over HTTP/2 instead, everything
else goes through Streamlink as usual. Chaturbate has changed these rules several times already, so expect the
plugin to break again at some point.

## How it works

The plugin asks Chaturbate for the room's stream URL. If the room is online and public, it fetches the playlists
and video segments over HTTP/2 and hands them to Streamlink.

For HTTP/2 it uses whatever is available:

- **curl**, if it supports HTTP/2. That's usually the case on Linux, WSL and macOS.
- **WinHTTP** on Windows. It's built into Windows, so there's nothing to install. (The `curl.exe` that comes with
  Windows can't do HTTP/2.)

With `--loglevel info` (the default) you'll see a line like `HTTP/2 via WinHTTP` telling you which one is used.
If neither works, the plugin stops with an error; `--loglevel debug` shows why.

## Installation

Copy `chaturbate.py` into Streamlink's plugin folder:

| System | Folder |
|---|---|
| Windows | `%APPDATA%\streamlink\plugins` |
| Linux, WSL | `~/.local/share/streamlink/plugins` |
| macOS | `~/Library/Application Support/streamlink/plugins` |

Or keep it anywhere you like and point Streamlink to it:

```
streamlink --plugin-dir <folder> https://chaturbate.com/<room> best
```

If you have an older Chaturbate plugin lying around in the plugin folder, add `--no-plugin-sideloading` so only the
one from `--plugin-dir` is loaded.

### ffmpeg

Chaturbate sends video and audio separately, and Streamlink needs ffmpeg to put them together. Without it you only
get video, no sound.

- **Windows:** the Streamlink installer already includes ffmpeg.
- **Debian:** the Streamlink package pulls in ffmpeg by default.
- **macOS (Homebrew):** install it yourself with `brew install ffmpeg`. If you run Streamlink over SSH, make sure
  `/opt/homebrew/bin` is in your `PATH`, otherwise Streamlink won't find it.

## Tested with

- Windows 11, Streamlink 8.6.3 (WinHTTP), recording and playback in MPC-HC
- WSL with Debian 13, Streamlink 7.3.0 (curl)
- macOS, Streamlink 8.6.3 from Homebrew (curl)

## Limitations

- Only `chaturbate.com/<room>` links are recognized.
- Streamlink's proxy, header and certificate options don't apply to the video downloads. curl uses its own proxy
  settings (e.g. `https_proxy`), WinHTTP the Windows proxy settings.
- The stream is low-latency HLS, but Streamlink only uses the full segments, not the low-latency parts.
- `--player-passthrough` has no effect. All Chaturbate streams come with separate audio, and Streamlink can't pass
  those through to the player, so it just plays them the normal way.
- Not tried yet: `--player-external-http` on Windows, and a separately installed curl on Windows.

"""Streamlink plugin for Chaturbate.

The CDN (*.mmcdn.com) only serves HTTP/2 or HTTP/3 clients without a user agent; HTTP/1.1 gets 403
for playlists and segments. Streamlink's HTTP client (requests) only speaks HTTP/1.1, so this plugin
mounts a transport adapter that fetches *.mmcdn.com URLs over HTTP/2. Everything else goes through
Streamlink's normal adapter.

HTTP/2 backend, picked once at start:
  1. curl with HTTP/2 support on the PATH (macOS, most Linux distributions)
  2. on Windows: WinHTTP, part of Windows (the curl that ships with Windows has no HTTP/2)

Usage: streamlink https://chaturbate.com/<room> best
"""
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

from requests import Response
from requests.adapters import BaseAdapter
from requests.structures import CaseInsensitiveDict

from streamlink.exceptions import PluginError
from streamlink.plugin import Plugin, pluginmatcher
from streamlink.stream.hls import HLSStream

log = logging.getLogger(__name__)

API_HLS = "https://chaturbate.com/get_edge_hls_url_ajax/"
CDN_SUFFIX = ".mmcdn.com"


def _parse_head(text):
    """Status code and headers from a raw header block (the last one, if there are several)."""
    blocks = [b for b in text.replace("\r\n", "\n").split("\n\n") if b.strip()]
    lines = blocks[-1].split("\n") if blocks else []
    m = re.match(r"HTTP/\S+\s+(\d+)", lines[0]) if lines else None
    headers = CaseInsensitiveDict()
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip()] = v.strip()
    return (int(m.group(1)) if m else 0), headers


class CurlFetcher:
    """HTTP/2 over curl, without a user agent."""
    name = "curl"

    def __init__(self, curl):
        self.curl = curl

    @classmethod
    def find(cls):
        curl = shutil.which("curl")
        if not curl:
            return None
        try:
            info = subprocess.run([curl, "-V"], capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        return cls(curl) if "HTTP2" in info else None

    def fetch(self, method, url, timeout):
        fd_h, head_path = tempfile.mkstemp(prefix="cb-h-")
        fd_b, body_path = tempfile.mkstemp(prefix="cb-b-")
        os.close(fd_h)
        os.close(fd_b)
        try:
            cmd = [self.curl, "-s", "--http2", "-A", "", "-D", head_path, "-o", body_path,
                   "--max-time", str(int(timeout))]
            if method == "HEAD":
                cmd.append("-I")
            subprocess.run(cmd + [url], capture_output=True, timeout=timeout + 5)
            with open(head_path, "rb") as f:
                code, headers = _parse_head(f.read().decode("iso-8859-1"))
            with open(body_path, "rb") as f:
                return code, headers, f.read()
        finally:
            os.remove(head_path)
            os.remove(body_path)


class WinHttpFetcher:
    """HTTP/2 over WinHTTP (part of Windows), without a user agent."""
    name = "WinHTTP"
    _ENABLE_HTTP_PROTOCOL, _FLAG_HTTP2, _SECURE = 133, 1, 0x00800000
    _Q_STATUS, _Q_NUMBER, _Q_RAW = 19, 0x20000000, 22

    def __init__(self):
        import ctypes
        from ctypes import wintypes as wt
        self.ct, self.wt = ctypes, wt
        w = self.w = ctypes.WinDLL("winhttp", use_last_error=True)
        H = ctypes.c_void_p
        for fn, res, args in (
            ("WinHttpOpen", H, [wt.LPCWSTR, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD]),
            ("WinHttpConnect", H, [H, wt.LPCWSTR, wt.WORD, wt.DWORD]),
            ("WinHttpOpenRequest", H, [H, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ctypes.c_void_p, wt.DWORD]),
            ("WinHttpSetOption", wt.BOOL, [H, wt.DWORD, ctypes.c_void_p, wt.DWORD]),
            ("WinHttpSetTimeouts", wt.BOOL, [H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]),
            ("WinHttpSendRequest", wt.BOOL, [H, wt.LPCWSTR, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.c_void_p]),
            ("WinHttpReceiveResponse", wt.BOOL, [H, ctypes.c_void_p]),
            ("WinHttpQueryHeaders", wt.BOOL, [H, wt.DWORD, wt.LPCWSTR, ctypes.c_void_p,
                                              ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)]),
            ("WinHttpQueryDataAvailable", wt.BOOL, [H, ctypes.POINTER(wt.DWORD)]),
            ("WinHttpReadData", wt.BOOL, [H, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD)]),
            ("WinHttpCloseHandle", wt.BOOL, [H]),
        ):
            getattr(w, fn).restype = res
            getattr(w, fn).argtypes = args
        # No agent string: WinHTTP then sends no User-Agent header. 4 = automatic proxy settings.
        self.session = w.WinHttpOpen(None, 4, None, None, 0)
        if not self.session:
            raise OSError(f"WinHttpOpen failed ({ctypes.get_last_error()})")
        flag = wt.DWORD(self._FLAG_HTTP2)
        w.WinHttpSetOption(self.session, self._ENABLE_HTTP_PROTOCOL, ctypes.byref(flag), ctypes.sizeof(flag))

    @classmethod
    def find(cls):
        if sys.platform != "win32":
            return None
        try:
            return cls()
        except OSError:
            return None

    def fetch(self, method, url, timeout):
        ct, wt, w = self.ct, self.wt, self.w
        p = urlsplit(url)
        path = p.path + ("?" + p.query if p.query else "")
        conn = w.WinHttpConnect(self.session, p.hostname, p.port or 443, 0)
        req = w.WinHttpOpenRequest(conn, method, path, None, None, None, self._SECURE) if conn else None
        try:
            if not req:
                return 0, CaseInsensitiveDict(), b""
            ms = int(timeout * 1000)
            w.WinHttpSetTimeouts(req, ms, ms, ms, ms)
            if not w.WinHttpSendRequest(req, None, 0, None, 0, 0, None) or not w.WinHttpReceiveResponse(req, None):
                log.debug(f"WinHTTP error {ct.get_last_error()} for {p.path}")
                return 0, CaseInsensitiveDict(), b""
            size = wt.DWORD(0)
            w.WinHttpQueryHeaders(req, self._Q_RAW, None, None, ct.byref(size), None)
            buf = ct.create_unicode_buffer(size.value // 2 + 1)
            w.WinHttpQueryHeaders(req, self._Q_RAW, None, buf, ct.byref(size), None)
            code, headers = _parse_head(buf.value)
            body = bytearray()
            while method != "HEAD":
                avail = wt.DWORD()
                if not w.WinHttpQueryDataAvailable(req, ct.byref(avail)) or not avail.value:
                    break
                chunk = ct.create_string_buffer(avail.value)
                read = wt.DWORD()
                if not w.WinHttpReadData(req, chunk, avail.value, ct.byref(read)):
                    break
                body += chunk.raw[:read.value]
            return code, headers, bytes(body)
        finally:
            for h in (req, conn):
                if h:
                    w.WinHttpCloseHandle(h)


class HTTP2Adapter(BaseAdapter):
    """Send CDN URLs through the HTTP/2 fetcher, everything else through Streamlink's adapter."""

    def __init__(self, fetcher, fallback):
        super().__init__()
        self.fetcher = fetcher
        self.fallback = fallback

    def send(self, request, stream=False, timeout=None, verify=True, cert=None, proxies=None):
        if not (urlsplit(request.url).hostname or "").endswith(CDN_SUFFIX):
            return self.fallback.send(request, stream=stream, timeout=timeout, verify=verify, cert=cert, proxies=proxies)
        if isinstance(timeout, tuple):
            timeout = sum(t for t in timeout if t)
        code, headers, body = self.fetcher.fetch(request.method, request.url, timeout or 20)
        res = Response()
        res.request = request
        res.url = request.url
        res.status_code = code or 502
        res.reason = "" if code else f"{self.fetcher.name} request failed"
        res.headers = headers
        res._content = body
        res._content_consumed = True
        return res

    def close(self):
        self.fallback.close()


@pluginmatcher(re.compile(r"https?://(?:www\.)?chaturbate\.com/(?P<room>[\w-]+)/?(?:[?#].*)?$"))
class Chaturbate(Plugin):
    def _get_streams(self):
        room = self.match.group("room")

        fetcher = CurlFetcher.find() or WinHttpFetcher.find()
        if not fetcher:
            raise PluginError("Needs curl with HTTP/2 support on the PATH")
        log.info(f"HTTP/2 via {fetcher.name}")

        res = self.session.http.post(API_HLS, data={"room_slug": room, "bandwidth": "high"},
                                     headers={"X-Requested-With": "XMLHttpRequest",
                                              "Referer": f"https://chaturbate.com/{room}/"})
        data = self.session.http.json(res)
        status = data.get("room_status", "")
        if status != "public" or not data.get("url"):
            log.info(f"Room not public (status: {status or 'unknown'})")
            return None

        http = self.session.http
        http.mount("https://", HTTP2Adapter(fetcher, http.get_adapter("https://")))
        # The token in this URL works for one request only: the master playlist is read once here
        return HLSStream.parse_variant_playlist(self.session, data["url"])


__plugin__ = Chaturbate

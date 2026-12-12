"""Streamlink plugin for Chaturbate.

The CDN (*.mmcdn.com) only serves HTTP/2 or HTTP/3 clients without a user agent; HTTP/1.1 gets 403
for playlists and segments. Streamlink's HTTP client (requests) only speaks HTTP/1.1, so this plugin
mounts a transport adapter that fetches *.mmcdn.com URLs with curl over HTTP/2. Everything else
goes through Streamlink's normal adapter.

Needs a curl with HTTP/2 support on the PATH (macOS and most Linux distributions have one;
the curl that ships with Windows does not).

Usage: streamlink https://chaturbate.com/<room> best
"""
import logging
import os
import re
import shutil
import subprocess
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


def _find_curl():
    """Return the path of a curl that supports HTTP/2, or None."""
    curl = shutil.which("curl")
    if not curl:
        return None
    try:
        info = subprocess.run([curl, "-V"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return curl if "HTTP2" in info else None


class CurlHTTP2Adapter(BaseAdapter):
    """Fetch CDN URLs with curl over HTTP/2 and without a user agent, pass the rest on."""

    def __init__(self, curl, fallback):
        super().__init__()
        self.curl = curl
        self.fallback = fallback

    def send(self, request, stream=False, timeout=None, verify=True, cert=None, proxies=None):
        host = urlsplit(request.url).hostname or ""
        if not host.endswith(CDN_SUFFIX):
            return self.fallback.send(request, stream=stream, timeout=timeout, verify=verify, cert=cert, proxies=proxies)

        if isinstance(timeout, tuple):
            timeout = sum(t for t in timeout if t)
        fd_h, head_path = tempfile.mkstemp(prefix="cb-h-")
        fd_b, body_path = tempfile.mkstemp(prefix="cb-b-")
        os.close(fd_h)
        os.close(fd_b)
        try:
            cmd = [self.curl, "-s", "--http2", "-A", "", "-D", head_path, "-o", body_path,
                   "--max-time", str(int(timeout or 20))]
            if request.method == "HEAD":
                cmd.append("-I")
            subprocess.run(cmd + [request.url], capture_output=True, timeout=(timeout or 20) + 5)
            with open(head_path, "rb") as f:
                head = f.read().decode("iso-8859-1")
            with open(body_path, "rb") as f:
                body = f.read()
        finally:
            os.remove(head_path)
            os.remove(body_path)

        res = Response()
        res.request = request
        res.url = request.url
        res.headers = CaseInsensitiveDict()
        # Use the last header block (curl writes one per response, redirects included)
        block = [b for b in head.replace("\r\n", "\n").split("\n\n") if b.strip()]
        lines = block[-1].split("\n") if block else []
        m = re.match(r"HTTP/\S+\s+(\d+)", lines[0]) if lines else None
        res.status_code = int(m.group(1)) if m else 502
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                res.headers[k.strip()] = v.strip()
        res.reason = "" if m else "curl failed"
        res._content = body
        res._content_consumed = True
        return res

    def close(self):
        self.fallback.close()


@pluginmatcher(re.compile(r"https?://(?:www\.)?chaturbate\.com/(?P<room>[\w-]+)/?(?:[?#].*)?$"))
class Chaturbate(Plugin):
    def _get_streams(self):
        room = self.match.group("room")

        curl = _find_curl()
        if not curl:
            raise PluginError("Needs curl with HTTP/2 support on the PATH")

        res = self.session.http.post(API_HLS, data={"room_slug": room, "bandwidth": "high"},
                                     headers={"X-Requested-With": "XMLHttpRequest",
                                              "Referer": f"https://chaturbate.com/{room}/"})
        data = self.session.http.json(res)
        status = data.get("room_status", "")
        if status != "public" or not data.get("url"):
            log.info(f"Room not public (status: {status or 'unknown'})")
            return None

        http = self.session.http
        http.mount("https://", CurlHTTP2Adapter(curl, http.get_adapter("https://")))
        # The token in this URL works for one request only: the master playlist is read once here
        return HLSStream.parse_variant_playlist(self.session, data["url"])


__plugin__ = Chaturbate

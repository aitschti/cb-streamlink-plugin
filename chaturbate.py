"""Streamlink plugin for Chaturbate.

The CDN only serves HTTP/2 or HTTP/3 clients without a browser user agent, Streamlink only speaks
HTTP/1.1. The plugin therefore starts chaturbate-proxy.py (same folder), which fetches over HTTP/2
with curl, and plays the stream through it.

Usage: streamlink https://chaturbate.com/<room> best
Option: --chaturbate-proxy-port (default 8091)
"""
import logging
import os
import re
import socket
import subprocess
import sys
import time

from streamlink.plugin import Plugin, pluginargument, pluginmatcher
from streamlink.stream.hls import HLSStream

log = logging.getLogger(__name__)

API_HLS = "https://chaturbate.com/get_edge_hls_url_ajax/"


@pluginmatcher(re.compile(r"https?://(?:www\.)?chaturbate\.com/(?P<room>[\w-]+)/?(?:[?#].*)?$"))
@pluginargument("proxy-port", type=int, default=8091, metavar="PORT",
                help="Port of the local proxy (default: 8091)")
class Chaturbate(Plugin):
    _proxy = None

    def _port_open(self, port):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(1)
            return s.connect_ex(("127.0.0.1", port)) == 0

    def _start_proxy(self, port):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chaturbate-proxy.py")
        if not os.path.exists(script):
            log.error(f"Proxy not found: {script}")
            return False
        log.info(f"Starting proxy on 127.0.0.1:{port}")
        # Streamlink's own Python: no extra packages needed, the proxy uses the standard library and curl
        self._proxy = subprocess.Popen([sys.executable or "python", script, "--port", str(port)],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(20):
            if self._port_open(port):
                return True
            time.sleep(0.25)
        log.error("Proxy did not start")
        return False

    def __del__(self):
        if self._proxy and self._proxy.poll() is None:
            log.info("Stopping proxy")
            self._proxy.terminate()
            try:
                self._proxy.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proxy.kill()

    def _get_streams(self):
        room = self.match.group("room")
        port = self.options.get("proxy-port")

        # Room status first, for a clear message. The URL itself is fetched again by the proxy,
        # because its token works only once.
        res = self.session.http.post(API_HLS, data={"room_slug": room, "bandwidth": "high"},
                                     headers={"X-Requested-With": "XMLHttpRequest",
                                              "Referer": f"https://chaturbate.com/{room}/"})
        status = self.session.http.json(res).get("room_status", "")
        if status != "public":
            log.info(f"Room not public (status: {status or 'unknown'})")
            return None

        if not self._port_open(port) and not self._start_proxy(port):
            return None
        return HLSStream.parse_variant_playlist(self.session, f"http://127.0.0.1:{port}/room/{room}/master.m3u8")


__plugin__ = Chaturbate

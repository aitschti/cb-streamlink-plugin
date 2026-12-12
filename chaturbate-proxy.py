"""Local HLS proxy for Chaturbate.

The CDN (live.mmcdn.com) only answers HTTP/2 or HTTP/3 requests without a browser user agent.
Streamlink can only do HTTP/1.1, so this proxy fetches everything with curl over HTTP/2 and
serves it to Streamlink over plain HTTP/1.1 on localhost.

Routes:
  /room/<room>/master.m3u8   resolve the room, fetch and rewrite the master playlist
  /<name>?url=<upstream>     fetch a playlist (rewritten) or a segment (passed through)

Needs a curl with HTTP/2 support on the PATH (or --curl). Standard library only otherwise.
Usage: python chaturbate-proxy.py [--host 127.0.0.1] [--port 8091] [--curl curl]
"""
import argparse
import json
import logging
import os
import re
import subprocess
import tempfile
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger('chaturbate-proxy')

API_HLS = 'https://chaturbate.com/get_edge_hls_url_ajax/'
CURL = 'curl'
TIMEOUT = 15
# Low-latency tags: Streamlink plays the full segments and does not need them
DROP_TAGS = ('#EXT-X-PART:', '#EXT-X-PART-INF', '#EXT-X-PRELOAD-HINT', '#EXT-X-RENDITION-REPORT',
             '#EXT-X-SERVER-CONTROL', '#EXT-X-SKIP')


def resolve_room(room):
    """Ask Chaturbate for the HLS URL of a room. Returns (status, url)."""
    data = urllib.parse.urlencode({'room_slug': room, 'bandwidth': 'high'}).encode()
    req = urllib.request.Request(API_HLS, data=data, headers={
        'X-Requested-With': 'XMLHttpRequest',
        'Referer': f'https://chaturbate.com/{room}/',
    })
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        info = json.load(resp)
    return info.get('room_status', ''), info.get('url', '')


def curl_get(url):
    """Fetch a URL over HTTP/2 without a user agent. Returns (status code, body bytes)."""
    fd, path = tempfile.mkstemp(prefix='cbproxy-')
    os.close(fd)
    try:
        res = subprocess.run([CURL, '-s', '--http2', '-A', '', '--max-time', str(TIMEOUT),
                              '-o', path, '-w', '%{http_code}', url],
                             capture_output=True, text=True)
        code = int(res.stdout.strip() or 0)
        with open(path, 'rb') as f:
            return code, f.read()
    finally:
        os.remove(path)


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _proxy_url(self, upstream):
        name = urllib.parse.quote(urllib.parse.urlsplit(upstream).path.rsplit('/', 1)[-1] or 'x')
        host, port = self.server.server_address[:2]
        return f'http://{host}:{port}/{name}?url=' + urllib.parse.quote(upstream, safe='')

    def _rewrite(self, text, base):
        out = []
        for line in text.splitlines():
            s = line.strip()
            if s.startswith(DROP_TAGS):
                continue
            if s.startswith('#') and 'URI="' in s:
                line = re.sub(r'URI="([^"]+)"',
                              lambda m: 'URI="%s"' % self._proxy_url(urllib.parse.urljoin(base, m.group(1))), line)
            elif s and not s.startswith('#'):
                line = self._proxy_url(urllib.parse.urljoin(base, s))
            out.append(line)
        return ('\n'.join(out) + '\n').encode()

    def _fetch_and_answer(self, upstream):
        code, body = curl_get(upstream)
        if code != 200:
            logger.warning(f'{code} from upstream for {urllib.parse.urlsplit(upstream).path}')
            self._send(code or 502, body, 'text/plain')
            return
        if urllib.parse.urlsplit(upstream).path.endswith('.m3u8'):
            self._send(200, self._rewrite(body.decode('utf-8', 'replace'), upstream), 'application/vnd.apple.mpegurl')
        else:
            self._send(200, body, 'video/mp4')

    def do_GET(self):
        parts = urllib.parse.urlsplit(self.path)
        m = re.fullmatch(r'/room/([\w-]+)/master\.m3u8', parts.path)
        try:
            if m:
                status, url = resolve_room(m.group(1))
                if status != 'public' or not url:
                    self._send(404, f'Room not public (status: {status})'.encode(), 'text/plain')
                    return
                self._fetch_and_answer(url)  # the token in this URL works only once
                return
            q = urllib.parse.parse_qs(parts.query)
            if 'url' not in q:
                self._send(400, b'No url parameter', 'text/plain')
                return
            self._fetch_and_answer(q['url'][0])
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            logger.error(f'Request failed: {e}')
            try:
                self._send(502, str(e).encode(), 'text/plain')
            except Exception:
                pass

    def log_message(self, fmt, *args):
        logger.debug(fmt % args)


def main():
    global CURL
    parser = argparse.ArgumentParser(description='Local HLS proxy for Chaturbate')
    parser.add_argument('--host', default='127.0.0.1', help='Address to bind to (default: 127.0.0.1)')
    parser.add_argument('--port', type=int, default=8091, help='Port to listen on (default: 8091)')
    parser.add_argument('--curl', default='curl', help='curl with HTTP/2 support (default: curl from the PATH)')
    args = parser.parse_args()
    CURL = args.curl
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    logger.info(f'Chaturbate proxy on http://{args.host}:{args.port}')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()

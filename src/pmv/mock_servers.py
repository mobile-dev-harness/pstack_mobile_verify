"""Zero-dependency local mock servers for offline, account-free mobile bug reproduction."""

from __future__ import annotations

import http.server
import socketserver
import threading
import urllib.parse
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional


@dataclass
class RecordedRequest:
    method: str
    raw_path: str
    decoded_path: str
    status: int
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


class _ReusableThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class LocalWebDavServer:
    """
    Minimal RFC 4918 WebDAV server for reproducing URL path-encoding bugs (e.g. Next Player NP-06).
    Serves a directory with reserved characters (`Season #1 [100%]/Episode #01?.mp4`) and strictly
    records every raw request path + HTTP status returned.
    """

    def __init__(
        self,
        media_file: Path,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        dir_name: str = "Season #1 [100%]",
        file_name: str = "Episode #01?.mp4",
    ):
        self.media_bytes = media_file.read_bytes()
        self.dir_name = dir_name
        self.file_name = file_name
        self.requests: list[RecordedRequest] = []
        self._lock = threading.Lock()
        self._server: Optional[_ReusableThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._bind_host = host
        self._bind_port = port

    @property
    def port(self) -> int:
        assert self._server is not None
        return int(self._server.server_address[1])

    def _record(self, method: str, raw_path: str, decoded_path: str, status: int, note: str = "") -> None:
        with self._lock:
            self.requests.append(RecordedRequest(method, raw_path, decoded_path, status, note))

    def start(self) -> int:
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args) -> None:
                return

            def _send(self, code: int, body: bytes = b"", content_type: str = "text/plain", extra_headers: Optional[dict] = None) -> None:
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("DAV", "1, 2")
                self.send_header("Accept-Ranges", "bytes")
                if extra_headers:
                    for k, v in extra_headers.items():
                        self.send_header(k, v)
                self.end_headers()
                if body and self.command != "HEAD":
                    self.wfile.write(body)

            def _send_range_aware(self, data: bytes, content_type: str, *, head_only: bool) -> int:
                total = len(data)
                range_hdr = self.headers.get("Range")
                if range_hdr and range_hdr.startswith("bytes="):
                    spec = range_hdr[len("bytes="):].split(",")[0].strip()
                    start_s, _, end_s = spec.partition("-")
                    start = int(start_s) if start_s else 0
                    end = int(end_s) if end_s else total - 1
                    end = min(end, total - 1)
                    if start > end or start >= total:
                        self._send(416, b"", extra_headers={"Content-Range": f"bytes */{total}"})
                        return 416
                    chunk = data[start : end + 1]
                    self._send(
                        206,
                        b"" if head_only else chunk,
                        content_type,
                        extra_headers={"Content-Range": f"bytes {start}-{end}/{total}"},
                    )
                    return 206
                self._send(200, b"" if head_only else data, content_type)
                return 200

            def do_OPTIONS(self) -> None:
                self._send(200, b"", extra_headers={"Allow": "OPTIONS, PROPFIND, GET, HEAD"})

            def do_PROPFIND(self) -> None:
                raw = self.path
                # Reject unencoded query/fragment truncation cleanly with 404 (matching real WebDAV servers)
                parsed = urllib.parse.urlsplit(raw)
                decoded = urllib.parse.unquote(parsed.path)
                norm = decoded.strip("/")

                dir_enc = urllib.parse.quote(parent.dir_name, safe="")
                file_enc = urllib.parse.quote(parent.file_name, safe="")
                expected_file = f"{parent.dir_name}/{parent.file_name}"

                if norm == "" and not parsed.query:
                    xml = (
                        '<?xml version="1.0" encoding="utf-8"?>'
                        '<d:multistatus xmlns:d="DAV:">'
                        '<d:response><d:href>/</d:href><d:propstat><d:prop>'
                        '<d:resourcetype><d:collection/></d:resourcetype>'
                        '</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
                        f'<d:response><d:href>/{dir_enc}/</d:href><d:propstat><d:prop>'
                        '<d:resourcetype><d:collection/></d:resourcetype>'
                        '</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
                        '</d:multistatus>'
                    ).encode("utf-8")
                    parent._record("PROPFIND", raw, decoded, 207, "root")
                    self._send(207, xml, "application/xml; charset=utf-8")
                elif norm == parent.dir_name and not parsed.query:
                    xml = (
                        '<?xml version="1.0" encoding="utf-8"?>'
                        '<d:multistatus xmlns:d="DAV:">'
                        f'<d:response><d:href>/{dir_enc}/</d:href><d:propstat><d:prop>'
                        '<d:resourcetype><d:collection/></d:resourcetype>'
                        '</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
                        f'<d:response><d:href>/{dir_enc}/{file_enc}</d:href><d:propstat><d:prop>'
                        '<d:resourcetype/>'
                        f'<d:getcontentlength>{len(parent.media_bytes)}</d:getcontentlength>'
                        '<d:getcontenttype>video/mp4</d:getcontenttype>'
                        '</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
                        '</d:multistatus>'
                    ).encode("utf-8")
                    parent._record("PROPFIND", raw, decoded, 207, "dir-match")
                    self._send(207, xml, "application/xml; charset=utf-8")
                elif norm == expected_file and not parsed.query:
                    xml = (
                        '<?xml version="1.0" encoding="utf-8"?>'
                        '<d:multistatus xmlns:d="DAV:">'
                        f'<d:response><d:href>/{dir_enc}/{file_enc}</d:href><d:propstat><d:prop>'
                        '<d:resourcetype/>'
                        f'<d:getcontentlength>{len(parent.media_bytes)}</d:getcontentlength>'
                        '<d:getcontenttype>video/mp4</d:getcontenttype>'
                        '</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
                        '</d:multistatus>'
                    ).encode("utf-8")
                    parent._record("PROPFIND", raw, decoded, 207, "file-stat-match")
                    self._send(207, xml, "application/xml; charset=utf-8")
                else:
                    parent._record("PROPFIND", raw, decoded, 404, f"mismatch(query={parsed.query!r})")
                    self._send(404, b"Not Found")

            def do_HEAD(self) -> None:
                self._serve_file(head_only=True)

            def do_GET(self) -> None:
                self._serve_file(head_only=False)

            def _serve_file(self, *, head_only: bool) -> None:
                raw = self.path
                parsed = urllib.parse.urlsplit(raw)
                decoded = urllib.parse.unquote(parsed.path)
                expected = f"{parent.dir_name}/{parent.file_name}"
                method = "HEAD" if head_only else "GET"
                if decoded.strip("/") == expected and not parsed.query:
                    code = self._send_range_aware(parent.media_bytes, "video/mp4", head_only=head_only)
                    parent._record(method, raw, decoded, code, "file-match")
                else:
                    parent._record(method, raw, decoded, 404, f"truncated-or-unencoded(query={parsed.query!r})")
                    self._send(404, b"Not Found")

        self._server = _ReusableThreadingHTTPServer((self._bind_host, self._bind_port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.port

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


class LocalPodcastRssServer:
    """Minimal local RSS 2.0 + MP3 server for account-free AntennaPod emulator testing."""

    def __init__(self, episode_files: list[Path], *, host: str = "127.0.0.1", port: int = 0, public_host: str = "127.0.0.1"):
        self.episodes = {f.name: f.read_bytes() for f in episode_files}
        self.episode_order = [f.name for f in episode_files]
        self.public_host = public_host
        self.requests: list[RecordedRequest] = []
        self._bind_host = host
        self._bind_port = port
        self._server: Optional[_ReusableThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def port(self) -> int:
        assert self._server is not None
        return int(self._server.server_address[1])

    def start(self) -> int:
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args) -> None:
                return

            def do_HEAD(self) -> None:
                self._serve(head_only=True)

            def do_GET(self) -> None:
                self._serve(head_only=False)

            def _serve(self, *, head_only: bool) -> None:
                path = self.path.lstrip("/")
                method = "HEAD" if head_only else "GET"
                if path in ("", "feed.xml"):
                    items_xml = []
                    for idx, name in enumerate(parent.episode_order, 1):
                        size = len(parent.episodes[name])
                        url = f"http://{parent.public_host}:{parent.port}/media/{urllib.parse.quote(name)}"
                        items_xml.append(
                            f"<item><title>PMV Test Episode {idx}</title>"
                            f"<guid>pmv-ep-{idx}</guid>"
                            f"<enclosure url=\"{url}\" length=\"{size}\" type=\"audio/mpeg\"/>"
                            f"<pubDate>Thu, 10 Dec 2026 10:0{idx}:00 +0000</pubDate></item>"
                        )
                    rss = (
                        '<?xml version="1.0" encoding="UTF-8"?>'
                        '<rss version="2.0"><channel>'
                        '<title>PMV Local Verification Podcast</title>'
                        '<link>http://127.0.0.1/</link>'
                        '<description>Offline local podcast feed for pstack_mobile_verify</description>'
                        + "".join(items_xml)
                        + "</channel></rss>"
                    ).encode("utf-8")
                    parent.requests.append(RecordedRequest(method, self.path, path, 200, "rss"))
                    self.send_response(200)
                    self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
                    self.send_header("Content-Length", str(len(rss)))
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(rss)
                elif path.startswith("media/"):
                    fname = urllib.parse.unquote(path[len("media/"):])
                    data = parent.episodes.get(fname)
                    if data is None:
                        parent.requests.append(RecordedRequest(method, self.path, fname, 404, "missing"))
                        self.send_response(404)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    total = len(data)
                    range_hdr = self.headers.get("Range")
                    if range_hdr and range_hdr.startswith("bytes="):
                        spec = range_hdr[len("bytes="):].split(",")[0].strip()
                        start_s, _, end_s = spec.partition("-")
                        start = int(start_s) if start_s else 0
                        end = min(int(end_s) if end_s else total - 1, total - 1)
                        chunk = data[start : end + 1]
                        parent.requests.append(RecordedRequest(method, self.path, fname, 206, "audio-range"))
                        self.send_response(206)
                        self.send_header("Content-Type", "audio/mpeg")
                        self.send_header("Content-Length", str(len(chunk)))
                        self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                        self.send_header("Accept-Ranges", "bytes")
                        self.end_headers()
                        if not head_only:
                            self.wfile.write(chunk)
                    else:
                        parent.requests.append(RecordedRequest(method, self.path, fname, 200, "audio"))
                        self.send_response(200)
                        self.send_header("Content-Type", "audio/mpeg")
                        self.send_header("Content-Length", str(total))
                        self.send_header("Accept-Ranges", "bytes")
                        self.end_headers()
                        if not head_only:
                            self.wfile.write(data)
                else:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()

        self._server = _ReusableThreadingHTTPServer((self._bind_host, self._bind_port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.port

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

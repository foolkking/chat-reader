"""Exercise the shipped Nginx upload locations on isolated loopback listeners.

Transport evidence only: the synthetic upstream hashes bytes and checks forwarded
headers. Application authorization, ZIP safety and persistence have separate gates.
No production configuration or data is used. Requires nginx on PATH.
"""
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True


class Receiver(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def body(self):
        chunked = self.headers.get("Transfer-Encoding", "").lower() == "chunked"
        while True:
            if chunked:
                remaining = int(self.rfile.readline(128).split(b";", 1)[0], 16)
            else:
                remaining = int(self.headers["Content-Length"])
            last = remaining == 0
            while remaining:
                data = self.rfile.read(min(remaining, 64 * 1024))
                if not data:
                    raise EOFError("Incomplete proxy request")
                yield data
                remaining -= len(data)
            if not chunked:
                return
            assert self.rfile.read(2) == b"\r\n"
            if last:
                return

    def do_POST(self):
        digest = hashlib.sha256()
        count = 0
        for chunk in self.body():
            digest.update(chunk)
            count += len(chunk)
        payload = json.dumps({"bytes": count, "digest": digest.hexdigest(),
                              "origin": self.headers.get("Origin"),
                              "cookie": self.headers.get("Cookie"),
                              "protocol": self.headers.get("X-Forwarded-Proto")}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_PUT = do_POST


def isolated_site(source, port, upstream):
    """Keep the shipped location order, both includes and the control ceiling."""
    deploy = Path(__file__).resolve().parents[1] / "deploy"
    site = source.replace("listen 80;", f"listen 127.0.0.1:{port};").replace("listen [::]:80;", "")
    for include, file in [
        ("chat-reader-internal-diagnostics.conf", "nginx-internal-diagnostics.location.conf"),
        ("chat-reader-fixed-append.location.conf", "nginx-fixed-append.location.conf"),
    ]:
        marker = f"include /etc/nginx/snippets/{include};"
        assert site.count(marker) == 1
        site = site.replace(marker, (deploy / file).read_text())
    for old in (3000, 8000):
        site = site.replace(f"127.0.0.1:{old}", f"127.0.0.1:{upstream}")
    assert [line.strip() for line in site.splitlines() if line.strip().startswith("listen ")] == [
        f"listen 127.0.0.1:{port};"
    ]
    return site


def verify_imports(port, fixture_id, headers):
    """Send real bodies through the full site, including unknown-length uploads."""
    headers = {**headers, "Host": "chat.example.com"}
    large = 61 * 1024**2 + 1
    routes = [
        ("POST", "/api/imports/preview", large),
        ("POST", "/api/adaptive-import/sessions", large),
        ("PUT", f"/api/adaptive-import/sessions/{fixture_id}/artifacts/{fixture_id}", large),
        ("POST", f"/api/adaptive-import/requests/{fixture_id}/chunks", 4 * 1024**2 + 512),
        ("POST", "/api/extension/v1/imports", large),
        ("POST", "/api/extension/v1/append-imports", large),
        ("POST", f"/api/extension/v1/transfers/{fixture_id}/chunks", 4 * 1024**2 + 512),
        ("POST", f"/api/conversations/{fixture_id}/append-imports", large),
        ("POST", f"/api/conversations/{fixture_id}/shares/preview", large),
        ("POST", f"/api/conversations/{fixture_id}/exports", large),
        ("POST", "/api/conversations/batch-export", large),
        ("POST", f"/api/attachment-upload-sessions/{fixture_id}/items", large),
        ("POST", "/api/me/archive/previews", large),
        ("POST", "/api/system/archive/previews", large),
    ]
    packet = bytes(range(256)) * 256
    for method, path, size in routes:
        for chunked in (False, True):
            digest = hashlib.sha256()

            def body():
                for offset in range(0, size, len(packet)):
                    part = packet[:size - offset]
                    digest.update(part)
                    yield part

            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            try:
                framing = {} if chunked else {"Content-Length": str(size)}
                connection.request(method, path, body(), {**headers, **framing}, encode_chunked=chunked)
                response = connection.getresponse()
                assert response.status == 200, (method, path, chunked, response.status)
                assert json.loads(response.read()) == {
                    "bytes": size, "digest": digest.hexdigest(), "origin": headers["Origin"],
                    "cookie": headers["Cookie"], "protocol": "http",
                }, (method, path, chunked)
            finally:
                connection.close()
    # Neither a transfer's JSON control API nor a sibling of a matching
    # upload route should inherit an unlimited request body.
    controls = ["/api/admin/runtime-status", f"/api/extension/v1/transfers/{fixture_id}/finish",
                f"/api/adaptive-import/sessions/{fixture_id}/groups", f"/api/conversations/{fixture_id}/exports/unknown",
                f"/api/conversations/{fixture_id}/shares/preview/more", "/api/conversations/batch-export/other"]
    for path in controls:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            connection.request("POST", path, headers={**headers, "Content-Length": str(large)})
            response = connection.getresponse()
            assert response.status == 413, (path, response.status)
            response.read()
        finally:
            connection.close()
    print(f"PASS: {len(routes)} routes with fixed and chunked bodies, {len(controls)} bounded controls")


def main():
    nginx = shutil.which("nginx")
    if not nginx:
        raise SystemExit("nginx is required; this transport gate has not run")
    source = (Path(__file__).resolve().parents[1] / "deploy/nginx-chat-reader.conf").read_text()
    block = source.split("# BEGIN CONTEXT BUNDLE UPLOADS\n", 1)[1].split("# END CONTEXT BUNDLE UPLOADS", 1)[0]
    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix="context-upload-proxy-") as directory:
        root = Path(directory)
        config = root / "nginx.conf"
        block = block.replace("127.0.0.1:8000", f"127.0.0.1:{upstream.server_port}")
        user = "user root;\n" if hasattr(os, "geteuid") and os.geteuid() == 0 else ""
        config.write_text(user + f"""worker_processes 1;
pid {root}/nginx.pid;
error_log {root}/error.log warn;
events {{ worker_connections 32; }}
http {{
    access_log off;
    client_body_temp_path {root}/body;
    proxy_temp_path {root}/proxy;
    server {{
        listen 127.0.0.1:{port};
        client_max_body_size 60m;
        {block}
        location / {{ return 418; }}
    }}
    {isolated_site(source, port, upstream.server_port)}
}}
""")
        subprocess.run([nginx, "-t", "-p", str(root), "-c", str(config)], check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        process = subprocess.Popen([nginx, "-p", str(root), "-c", str(config), "-g", "daemon off;"])
        try:
            for _ in range(100):
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                        break
                except OSError:
                    if process.poll() is not None:
                        raise RuntimeError("Isolated Nginx did not start")
                    time.sleep(0.05)
            else:
                raise RuntimeError("Isolated Nginx readiness timeout")
            fixture_id = "00000000-0000-4000-8000-000000000001"
            paths = [f"/api/conversations/{fixture_id}/continuation/returns",
                     "/api/skills", f"/api/skills/{fixture_id}/revisions",
                     "/api/admin/system-skills/bundle",
                     f"/api/admin/system-skills/{fixture_id}/revisions"]
            body = b"synthetic-upload" * (12 * 1024 * 1024 // 16)
            expected = hashlib.sha256(body).hexdigest()
            headers = {"Origin": f"http://127.0.0.1:{port}", "Cookie": "synthetic=fixture-only",
                       "Content-Type": "application/octet-stream"}
            for path in paths:
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
                connection.request("POST", path, body, headers)
                response = connection.getresponse()
                assert response.status == 200, (path, response.status)
                actual = json.loads(response.read())
                assert actual == {"bytes": len(body), "digest": expected,
                                  "origin": headers["Origin"], "cookie": headers["Cookie"],
                                  "protocol": "http"}
                connection.close()
            for path, size in [(paths[0], 521 * 1024 * 1024), (paths[1], 21 * 1024 * 1024)]:
                # The administrator now owns these limits. Send real bytes past
                # both obsolete gateway ceilings, not a header-only request
                # which would deadlock an intentionally streaming receiver.
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
                connection.putrequest("POST", path)
                connection.putheader("Content-Length", str(size))
                for key, value in headers.items():
                    connection.putheader(key, value)
                connection.endheaders()
                chunk, digest, remaining = b"x" * (1024 * 1024), hashlib.sha256(), size
                while remaining:
                    piece = chunk[:min(remaining, len(chunk))]
                    connection.send(piece)
                    digest.update(piece)
                    remaining -= len(piece)
                response = connection.getresponse()
                assert response.status == 200, (path, response.status)
                assert json.loads(response.read()) == {"bytes": size, "digest": digest.hexdigest(),
                    "origin": headers["Origin"], "cookie": headers["Cookie"], "protocol": "http"}
                connection.close()
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            connection.request("POST", "/api/admin/runtime-status", headers={"Content-Length": str(61 * 1024**2)})
            response = connection.getresponse()
            assert response.status == 413, response.status
            response.read()
            connection.close()
            for path in ["/api/shares", paths[0] + "/other", "/api/admin/runtime-status",
                         f"/api/conversations/{fixture_id}/continuation/files"]:
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                connection.request("GET", path)
                response = connection.getresponse()
                assert response.status == 418, (path, response.status)
                response.read()
                connection.close()
            print("PASS: 5 large-body routes preserve bytes/auth headers; real 521/21 MiB policy-owned transfers; unrelated control ceiling and 4 paths unchanged")
            verify_imports(port, fixture_id, headers)
        finally:
            process.terminate()
            process.wait(timeout=10)
            upstream.shutdown()
            upstream.server_close()


if __name__ == "__main__":
    main()

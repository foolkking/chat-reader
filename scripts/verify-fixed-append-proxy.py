"""Test only temporary loopback Nginx and a synthetic streaming receiver."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn


class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True


class Receiver(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        left = int(self.headers["Content-Length"])
        digest = hashlib.sha256()
        while left:
            data = self.rfile.read(min(left, 65536))
            if not data:
                return
            left -= len(data)
            digest.update(data)
        payload = json.dumps([digest.hexdigest(), self.headers.get("Origin"),
                              self.headers.get("Idempotency-Key"), self.headers.get("Cookie")]).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def main():
    src = (Path(sys.argv[1]) if len(sys.argv) > 1 else
           Path(__file__).resolve().parents[1] / "deploy/nginx-fixed-append.location.conf")
    snippet = src.read_text()
    nginx = shutil.which("nginx")
    if not nginx:
        raise SystemExit("nginx required; transport gate not run")
    upstream = Server(("127.0.0.1", 0), Receiver)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    path = "/api/conversations/00000000-0000-4000-8000-000000000001/append-imports"
    headers = {"Origin": "http://fixture.test", "Idempotency-Key": "synthetic", "Cookie": "fixture=synthetic"}
    def request(method, url, body=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
        try:
            c.request(method, url, body, headers)
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()
    try:
        with tempfile.TemporaryDirectory(prefix="reader-append-nginx-") as directory:
            root = Path(directory)
            conf = root / "nginx.conf"
            route = snippet.replace("127.0.0.1:8000", "127.0.0.1:%d" % upstream.server_port)
            conf.write_text(("user root;\n" if os.geteuid() == 0 else "") + """
worker_processes 1; pid %(root)s/pid; error_log %(root)s/error.log;
events { worker_connections 32; }
http { access_log off; client_body_temp_path %(root)s/body;
fastcgi_temp_path %(root)s/fastcgi; uwsgi_temp_path %(root)s/uwsgi; scgi_temp_path %(root)s/scgi;
proxy_temp_path %(root)s/proxy; server { listen 127.0.0.1:%(port)s;
client_max_body_size 1m;
%(route)s
location / { return 418; } } }
""" % {"root": root, "port": port, "route": route})
            args = [nginx, "-p", directory, "-c", str(conf)]
            checked = subprocess.run(args + ["-t"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if checked.returncode:
                raise RuntimeError(checked.stderr.decode(errors="replace"))
            proc = subprocess.Popen(args + ["-g", "daemon off;"])
            try:
                for _ in range(100):
                    try:
                        with socket.create_connection(("127.0.0.1", port), 0.1):
                            break
                    except OSError:
                        time.sleep(0.05)
                for size in (4096, 12 * 1024**2 + 17):
                    body = b"x" * size
                    status, reply = request("POST", path, body)
                    assert status == 200, status
                    assert json.loads(reply) == [hashlib.sha256(body).hexdigest(), headers["Origin"],
                                                  headers["Idempotency-Key"], headers["Cookie"]]
                for other in (path + "/review", path + "/other", path.replace("/00000000-", "/X0000000-"),
                              "/api/append-imports/00000000-0000-4000-8000-000000000001/confirm"):
                    assert request("GET", other)[0] == 418, "unexpected route expansion"
                print("PASS: 4 KiB and 12 MiB + 17 bytes received intact, 3 headers preserved, 4 adjacent paths unchanged")
            finally:
                proc.terminate()
                proc.wait(timeout=10)
    finally:
        upstream.shutdown()
        upstream.server_close()


if __name__ == "__main__":
    main()

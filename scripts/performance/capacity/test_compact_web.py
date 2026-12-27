"""Linux-only socket handoff checks run before the supplemental capacity case."""
import http.client
import os
from pathlib import Path
import socket
import subprocess
import unittest


HOOK = Path(__file__).resolve().parents[3] / "apps/api/app/workers/compact_web.cjs"
SERVER = r"""
const http = require("node:http");
http.createServer((req, res) => {
  res.writeHead(200, {"Connection": "close"});
  res.write("begin");
  setTimeout(() => res.end("end"), req.url === "/slow" ? 1100 : 0);
}).listen(3000, "127.0.0.1");
"""


class Handoff(unittest.TestCase):
    def setUp(self):
        self.listener = socket.socket()
        self.addCleanup(self.listener.close)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen()

    def launch(self):
        fd = self.listener.fileno()
        proc = subprocess.Popen(
            ["node", "--require", str(HOOK), "-e", SERVER],
            env={"PATH": os.environ["PATH"], "READER_LISTENER_FD": str(fd)},
            pass_fds=(fd,), stdin=subprocess.PIPE,
        )

        def stop():
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)
            proc.stdin.close()

        self.addCleanup(stop)
        return proc

    def request(self, path):
        client = http.client.HTTPConnection(*self.listener.getsockname(), timeout=8)
        self.addCleanup(client.close)
        client.request("GET", path)
        return client

    def test_drain_waits_for_response_and_next_child_accepts_queued_connections(self):
        slow = self.request("/slow")
        child = self.launch()
        with slow.getresponse() as response:
            self.assertEqual(response.read(5), b"begin")
            child.stdin.write(b"D")
            child.stdin.flush()
            self.assertEqual(response.read(), b"end")
        self.assertEqual(child.wait(timeout=4), 42)
        clients = [self.request("/") for _ in range(5)]
        child = self.launch()
        for client in clients:
            with client.getresponse() as response:
                self.assertEqual((response.status, response.read()), (200, b"beginend"))
        self.assertEqual(child.wait(timeout=4), 42)

    def test_parent_eof_stops_listener(self):
        child = self.launch()
        child.stdin.close()
        self.assertEqual(child.wait(timeout=4), 3)

    def test_early_drain_still_serves_the_triggering_request(self):
        client = self.request("/")
        child = self.launch()
        child.stdin.write(b"D")
        child.stdin.flush()
        with client.getresponse() as response:
            self.assertEqual(response.read(), b"beginend")
        self.assertEqual(child.wait(timeout=4), 42)

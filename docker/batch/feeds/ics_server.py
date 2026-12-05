import http.server
import os
import socket
import threading

MODES = ("valid", "empty", "garbage", "error500", "unreachable")
_FILES = {"/valid.ics": "valid.ics", "/empty.ics": "empty.ics", "/garbage.ics": "garbage.ics"}


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def make_handler(fixtures_dir):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/error500":
                self.send_response(500)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            name = _FILES.get(path)
            if name is None:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            with open(os.path.join(fixtures_dir, name), "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/calendar")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


class IcsServer:
    def __init__(self, fixtures_dir):
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(fixtures_dir))
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


def url_for(mode, server_port, dead_port):
    if mode == "valid":
        return "http://127.0.0.1:%d/valid.ics" % server_port
    if mode == "empty":
        return "http://127.0.0.1:%d/empty.ics" % server_port
    if mode == "garbage":
        return "http://127.0.0.1:%d/garbage.ics" % server_port
    if mode == "error500":
        return "http://127.0.0.1:%d/error500" % server_port
    if mode == "unreachable":
        return "http://127.0.0.1:%d/valid.ics" % dead_port
    raise ValueError("unknown ics mode: %s" % mode)

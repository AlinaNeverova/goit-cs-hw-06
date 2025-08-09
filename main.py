import json
import socket
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from multiprocessing import Process
from pathlib import Path
from pymongo import MongoClient

# Конфіг
ROOT = Path(__file__).parent.resolve()
TEMPLATES = ROOT / "templates"
STATIC = ROOT / "static"

MONGO_URI = "mongodb://mongo:27017"
HTTP_HOST, HTTP_PORT = "0.0.0.0", 3000
SOCKET_HOST, SOCKET_PORT = "0.0.0.0", 5000


# Http сервер
def read_file(path: Path, mode="rb"):
    try:
        with open(path, mode) as f:
            return f.read()
    except FileNotFoundError:
        return None


def guess_type(path: Path):
    ext = path.suffix.lower()
    return {
        ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".ico": "image/x-icon",
        ".js": "application/javascript; charset=utf-8",
    }.get(ext, "application/octet-stream")


class AppHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        # шляхи до HTML шаблонів
        if self.path in ("/", "/index", "/index.html"):
            self._send_file(TEMPLATES / "index.html")
            return

        if self.path in ("/message", "/message.html"):
            self._send_file(TEMPLATES / "message.html")
            return

        # статика
        if self.path.startswith("/static/"):
            rel = self.path[len("/static/") :]
            self._send_file(STATIC / rel)
            return

        # обробка помилки 404
        self._send_error_page(404)

    def do_POST(self):
        if self.path == "/submit":
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length)
            data = urllib.parse.parse_qs(raw.decode("utf-8"), keep_blank_values=True)
            username = (data.get("username", [""])[0] or "").strip()
            message = (data.get("message", [""])[0] or "").strip()

            if not username or not message:
                self._send_text("Bad Request", 400)
                return

            # відправка на сокет сервер TCP
            payload = json.dumps({"username": username, "message": message}).encode("utf-8")
            try:
                with socket.create_connection(("127.0.0.1", SOCKET_PORT), timeout=3) as sock:
                    sock.sendall(len(payload).to_bytes(4, "big") + payload)
                # редирект назад на message
                self.send_response(302)
                self.send_header("Location", "/message")
                self.end_headers()
            except Exception:
                self._send_text("Service Unavailable", 503)
            return

        # обробка 404
        self._send_error_page(404)

    # хелпери
    def _send_file(self, path: Path):
        body = read_file(path, "rb")
        if body is None:
            self._send_error_page(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", guess_type(path))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error_page(self, code=404):
        body = read_file(TEMPLATES / "error.html", "rb")
        if body is None:
            self._send_text("Not Found", code)
            return
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, text: str, code=200):
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run_http():
    server = HTTPServer((HTTP_HOST, HTTP_PORT), AppHandler)
    try:
        server.serve_forever()
    finally:
        server.server_close()


# сокет сервер TCP
def run_socket_server():
    client = MongoClient(MONGO_URI)
    db = client["messages_db"]
    coll = db["messages"]

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((SOCKET_HOST, SOCKET_PORT))
        s.listen(20)
        while True:
            conn, _ = s.accept()
            with conn:
                while True:
                    header = conn.recv(4)
                    if not header or len(header) < 4:
                        break
                    size = int.from_bytes(header, "big")
                    chunks, received = [], 0
                    while received < size:
                        part = conn.recv(min(4096, size - received))
                        if not part:
                            break
                        chunks.append(part)
                        received += len(part)
                    if received != size:
                        break
                    try:
                        payload = json.loads(b"".join(chunks).decode("utf-8"))
                        doc = {
                            "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f"),
                            "username": str(payload.get("username", "")).strip(),
                            "message": str(payload.get("message", "")).strip(),
                        }
                        if doc["username"] and doc["message"]:
                            coll.insert_one(doc)
                    except Exception:
                        continue


if __name__ == "__main__":
    p1 = Process(target=run_socket_server, daemon=True)
    p2 = Process(target=run_http, daemon=False)
    p1.start()
    p2.start()
    p2.join()

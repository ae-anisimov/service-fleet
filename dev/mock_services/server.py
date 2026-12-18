import json
import os
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

STATE = {'running': True, 'version': 1}


def state_text() -> str:
    return 'running' if STATE['running'] else 'stopped'


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == '/health':
            status, body = (
                (200, 'healthy') if STATE['running'] else (503, 'stopped'))
        elif self.path == '/version':
            status, body = 200, f"v{STATE['version']}"
        elif self.path == '/':
            name = os.getenv('MOCK_NAME', 'unknown')
            status, body = 200, f"{name} v{STATE['version']} ({state_text()})"
        else:
            status, body = 404, 'not found'
        self._reply(status, body)

    def do_POST(self) -> None:
        if self.path == '/control/start':
            STATE['running'] = True
            self._reply(200, 'started')
        elif self.path == '/control/stop':
            STATE['running'] = False
            self._reply(200, 'stopped')
        elif self.path == '/update':
            time.sleep(float(os.getenv('UPDATE_DELAY_SEC', '2')))
            STATE['version'] += 1
            STATE['running'] = True
            self._reply(200, json.dumps(
                {'success': True, 'version': STATE['version']}))
        else:
            self._reply(404, 'not found')

    def _reply(self, status: int, body: str) -> None:
        self.send_response(status)
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, fmt: str, *args: object) -> None:
        print(f"[{os.getenv('MOCK_NAME', 'mock')}] {fmt % args}", flush=True)


HTTPServer(
    ('0.0.0.0', int(os.getenv('MOCK_PORT', '8080'))), Handler
).serve_forever()

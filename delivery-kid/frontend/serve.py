#!/usr/bin/env python3
"""delivery-kid's front end, served from this directory as Caddy serves it on the box.

    python3 delivery-kid/frontend/serve.py [port]        (default 8000, on every interface)

The same paths, and the same headers: the Content-Security-Policy is read out of
../ansible/playbook.yml, so a page that works here is a page the policy lets work there. It
reads the real catalog (PickiPedia) and plays the real pins (the gateway); nothing is written
anywhere. For looking at a change before it merges; not what serves the site.
"""

import re
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLAYBOOK = HERE.parent / 'ansible' / 'playbook.yml'
SERVED = re.compile(r'^/(index\.html|favicon\.svg|app/.*|vendor/.*)?$')


def playbook_var(text, name):
    return re.search(rf'^\s+{name}:\s*"([^"]+)"', text, re.M).group(1)


def headers():
    """The front end's response headers, as the playbook's Caddy site sets them."""
    text = PLAYBOOK.read_text()
    block = re.search(r'handle @frontend \{.*?header \{(.*?)\n\s+\}', text, re.S).group(1)
    for name in ('ipfs_gateway_domain', 'frontend_wiki'):
        block = block.replace('{{ %s }}' % name, playbook_var(text, name))
    found = {}
    for line in block.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        name, _, value = line.partition(' ')
        found[name] = value.strip().strip('"')
    return found


class FrontEnd(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, '.js': 'text/javascript', '.svg': 'image/svg+xml'}

    def end_headers(self):
        for name, value in headers().items():
            self.send_header(name, value)
        super().end_headers()

    def do_GET(self):
        if not SERVED.match(self.path.split('?')[0]):
            # Every other path is the pinning service's, or the plain line Caddy answers with.
            body = b'delivery-kid pinning service'
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain')
            self.send_header('Content-Length', str(len(body)))
            SimpleHTTPRequestHandler.end_headers(self)
            self.wfile.write(body)
            return
        super().do_GET()


if __name__ == '__main__':
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    print(f'delivery-kid front end on http://0.0.0.0:{port}/  (headers from {PLAYBOOK.name})')
    for name, value in headers().items():
        print(f'  {name}: {value[:100]}{"…" if len(value) > 100 else ""}')
    ThreadingHTTPServer(('0.0.0.0', port), partial(FrontEnd, directory=str(HERE))).serve_forever()

"""HTTPS for the vault's web page, on the tailnet only.

The only socket that faces the network is our own, on this Mac's Tailscale IPv4 address and tied to the tunnel
interface (as the vault's own listener on 8876 is), so nothing arriving over Wi-Fi or a cable reaches it even if
addressed to that number. It hands the bytes to a Caddy on loopback, which does the TLS. Nothing here is a virtual
host on a listener that faces the internet.
Settings are in web.json beside the vault: url, caddy (binary), token_file (a Cloudflare token limited to the
zone, used only to prove ownership when the certificate is issued or renewed).
"""
import ipaddress
import json
import os
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import web
from production import tail_address
from vault_data import VaultError

DNS_PORT = 5398


def pipe(source, target):
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            target.sendall(data)
    except OSError:
        pass
    finally:
        for sock in (source, target):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def relay(client, inside, room):
    try:
        with client, socket.create_connection(inside, timeout=5) as server:
            client.settimeout(180)
            server.settimeout(180)
            back = threading.Thread(target=pipe, args=(server, client), daemon=True)
            back.start()
            pipe(client, server)
            back.join()
    except OSError:
        client.close()
    finally:
        room.release()


def listener(address, index, port):
    """Bound to the address and to the tunnel interface; refuses to exist if either cannot be enforced."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.IPPROTO_IP, 25, index)  # Darwin IP_BOUND_IF
    sock.bind((address, port))
    sock.listen(64)
    return sock


def serve(sock, port):
    room = threading.BoundedSemaphore(48)
    tailnet = ipaddress.ip_network("100.64.0.0/10")
    while True:
        client, peer = sock.accept()
        if ipaddress.ip_address(peer[0]) not in tailnet or not room.acquire(False):
            client.close()
            continue
        threading.Thread(target=relay, args=(client, ("127.0.0.1", port), room), daemon=True).start()


def dns_forwarder():
    """The proxy software on this Mac answers port 53 with made-up addresses, which stops certificate issuance;
    ask a public resolver over TCP instead."""
    def ask(query):
        for server in ("223.5.5.5", "119.29.29.29"):
            try:
                with socket.create_connection((server, 53), timeout=5) as c:
                    c.sendall(len(query).to_bytes(2, "big") + query)
                    stream = c.makefile("rb")
                    return stream.read(int.from_bytes(stream.read(2), "big"))
            except OSError:
                continue
        return None

    class Udp(socketserver.BaseRequestHandler):
        def handle(self):
            data, sock = self.request
            answer = ask(data)
            if answer:
                sock.sendto(answer, self.client_address)

    server = socketserver.ThreadingUDPServer(("127.0.0.1", DNS_PORT), Udp)
    server.daemon_threads = True
    server.max_packet_size = 4096
    threading.Thread(target=server.serve_forever, daemon=True).start()


def caddyfile(url, folder, upstream):
    parts = urlsplit(url)
    return f"""{{
    admin off
    storage file_system "{folder}/caddy"
    auto_https disable_redirects
    servers {{
        protocols h1 h2
        timeouts {{
            read_header 10s
            read_body 30s
            idle 2m
        }}
    }}
}}

https://{parts.hostname}:{parts.port or 443} {{
    bind 127.0.0.1
    tls {{
        dns cloudflare {{env.CF_API_TOKEN}}
        resolvers 127.0.0.1:{DNS_PORT}
        propagation_delay 40s
        propagation_timeout -1
    }}
    header Strict-Transport-Security "max-age=31536000"
    request_body {{
        max_size 128KB
    }}
    reverse_proxy {upstream}
}}
"""


def main():
    os.umask(0o077)
    folder = web.APP
    config = json.loads((folder / "web.json").read_text())
    token = Path(config["token_file"]).read_text().strip()
    address, index = tail_address()
    port = urlsplit(config["url"]).port or 443
    door = listener(address, index, port)
    dns_forwarder()
    path = folder / "Caddyfile"
    path.write_text(caddyfile(config["url"], folder, config.get("upstream", "127.0.0.1:%d" % web.PORT)))
    child = subprocess.Popen([config["caddy"], "run", "--config", str(path), "--adapter", "caddyfile"],
                             env=dict(os.environ, CF_API_TOKEN=token))

    def stop(*_):
        child.terminate()
        sys.exit(0)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    threading.Thread(target=serve, args=(door, port), daemon=True).start()
    while child.poll() is None:
        time.sleep(30)
        try:
            if tail_address() != (address, index):  # leave, and the process manager starts us on the new one
                child.terminate()
        except (OSError, ValueError, VaultError, subprocess.SubprocessError):
            pass
    sys.exit(1)


if __name__ == "__main__":
    main()

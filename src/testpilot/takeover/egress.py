"""CONNECT proxy on a private unix socket: exact host names, port 443, public addresses."""

from __future__ import annotations

import contextlib
import ipaddress
import select
import socket
import threading
from typing import Any


def dial(host: str) -> socket.socket:
    """Connect to the very address that was checked, so a second lookup cannot differ."""
    last: OSError = OSError("no address")
    for family, kind, proto, _, address in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM):
        if not ipaddress.ip_address(address[0]).is_global:
            raise OSError("address is not public")
        upstream = socket.socket(family, kind, proto)
        upstream.settimeout(20)
        try:
            upstream.connect(address)
        except OSError as exc:
            upstream.close()
            last = exc
        else:
            upstream.settimeout(None)
            return upstream
    raise last


class Egress:
    """Runs in core's own process, so it cannot outlive core."""

    def __init__(self, path: str, hosts: tuple[str, ...]) -> None:
        self.hosts = frozenset(hosts)
        self.log: list[dict[str, Any]] = []
        self._open: set[socket.socket] = set()
        self._server = socket.socket(socket.AF_UNIX)
        self._server.bind(path)
        self._server.listen(64)
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        with contextlib.suppress(OSError):
            while True:
                client, _ = self._server.accept()
                threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client: socket.socket) -> None:
        upstream = None
        self._open.add(client)
        try:
            head = b""
            while b"\r\n\r\n" not in head and len(head) < 8192:
                chunk = client.recv(4096)
                if not chunk:
                    return
                head += chunk
            method, target, *_ = [*head.split(b" "), b"", b""]
            host, _, port = target.decode("latin1").partition(":")
            allowed = method == b"CONNECT" and port == "443" and host in self.hosts
            self.log.append({"host": host[:200], "allowed": allowed})
            if not allowed:
                client.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                return
            try:
                upstream = dial(host)
            except OSError:
                client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                return
            self._open.add(upstream)
            client.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
            while True:
                for source in select.select([client, upstream], [], [])[0]:
                    data = source.recv(65536)
                    if not data:
                        return
                    (upstream if source is client else client).sendall(data)
        except (OSError, ValueError):
            pass
        finally:
            for item in filter(None, (client, upstream)):
                self._open.discard(item)
                item.close()

    def close(self) -> None:
        for item in (self._server, *self._open):
            # close() alone leaves the listener reachable while a thread waits in accept().
            with contextlib.suppress(OSError):
                item.shutdown(socket.SHUT_RDWR)
        self._server.close()

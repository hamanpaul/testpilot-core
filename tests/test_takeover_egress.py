"""The only way out of the sandbox: a CONNECT proxy for a few exact host names."""

from __future__ import annotations

import socket
import ssl
import struct
import threading

import pytest

from testpilot.takeover import egress
from testpilot.takeover.egress import Egress


def client_hello(name):
    """The first TLS record that a real client sends."""
    context = ssl.create_default_context()
    context.check_hostname = False
    received, sent = ssl.MemoryBIO(), ssl.MemoryBIO()
    with pytest.raises(ssl.SSLWantReadError):
        context.wrap_bio(received, sent, server_hostname=name).do_handshake()
    return sent.read()


def with_extension(record, extension):
    """Append a TLS extension to a ClientHello and correct every length."""
    out, at = bytearray(record), 43
    at += 1 + out[at]
    at += 2 + int.from_bytes(out[at:at + 2], "big")
    at += 1 + out[at]
    out[at:at + 2] = (int.from_bytes(out[at:at + 2], "big") + len(extension)).to_bytes(2, "big")
    out += extension
    out[3:5] = (len(out) - 5).to_bytes(2, "big")
    out[6:9] = (len(out) - 9).to_bytes(3, "big")
    return bytes(out)


def in_two_records(record, extension):
    """The last extension follows in a second record, where a quick look at the first one misses it."""
    whole, tail = with_extension(record, extension), len(extension)
    first = whole[5:-tail]
    return whole[:3] + len(first).to_bytes(2, "big") + first + b"\x16\x03\x01" + tail.to_bytes(2, "big") + extension


def name_extension(name):
    return struct.pack(">HHHBH", 0, len(name) + 5, len(name) + 3, 0, len(name)) + name


ENCRYPTED_HELLO = struct.pack(">HH", 0xFE0D, 4) + b"abcd"


@pytest.fixture
def proxy(tmp_path, monkeypatch):
    """An Egress for ok.example. The far end is a local server that answers in capitals."""
    server = socket.create_server(("127.0.0.1", 0))
    dialed = []

    def answer():
        while True:
            try:
                peer, _ = server.accept()
            except OSError:
                return
            with peer:
                while data := peer.recv(65536):
                    peer.sendall(data.upper())

    def dial(host):
        dialed.append(host)
        return socket.create_connection(server.getsockname())

    threading.Thread(target=answer, daemon=True).start()
    monkeypatch.setattr(egress, "dial", dial)
    running = Egress(str(tmp_path / "e"), ("ok.example",))
    running.dialed, clients = dialed, []

    def connect(request=b"CONNECT ok.example:443 HTTP/1.1\r\n\r\n"):
        client = socket.socket(socket.AF_UNIX)
        clients.append(client)
        client.settimeout(5)
        client.connect(str(tmp_path / "e"))
        client.sendall(request)
        return client

    running.connect = connect
    yield running
    running.close()
    server.shutdown(socket.SHUT_RDWR)
    server.close()
    for client in clients:
        client.close()


def received(client, size):
    data = b""
    while len(data) < size and (chunk := client.recv(65536)):
        data += chunk
    return data


@pytest.mark.parametrize("request_line", [
    b"CONNECT other.example:443", b"CONNECT ok.example:80", b"CONNECT ok.example.evil.example:443",
    b"CONNECT xok.example:443", b"CONNECT OK.EXAMPLE:443", b"CONNECT 127.0.0.1:443", b"CONNECT ok.example",
    b"GET http://ok.example/", b"GET ok.example:443", b"nonsense",
])
def test_everything_but_the_listed_host_is_refused(proxy, request_line):
    client = proxy.connect(request_line + b" HTTP/1.1\r\n\r\n")
    assert received(client, 1000) == b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n"
    assert proxy.dialed == []
    assert [entry["allowed"] for entry in proxy.log] == [False]


def test_the_listed_host_is_connected_in_both_directions(proxy):
    client = proxy.connect()
    assert received(client, 19) == b"HTTP/1.1 200 OK\r\n\r\n"
    hello = client_hello("ok.example")
    for part in (hello[:3], hello[3:100], hello[100:]):  # a record can come in pieces
        client.sendall(part)
    assert received(client, len(hello)) == hello.upper()
    client.sendall(b"more")
    assert received(client, 4) == b"MORE"
    assert proxy.dialed == ["ok.example"]
    assert proxy.log == [{"host": "ok.example", "allowed": True}]


@pytest.mark.parametrize("first, said", [
    (client_hello("other.example"), "'other.example'"),
    (client_hello("other.example") + name_extension(b"ok.example"), "'other.example'"),
    (with_extension(client_hello("other.example"), name_extension(b"ok.example")), "''"),
    (with_extension(client_hello("ok.example"), ENCRYPTED_HELLO), "''"),
    (in_two_records(client_hello("ok.example"), ENCRYPTED_HELLO), "''"),
    (client_hello(None), "''"),
    (b"\x16\x03\x01\x00\x00" + client_hello("ok.example"), "''"),
    (b"\x16\x03\x01\x00\x00", "''"),
    (b"\x16\x03\x01\x00\x28\x01" + b"\0" * 39, "''"),
    (client_hello("ok.example").replace(b"ok.example", b"ok.ex\xffmple"), "''"),
    (b"GET / HTTP/1.1\r\nHost: ok.example\r\n\r\n" + b"x" * 20_000, "''"),
], ids=[
    "other name", "right name after the record", "two names", "encrypted hello", "encrypted hello in a second record",
    "no name", "empty record before the hello", "empty record", "short hello", "a name that is not ASCII", "plain text",
])
def test_a_tunnel_for_another_site_is_closed(proxy, first, said):
    """The listed host can be a shared edge that serves many sites; the TLS name picks one."""
    client = proxy.connect()
    received(client, 19)
    client.sendall(first)
    try:
        assert received(client, 1) == b""
    except ConnectionError:
        pass
    assert proxy.log[1:] == [{"host": f"TLS name {said}", "allowed": False}]


def test_a_host_that_does_not_answer_gives_502(proxy, monkeypatch):
    def dial(_host):
        raise OSError("no route")

    monkeypatch.setattr(egress, "dial", dial)
    assert received(proxy.connect(), 1000) == b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n"


def test_a_far_end_that_breaks_ends_the_tunnel(proxy, monkeypatch):
    broken = socket.socket()
    broken.close()
    monkeypatch.setattr(egress, "dial", lambda _host: broken)
    client = proxy.connect()
    received(client, 19)
    client.sendall(client_hello("ok.example"))
    assert received(client, 1) == b""


def test_a_client_that_leaves_early_harms_nobody(proxy):
    proxy.connect(b"CONN").shutdown(socket.SHUT_WR)
    half = proxy.connect()
    received(half, 19)
    half.sendall(client_hello("ok.example")[:50])
    half.shutdown(socket.SHUT_WR)
    assert received(half, 1) == b""
    assert received(proxy.connect(), 19) == b"HTTP/1.1 200 OK\r\n\r\n"


def test_close_ends_open_tunnels_and_refuses_new_ones(proxy):
    client = proxy.connect()
    received(client, 19)
    proxy.close()
    assert received(client, 1) == b""
    with pytest.raises(OSError):
        proxy.connect()


@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.1.2.3", "192.168.1.1", "169.254.169.254", "100.64.0.1", "::1", "fd00::1", "fe80::1", "::ffff:127.0.0.1",
])
def test_a_name_that_leads_into_the_local_network_is_refused(monkeypatch, address):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    monkeypatch.setattr(egress.socket, "getaddrinfo", lambda *_a, **_k: [(family, socket.SOCK_STREAM, 0, "", (address, 443))])
    monkeypatch.setattr(egress.socket, "socket", lambda *_a: pytest.fail("connected"))
    with pytest.raises(OSError, match="address is not public"):
        egress.dial("ok.example")


def test_the_address_that_was_checked_is_the_one_that_is_dialed(monkeypatch):
    """The next address is tried when one does not answer; the name is looked up only once."""
    looked_up, checked = [], []
    with socket.create_server(("127.0.0.1", 0)) as server, socket.create_server(("127.0.0.1", 0)) as closed:
        dead = closed.getsockname()
        closed.close()
        addresses = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", where) for where in (dead, server.getsockname())]

        def look_up(*wanted, **_options):
            looked_up.append(wanted)
            return addresses

        class Public:
            def __init__(self, address):
                checked.append(address)

            is_global = True

        monkeypatch.setattr(egress.socket, "getaddrinfo", look_up)
        monkeypatch.setattr(egress.ipaddress, "ip_address", Public)
        with egress.dial("ok.example") as upstream:
            assert upstream.getpeername() == server.getsockname()
            assert upstream.gettimeout() is None
        assert (looked_up, checked) == ([("ok.example", 443)], ["127.0.0.1"] * 2)
        addresses.pop()
        with pytest.raises(ConnectionRefusedError):
            egress.dial("ok.example")
        addresses.clear()
        with pytest.raises(OSError, match="no address"):
            egress.dial("ok.example")

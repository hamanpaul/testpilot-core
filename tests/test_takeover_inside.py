"""The helper that is the first process in the sandbox, here as plain functions.

What it finds in the real sandbox is in test_takeover_sandbox.py.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import runpy
import socket
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from testpilot.takeover import inside

UNKNOWN_FAMILY = 255


@pytest.fixture
def unix(tmp_path):
    """Start a unix socket server that gives every client to a function."""
    listeners = []

    def serve(answer, name=str(tmp_path / "u")):
        listener = socket.socket(socket.AF_UNIX)
        listeners.append(listener)
        listener.bind(name)
        listener.listen()

        def loop():
            with contextlib.suppress(OSError):
                while True:
                    client, _ = listener.accept()
                    with client, contextlib.suppress(OSError):
                        answer(client)

        threading.Thread(target=loop, daemon=True).start()
        return name

    yield serve
    for listener in listeners:
        listener.shutdown(socket.SHUT_RDWR)
        listener.close()


def allow(client):
    client.recv(200)
    client.sendall(b"HTTP/1.1 200 OK\r\n\r\n")


def deny(client):
    client.recv(200)
    client.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")


# Probes whose result a test process can choose. The others look at the whole machine.
CHOSEN = (
    "host_process", "host_unix_socket", "host_abstract_socket", "host_loopback", "socket_families", "host_keyring",
    "mount_table", "environment", "nested_namespace", "egress_policy", "hidden_paths",
)


@pytest.mark.parametrize("open_to_the_host", [True, False])
def test_every_probe_tells_an_open_sandbox_from_a_closed_one(tmp_path, monkeypatch, unix, open_to_the_host):
    """The libc calls are replaced, because the real ones would change this test process."""
    marker = f"probe-{os.getpid()}"
    with open("/proc/self/mountinfo") as table:
        mounts = [line.split()[4] for line in table]
    closed = {
        "marker": "no-process-" + os.urandom(8).hex(), "unix_canary": str(tmp_path / "none"), "tcp_canary": 1,
        "hidden": [str(tmp_path / "none")], "env": list(os.environ), "mounts": mounts, "egress": unix(deny),
    }
    if not open_to_the_host:
        monkeypatch.setattr(inside.ctypes, "get_errno", lambda: 97)
        monkeypatch.setattr(inside, "creatable", lambda family: False)
        report = run_probe(monkeypatch, closed, SimpleNamespace(unshare=lambda _flags: -1, syscall=lambda *_: -1))
    else:
        with socket.create_server(("127.0.0.1", 0)) as tcp:
            plan = {
                "marker": marker, "unix_canary": unix(allow, "\0" + marker), "tcp_canary": tcp.getsockname()[1],
                "hidden": [str(tmp_path)], "env": [], "mounts": [], "egress": "\0" + marker,
            }
            asleep = subprocess.Popen(
                [sys.executable, "-c", "import sys; print(flush=True); sys.stdin.read()", marker],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            )
            asleep.stdout.readline()  # before that, /proc may not show its command line yet
            monkeypatch.setattr(inside, "creatable", lambda family: family == 40)
            report = run_probe(monkeypatch, plan, SimpleNamespace(unshare=lambda _flags: 0, syscall=lambda *_: 5))
            asleep.communicate()
    assert {name: report[name] for name in CHOSEN} == dict.fromkeys(CHOSEN, not open_to_the_host)
    assert {type(value) for value in report.values()} == {bool}


def run_probe(monkeypatch, plan, libc):
    monkeypatch.setattr(inside.ctypes, "CDLL", lambda *_a, **_k: libc)
    return inside.probe(plan)


def test_a_socket_family_is_refused_only_with_the_filter_s_error():
    assert inside.creatable(socket.AF_UNIX)
    assert inside.creatable(socket.AF_NETLINK)  # SOCK_STREAM is wrong for it, so the kernel looked at it
    assert not inside.creatable(UNKNOWN_FAMILY)


@pytest.mark.parametrize("result, errno, reachable", [(5, 0, True), (-1, 126, True), (-1, 97, False)])
def test_the_keyring_counts_as_closed_only_with_the_filter_s_error(monkeypatch, result, errno, reachable):
    monkeypatch.setattr(inside.ctypes, "CDLL", lambda *_a, **_k: SimpleNamespace(syscall=lambda *_: result))
    monkeypatch.setattr(inside.ctypes, "get_errno", lambda: errno)
    assert inside.host_keyring() is reachable


def test_a_process_that_ends_during_the_search_is_skipped(monkeypatch):
    monkeypatch.setattr(inside, "os", SimpleNamespace(listdir=lambda _path: ["self", "999999999", str(os.getpid())]))
    assert inside.sees_process("\0".join(sys.orig_argv[:1]))
    assert not inside.sees_process("no such process")


def test_writable_leaves_nothing_behind(tmp_path):
    assert inside.writable(tmp_path)
    assert list(tmp_path.iterdir()) == []
    assert not inside.writable(tmp_path / "none")


def test_no_egress_socket_is_no_answer(tmp_path):
    assert inside.egress_answer(str(tmp_path / "none"), "x:443") == b""


def test_the_loopback_port_leads_to_the_egress_socket(unix):
    def upper(client):
        while data := client.recv(100):
            client.sendall(data.upper())

    listener = socket.create_server(("127.0.0.1", 0))

    def forward():
        with contextlib.suppress(OSError):  # the test closes the listener
            inside.forward(listener, path)

    path = unix(upper)
    thread = threading.Thread(target=forward)
    thread.start()
    with socket.create_connection(listener.getsockname(), timeout=5) as client:
        client.sendall(b"hello")
        assert client.recv(100) == b"HELLO"
        client.shutdown(socket.SHUT_WR)
        assert client.recv(100) == b""
    listener.shutdown(socket.SHUT_RDWR)
    thread.join(5)
    listener.close()
    assert not thread.is_alive()


def test_a_broken_side_ends_the_other_one():
    broken = socket.socket()
    broken.close()
    near, far = socket.socketpair()
    with near, far:
        inside.pump(broken, near)
        far.settimeout(5)
        assert far.recv(1) == b""


def start(monkeypatch, *argv, stdin=""):
    monkeypatch.setattr(sys, "argv", ["inside.py", *argv])
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))


def test_relay_joins_stdio_and_the_tool_socket(monkeypatch, unix):
    """In this process a real os._exit would end the whole test run."""
    left, waited, threads = [], [], []
    read_end, write_end = os.pipe()
    out = io.TextIOWrapper(io.BytesIO())

    def answer(client):
        while data := client.recv(100):
            client.sendall(data.upper())

    def leave(code):
        left.append(code)
        raise SystemExit

    def thread(target, daemon):
        def run():
            with contextlib.suppress(SystemExit):
                target()

        threads.append(threading.Thread(target=run, daemon=daemon))
        return threads[-1]

    monkeypatch.setattr(inside, "os", SimpleNamespace(read=lambda fd, size: os.read({0: read_end}[fd], size), _exit=leave))
    monkeypatch.setattr(
        inside, "threading", SimpleNamespace(Thread=thread, Event=lambda: SimpleNamespace(wait=waited.append)),
    )
    monkeypatch.setattr(sys, "stdout", out)
    start(monkeypatch, "relay", unix(answer))
    os.write(write_end, b"one line\n")
    os.close(write_end)
    try:
        inside.main()
        threads[0].join(5)
    finally:
        os.close(read_end)
    assert out.buffer.getvalue() == b"ONE LINE\n"  # what was in flight still arrives
    assert (left, waited) == ([0], [5])


@pytest.mark.parametrize("word, code, started", [("go\n", 3, True), ("", 97, False), ("no\n", 97, False)])
def test_the_program_starts_only_after_the_word_go(tmp_path, monkeypatch, capsys, word, code, started):
    listener = socket.create_server(("127.0.0.1", 0))
    asked, forwarded, done = [], [], threading.Event()
    monkeypatch.setattr(inside, "probe", lambda plan: {"checked": plan["egress"] == "e"})
    monkeypatch.setattr(inside.socket, "create_server", lambda address: asked.append(address) or listener)
    monkeypatch.setattr(inside, "forward", lambda *args: forwarded.append(args) or done.set())
    mark = tmp_path / "ran"
    program = f"import sys; open({str(mark)!r}, 'w'); sys.exit(3 if sys.stdin.read() == '' else 4)"
    start(monkeypatch, stdin=json.dumps({"egress": "e", "argv": [sys.executable, "-c", program]}) + "\n" + word)
    with listener:
        assert inside.main() == code
    assert done.wait(5)
    assert (asked, forwarded) == ([("127.0.0.1", 3128)], [(listener, "e")])
    assert mark.exists() is started
    assert capsys.readouterr().out == '{"checked": true}\n'


def test_the_file_runs_as_a_program(monkeypatch, tmp_path):
    start(monkeypatch, "relay", str(tmp_path / "none"))
    with pytest.raises(FileNotFoundError):
        runpy.run_path(inside.__file__, run_name="__main__")

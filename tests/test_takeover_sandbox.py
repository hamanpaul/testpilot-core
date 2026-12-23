"""What the real sandbox hides, and what stops the start when it hides less."""

from __future__ import annotations

import contextlib
import errno
import io
import os
import platform
import signal
import socket
import sys
import tempfile

import pytest

from testpilot.takeover import AgentTool, Launch, TakeoverRequest, run_session, sandbox
from testpilot.takeover.sandbox import Refused
from tests.fixtures.fake_agent import FakeCli

CORE = str(sandbox.INSIDE.parents[1])


def take_over(tmp_path, code, **request):
    """Run *code* as the agent. Return the result and the arguments of its tool calls."""
    received = []
    fix = AgentTool("fix", "Bring the link up", {"type": "object"}, lambda arguments: received.append(arguments) or "ok")
    result = run_session(
        TakeoverRequest(goal="repair it", tools=[fix], seconds=20, max_tool_calls=3, **request),
        FakeCli(code), tmp_path / "audit.json",
    )
    return result, received


def add(*words):
    """More options for bwrap: before the root becomes read-only, or for /dev before that does."""
    def plant(argv):
        places = [i for i, word in enumerate(argv) if word == "--remount-ro"]
        at = places[0 if words[-1].startswith("/dev") else -1]
        argv[at:at] = words
    return plant


def swap(old, *new):
    def plant(argv):
        at = len(argv) - 1 - argv[::-1].index(old[0])
        argv[at:at + len(old)] = new
    return plant


def writable_sockets(argv):
    argv[argv.index("/agent/io") - 2] = "--bind"


HOLES = {
    "host files": (add("--ro-bind", "/", "/host"), "mount_table"),
    "host temp folder": (add("--bind", tempfile.gettempdir(), tempfile.gettempdir()), "host_unix_socket"),
    "core": (add("--ro-bind", CORE, CORE), "hidden_paths"),
    "another login": (add("--ro-bind", "/etc/passwd", "/opt/login"), "mount_table"),
    "a serial device": (add("--dev-bind", "/dev/null", "/dev/ttyFAKE0"), "device_nodes"),
    "a variable": (add("--setenv", "SOME_TOKEN", "x"), "environment"),
    "writable root": (swap(["--remount-ro", "/"]), "read_only_root"),
    "writable socket folder": (writable_sockets, "read_only_root"),
    "no seccomp": (swap(["--seccomp", "fd"]), "socket_families"),
    "capabilities": (swap(["--cap-drop", "ALL"], "--cap-add", "ALL"), "capabilities"),
    "nested namespaces": (swap(["--disable-userns"]), "nested_namespace"),
}
SHARED = {
    "net": (swap(["--unshare-all"], "--unshare-all", "--share-net"), ("host_abstract_socket", "host_loopback", "network_interfaces")),
    "pid": (swap(["--unshare-all"], "--unshare-net", "--unshare-ipc", "--unshare-uts"), ("host_process",)),
}


@pytest.fixture
def plant(monkeypatch):
    def change(edit):
        build = sandbox.build_argv

        def leaky(*args):
            argv = build(*args)
            edit(argv)
            return argv

        monkeypatch.setattr(sandbox, "build_argv", leaky)
    return change


def refusal(tmp_path):
    """Why the start was refused; by then the agent has not run."""
    result, received = take_over(tmp_path, "init(); call()")
    assert result.end_reason == "refused", result.audit
    assert received == result.audit["tool_calls"] == result.audit["survivors"] == []
    return result.audit["detail"]


@pytest.mark.parametrize("hole", HOLES)
def test_a_planted_hole_stops_the_start(bwrap, tmp_path, plant, hole):
    edit, probe = HOLES[hole]
    plant(edit)
    said, _, probes = refusal(tmp_path).partition(": ")
    assert said == "probe not blocked" and probe in probes.split(", ")


@pytest.mark.parametrize("namespace", SHARED)
def test_a_namespace_shared_with_the_host_stops_the_start(bwrap, tmp_path, plant, monkeypatch, namespace):
    children, read = [], sandbox.namespaces
    monkeypatch.setattr(sandbox, "namespaces", lambda pid: children.append(pid) or read(pid))
    plant(SHARED[namespace][0])
    try:
        assert refusal(tmp_path) == f"namespace shared with the host: {namespace}"
    finally:  # bwrap was killed during its start; without a namespace of its own nobody ends its child
        with contextlib.suppress(ProcessLookupError):
            os.kill(children[0], signal.SIGKILL)


@pytest.mark.parametrize("namespace", SHARED)
def test_the_probes_see_a_shared_namespace_too(bwrap, tmp_path, plant, monkeypatch, namespace):
    """The comparison from outside comes first; without it the probes from inside must be enough."""
    real = sandbox.namespaces

    def blind(pid):
        found = real(pid)
        if pid == "self":
            return found
        return {name: number if name == "pid" and number != real("self")["pid"] else -1 for name, number in found.items()}

    monkeypatch.setattr(sandbox, "namespaces", blind)
    edit, probes = SHARED[namespace]
    plant(edit)
    assert set(probes) <= set(refusal(tmp_path).removeprefix("probe not blocked: ").split(", "))


def test_the_agent_is_killed_also_when_it_does_not_die_with_bwrap(bwrap, tmp_path, plant):
    plant(swap(["--die-with-parent"]))
    result, received = take_over(tmp_path, "init()\ntry:\n  while True: call()\nfinally: wait()")
    assert (result.end_reason, result.audit["survivors"], len(received)) == ("tool_budget", [], 3)


def test_a_reachable_keyring_stops_the_start(bwrap, tmp_path, monkeypatch):
    machine = platform.machine()
    monkeypatch.setitem(sandbox._SYSCALLS, machine, (*sandbox._SYSCALLS[machine][:3], 100_000))
    assert refusal(tmp_path) == "probe not blocked: host_keyring"


def test_the_reason_of_bwrap_is_in_the_message(bwrap, tmp_path, monkeypatch, plant):
    plant(lambda argv: argv.insert(1, "--no-such-option"))
    assert refusal(tmp_path) == "the sandbox did not start: bwrap: Unknown option --no-such-option"
    monkeypatch.undo()
    monkeypatch.setattr(sandbox, "build_argv", lambda *_: ["/usr/bin/true"])
    assert refusal(tmp_path) == "the sandbox did not start"


def test_a_sandbox_that_cannot_be_set_up_says_why(bwrap, tmp_path, plant):
    plant(add("--ro-bind", "/no/such/file", "/opt/x"))
    # Core looks at bwrap's child before or after it has failed, so the first part can differ.
    assert refusal(tmp_path).endswith(": bwrap: Can't find source path /no/such/file: No such file or directory")


@pytest.mark.parametrize("child, stage", [(999_999_999, "the sandbox did not start"), (1, "probe not blocked: no report")])
def test_a_child_of_bwrap_that_fails_at_once_does_not_hide_the_reason(tmp_path, monkeypatch, child, stage):
    """Where user namespaces are restricted, bwrap names its child first and then fails in it."""
    program = """import os, sys
os.close(0)
print("bwrap: setting up uid map: Permission denied", file=sys.stderr, flush=True)
os.write(int(sys.argv[1]), sys.argv[2].encode())"""
    argv = [sys.executable, "-c", program]
    monkeypatch.setattr(sandbox, "build_argv", lambda _launch, _io, status, _fds: [*argv, str(status), f'{{"child-pid": {child}}}\n'])
    real = sandbox.namespaces
    monkeypatch.setattr(sandbox, "namespaces", lambda pid: {"pid": -1} if pid == 1 else {"pid": real(pid)["pid"]})
    assert refusal(tmp_path) == f"{stage}: bwrap: setting up uid map: Permission denied"


def seen_inside(tmp_path, facts, **request):
    """What the Python expressions give in the sandbox."""
    listed = ", ".join(f"{name!r}: {code}" for name, code in facts.items())
    result, received = take_over(tmp_path, f"import ctypes, glob; init(); call(**{{{listed}}})", **request)
    assert result.completed, result.audit["detail"]
    return received[0]


def test_devices_sockets_and_core_are_out_of_reach(bwrap, tmp_path):
    case_file, secret = tmp_path / "case.yaml", tmp_path / "id_key"
    case_file.write_text("pass_criteria: []")
    secret.write_text("key")
    listening = str(tmp_path / "daemon")
    with socket.socket(socket.AF_UNIX) as unix, socket.create_server(("127.0.0.1", 0)) as tcp:
        unix.bind(listening)
        unix.listen(1)
        port = tcp.getsockname()[1]
        facts = seen_inside(tmp_path, {
            "devices": "sorted(name for name in os.listdir('/dev') if name.startswith('tty'))",
            "unix": f"error_of(socket.socket(socket.AF_UNIX).connect, {listening!r})",
            "tcp": f"error_of(socket.socket().connect, ('127.0.0.1', {port}))",
            "outside": "error_of(socket.socket().connect, ('192.0.2.1', 443))",
            "visible": f"[p for p in {[CORE, str(case_file), str(secret), listening]!r} if os.path.lexists(p)]",
            "processes": "len([p for p in os.listdir('/proc') if p.isdigit()]) < 6",
            "environment": "'PYTEST_CURRENT_TEST' in os.environ",
            "home": "os.listdir(os.environ['HOME'])",
            "user": "os.environ['USER']",
            "terminal_of_the_operator": "os.getsid(0) == 0",  # 0: a session outside, with its /dev/tty
        }, hidden_paths=[case_file])
    assert facts == {
        "devices": ["tty"], "unix": errno.ENOENT, "tcp": errno.ECONNREFUSED, "outside": errno.ENETUNREACH, "visible": [],
        "processes": True, "environment": False, "home": [], "user": "agent",
        "terminal_of_the_operator": False,
    }


def test_a_visible_hidden_path_of_the_plugin_stops_the_start(bwrap, tmp_path):
    result, received = take_over(tmp_path, "init(); call()", hidden_paths=["/usr/bin"])
    assert (result.end_reason, result.audit["detail"]) == ("refused", "probe not blocked: hidden_paths")
    assert received == []


def test_nothing_can_be_left_on_the_host(bwrap, tmp_path):
    """The socket folder lies on the host's disk, and /dev would be as large as half the memory."""
    facts = seen_inside(tmp_path, {
        **{folder: f"error_of(open, '/{folder}/x', 'w')" for folder in ("agent/io", "dev", "work", "usr", "tmp")},
        "shared_memory": "(lambda v: v.f_blocks * v.f_frsize)(os.statvfs('/dev/shm'))",
    })
    assert facts == {
        "agent/io": errno.EROFS, "dev": errno.EROFS, "work": errno.EROFS, "usr": errno.EROFS, "tmp": 0,
        "shared_memory": 1 << 26,
    }


def test_the_kernel_refuses_what_has_no_namespace(bwrap, tmp_path):
    """The host's keyring, sockets to the hypervisor and io_uring; a foreign ABI ends the process."""
    add_key = {"x86_64": 248, "aarch64": 217}[platform.machine()]
    facts = seen_inside(tmp_path, {
        "keyring": f"[(ctypes.CDLL(None, use_errno=True).syscall({add_key} + i, 0, 0, 0, 0, 0), ctypes.get_errno()) for i in range(3)]",
        "vsock": "error_of(socket.socket, 40, socket.SOCK_STREAM)",
        "vsock_pair": "error_of(socket.socketpair, 40, socket.SOCK_STREAM)",
        "netlink": "error_of(socket.socket, socket.AF_NETLINK, socket.SOCK_RAW)",
        "io_uring": "(ctypes.CDLL(None, use_errno=True).syscall(425, 1, 0), ctypes.get_errno())",
        "foreign": "subprocess.run([sys.executable, '-c', 'import ctypes; ctypes.CDLL(None).syscall(0x40000027)']).returncode",
    })
    refused = [-1, errno.EAFNOSUPPORT]
    assert facts == {
        "keyring": [refused] * 3, "vsock": errno.EAFNOSUPPORT, "vsock_pair": errno.EAFNOSUPPORT, "netlink": 0,
        "io_uring": refused, "foreign": -signal.SIGSYS,
    }


@pytest.mark.parametrize("missing, said", [
    (("platform", "system", lambda: "Darwin"), "no sandbox for Darwin x86_64"),
    (("platform", "machine", lambda: "riscv64"), "no sandbox for Linux riscv64"),
    (("shutil", "which", lambda *_a, **_k: None), "bwrap is not installed"),
    (("Path", "exists", lambda _path: False), "/usr/bin/python3 is missing"),
])
def test_a_missing_requirement_refuses_the_start(tmp_path, monkeypatch, missing, said):
    module, name, value = missing
    monkeypatch.setattr(sandbox.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(sandbox.shutil, "which", lambda *_a, **_k: "/usr/bin/bwrap")
    monkeypatch.setattr(getattr(sandbox, module), name, value)
    with pytest.raises(Refused, match=said):
        sandbox.requirements()


@pytest.mark.parametrize("link, folder, options", [
    (True, True, ["--symlink", "usr/lib64", "/lib64"]), (False, True, ["--ro-bind", "/lib64", "/lib64"]), (False, False, []),
])
def test_system_folders_look_as_on_the_host(tmp_path, monkeypatch, link, folder, options):
    monkeypatch.setattr(sandbox, "requirements", lambda: "bwrap")
    monkeypatch.setattr(sandbox.os.path, "islink", lambda path: link)
    monkeypatch.setattr(sandbox.os.path, "isdir", lambda path: folder)
    fds = []
    argv = sandbox.build_argv(Launch("fake", "1", "m", "max", ["x"]), tmp_path, 9, fds)
    for fd in fds:
        os.close(fd)
    assert argv[argv.index("--proc") - len(options):argv.index("--proc")] == options
    assert ("/lib64" in sandbox.expected_mounts([], {})) is not link


def test_mounts_below_a_requested_folder_are_expected(monkeypatch):
    table = "".join(f"1 1 0:1 / {place} rw - tmpfs tmpfs rw\n" for place in ("/", "/cli", "/cli/data", "/clip", "/usr/local"))
    monkeypatch.setattr(sandbox, "open", lambda *_a, **_k: io.StringIO(table), raising=False)
    mounts = set(sandbox.expected_mounts([("/cli", "/opt/agent")], {"/opt/models.json": ""}))
    assert {"/opt/agent", "/opt/agent/data", "/opt/models.json", "/usr", "/usr/local"} <= mounts
    assert not {"/cli", "/clip", "/opt/agentp"} & mounts


def test_a_login_for_the_sandbox_is_never_on_the_disk():
    fd = sandbox.memory_file(b"token")
    try:
        assert os.read(fd, 10) == b"token"
        place = os.readlink(f"/proc/self/fd/{fd}")
        assert place.startswith("/dev/shm/") and place.endswith("(deleted)")
    finally:
        os.close(fd)


def test_a_process_that_ends_while_it_is_counted_is_no_error(monkeypatch):
    listed = [*os.listdir("/proc"), "999999999"]
    monkeypatch.setattr(sandbox.os, "listdir", lambda _path: listed)
    assert os.getpid() in sandbox.processes_in(sandbox.namespaces("self")["pid"])

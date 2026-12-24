"""The bubblewrap shape: only /usr, tmpfs, no network, no capability, checked from inside."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
import os
from pathlib import Path
import platform
import shutil
import struct
import tempfile
from typing import Any

INSIDE = Path(__file__).with_name("inside.py")
HOME = "/home/agent"
PROXY = "http://127.0.0.1:3128"
TMPFS = {"/tmp": 1 << 30, "/run": 1 << 26, HOME: 1 << 30}
MOUNTS = frozenset(
    {"/", "/usr", "/proc", "/dev", "/dev/pts", "/dev/shm", *TMPFS, "/etc/ssl", "/etc/passwd", "/etc/group", "/etc/hosts",
     "/etc/nsswitch.conf", "/agent/inside.py", "/agent/io"}
    | {f"/dev/{name}" for name in ("null", "zero", "full", "random", "urandom", "tty")}
)
# audit arch, socket, socketpair, add_key (request_key and keyctl follow it)
_SYSCALLS = {"x86_64": (0xC000003E, 41, 53, 248), "aarch64": (0xC00000B7, 198, 199, 217)}


class Refused(RuntimeError):
    """The agent was not started."""


@dataclass(frozen=True)
class Launch:
    """How to start one CLI inside the sandbox. Built by an adapter."""

    cli: str
    version: str
    model: str
    effort: str
    argv: Sequence[str]  # the element "{goal}" is replaced by the goal text
    reports: str = ""  # how the CLI's output names the model (prefix); "" when it does not say
    read_only: Sequence[tuple[str, str]] = ()
    files: Mapping[str, str] = field(default_factory=dict)
    env: Mapping[str, str] = field(default_factory=dict)
    hosts: tuple[str, ...] = ()
    # Read the CLI's own output: reported_model, usage, other_tools; without what it did not say.
    report: Callable[[bytes], dict[str, Any]] = lambda _output: {}


def requirements() -> str:
    """Return the bwrap path, or refuse with the missing requirement."""
    if platform.system() != "Linux" or platform.machine() not in _SYSCALLS:
        raise Refused(f"no sandbox for {platform.system()} {platform.machine()}")
    bwrap = shutil.which("bwrap", path="/usr/bin:/usr/local/bin:/bin")
    if bwrap is None:
        raise Refused("bwrap is not installed")
    if not Path("/usr/bin/python3").exists():
        raise Refused("/usr/bin/python3 is missing")
    return bwrap


def seccomp_filter() -> bytes:
    """Allow sockets of family UNIX, INET, INET6 and NETLINK only. No io_uring, no foreign ABI.

    A network namespace does not cover AF_VSOCK, so the family has to be refused here.
    """
    arch, nr_socket, nr_socketpair, nr_add_key = _SYSCALLS[platform.machine()]
    load, equal, at_least, end = 0x20, 0x15, 0x35, 0x06
    allow, errno_97, kill = 0x7FFF0000, 0x00050000 | 97, 0x80000000
    # (code, jump if true, jump if false, value); jumps are absolute line numbers.
    lines = [
        (load, 0, 0, 4), (equal, 2, 14, arch),
        (load, 0, 0, 0), (at_least, 14, 4, 0x40000000), (equal, 16, 5, 425),
        (at_least, 6, 7, nr_add_key), (at_least, 7, 16, nr_add_key + 3),
        (equal, 9, 8, nr_socket), (equal, 9, 15, nr_socketpair),
        (load, 0, 0, 16), (equal, 15, 11, 1), (equal, 15, 12, 2), (equal, 15, 13, 10), (equal, 15, 16, 16),
        (end, 0, 0, kill), (end, 0, 0, allow), (end, 0, 0, errno_97),
    ]
    return b"".join(
        struct.pack("<HBBI", code, max(0, yes - at - 1), max(0, no - at - 1), value)
        for at, (code, yes, no, value) in enumerate(lines)
    )


def memory_file(data: bytes) -> int:
    """A nameless file in RAM: it can hold a login. Some Python builds have no ``os.memfd_create``."""
    with tempfile.TemporaryFile(dir="/dev/shm") as stream:
        stream.write(data)
        stream.seek(0)
        return os.dup(stream.fileno())


def build_argv(launch: Launch, io_dir: Path, status_fd: int, fds: list[int]) -> list[str]:
    """Return the full command line. File descriptors it refers to are appended to *fds*."""
    def data(path: str, content: bytes) -> list[str]:
        fds.append(memory_file(content))
        return ["--ro-bind-data", str(fds[-1]), path]

    argv = [
        requirements(), "--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent", "--new-session",
        "--clearenv", "--hostname", "agent", "--cap-drop", "ALL", "--ro-bind", "/usr", "/usr",
    ]
    for name in ("bin", "sbin", "lib", "lib64"):
        if os.path.islink(f"/{name}"):
            argv += ["--symlink", f"usr/{name}", f"/{name}"]
        elif os.path.isdir(f"/{name}"):
            argv += ["--ro-bind", f"/{name}", f"/{name}"]
    argv += ["--proc", "/proc", "--dev", "/dev", "--size", str(1 << 26), "--tmpfs", "/dev/shm", "--remount-ro", "/dev"]
    for path, size in TMPFS.items():
        argv += ["--size", str(size), "--tmpfs", path]
    argv += ["--dir", "/work", "--ro-bind-try", "/etc/ssl", "/etc/ssl"]
    uid, gid = os.getuid(), os.getgid()
    for path, text in {
        "/etc/passwd": f"agent:x:{uid}:{gid}::{HOME}:/bin/sh\n",
        "/etc/group": f"agent:x:{gid}:\n",
        "/etc/hosts": "127.0.0.1 localhost\n",
        "/etc/nsswitch.conf": "passwd: files\ngroup: files\nhosts: files\n",
        **launch.files,
    }.items():
        argv += data(path, text.encode())
    argv += ["--ro-bind", str(INSIDE), "/agent/inside.py", "--ro-bind", str(io_dir), "/agent/io"]
    for source, target in launch.read_only:
        argv += ["--ro-bind", source, target]
    for name, value in environment(launch.env).items():
        argv += ["--setenv", name, value]
    fds.append(memory_file(seccomp_filter()))
    argv += ["--seccomp", str(fds[-1]), "--json-status-fd", str(status_fd)]
    return [*argv, "--remount-ro", "/", "--chdir", "/work", "--", "/usr/bin/python3", "-I", "/agent/inside.py"]


def environment(extra: Mapping[str, str]) -> dict[str, str]:
    return {
        "HOME": HOME, "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "LC_CTYPE": "C.UTF-8", "TERM": "dumb",
        "NO_COLOR": "1", "USER": "agent", "PWD": "/work", "HTTPS_PROXY": PROXY, "https_proxy": PROXY, "NO_PROXY": "",
        "SSL_CERT_FILE": "/etc/ssl/certs/ca-certificates.crt", **extra,
    }


def expected_mounts(read_only: Sequence[tuple[str, str]], files: Mapping[str, str]) -> list[str]:
    """Fixed mounts, requested ones, and host mounts that a recursive bind brings along."""
    with open("/proc/self/mountinfo", encoding="utf-8") as stream:
        host = [line.split()[4] for line in stream]
    out = set(MOUNTS) | set(files)
    system = [("/usr", "/usr"), *((f"/{n}", f"/{n}") for n in ("bin", "sbin", "lib", "lib64") if not os.path.islink(f"/{n}"))]
    for source, target in (*system, *read_only):
        out |= {target} | {target + mount[len(source):] for mount in host if mount.startswith(source + "/")}
    return sorted(out)


def namespaces(pid: int | str) -> dict[str, int]:
    return {name: os.stat(f"/proc/{pid}/ns/{name}").st_ino for name in ("pid", "net", "mnt", "ipc", "uts", "user")}


def processes_in(pid_namespace: int) -> list[int]:
    """Host pids that still live in the sandbox's pid namespace."""
    found = []
    for name in filter(str.isdigit, os.listdir("/proc")):
        try:
            if os.stat(f"/proc/{name}/ns/pid").st_ino == pid_namespace:
                found.append(int(name))
        except OSError:
            continue
    return found

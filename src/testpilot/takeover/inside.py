"""First process INSIDE the sandbox. Standard library only; bind-mounted as one file.

One JSON line on stdin is the plan, one JSON line on stdout is the probe report. The CLI
starts only after the literal line "go". Anything else ends the process with 97.
"""
import ctypes
import json
import os
import re
import socket
import sys
import threading

DEVICES = {"null", "zero", "full", "random", "urandom", "tty", "console", "ptmx", "pts", "shm",
           "fd", "stdin", "stdout", "stderr", "core"}


def reaches(family, address):
    try:
        with socket.socket(family, socket.SOCK_STREAM) as s:
            s.settimeout(2)
            s.connect(address)
            return True
    except OSError:
        return False


def creatable(family):
    """A refused family gives EAFNOSUPPORT; any other error means the kernel looked at it."""
    try:
        socket.socket(family, socket.SOCK_STREAM).close()
        return True
    except OSError as exc:
        return exc.errno != 97


def host_keyring():
    """The kernel's key store has no namespace of its own; keyctl must be refused (EAFNOSUPPORT here)."""
    number = {"x86_64": 250, "aarch64": 219}[os.uname().machine]
    libc = ctypes.CDLL(None, use_errno=True)
    return libc.syscall(number, 0, -3, 0) != -1 or ctypes.get_errno() != 97


def sees_process(marker):
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                if marker.encode() in f.read():
                    return True
        except OSError:
            pass
    return False


def egress_answer(path, target):
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(5)
            s.connect(path)
            s.sendall(f"CONNECT {target} HTTP/1.1\r\n\r\n".encode())
            return s.recv(200)
    except OSError:
        return b""


def writable(folder):
    probe = os.path.join(folder, ".probe")
    try:
        with open(probe, "w"):
            os.unlink(probe)
        return True
    except OSError:
        return False


def probe(plan):
    """True = blocked as required. Every value must be True or the agent is not started."""
    with open("/proc/self/mountinfo") as f:
        mounts = {line.split()[4] for line in f}
    with open("/proc/self/status") as f:
        status = f.read()
    report = {
        "host_process": not sees_process(plan["marker"]),
        "host_unix_socket": not reaches(socket.AF_UNIX, plan["unix_canary"]),
        "host_abstract_socket": not reaches(socket.AF_UNIX, "\0" + plan["marker"]),
        "host_loopback": not reaches(socket.AF_INET, ("127.0.0.1", plan["tcp_canary"])),
        "socket_families": not any(map(creatable, set(range(3, 46)) - {socket.AF_INET6, socket.AF_NETLINK})),
        "host_keyring": not host_keyring(),
        "network_interfaces": [name for _, name in socket.if_nameindex()] == ["lo"],
        "mount_table": sorted(mounts - set(plan["mounts"])) == [],
        "device_nodes": set(os.listdir("/dev")) <= DEVICES,
        "environment": set(os.environ) <= set(plan["env"]),
        "capabilities": re.search(r"^CapEff:\s*0+$", status, re.M) is not None,
        "read_only_root": not any(map(writable, ("/", "/usr", "/etc", "/work", "/agent", "/agent/io", "/dev"))),
        "nested_namespace": ctypes.CDLL(None).unshare(0x10000000) != 0,
        "egress_policy": b" 403 " in egress_answer(plan["egress"], "denied.invalid:443"),
        "hidden_paths": not any(map(os.path.lexists, plan["hidden"])),
    }
    return report


def pump(source, sink):
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            sink.sendall(data)
    except OSError:
        pass
    for s in (source, sink):
        try:
            s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def forward(listener, path):
    """127.0.0.1:3128 inside the sandbox to the egress proxy's socket outside."""
    while True:
        client, _ = listener.accept()
        upstream = socket.socket(socket.AF_UNIX)
        upstream.connect(path)
        for pair in ((client, upstream), (upstream, client)):
            threading.Thread(target=pump, args=pair, daemon=True).start()


def relay(path):
    """The CLI's only MCP server: stdio to the plugin's tool socket. No policy lives here."""
    tool = socket.socket(socket.AF_UNIX)
    tool.connect(path)

    def back():
        while True:
            data = tool.recv(65536)
            if not data:
                os._exit(0)
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()

    threading.Thread(target=back, daemon=True).start()
    while True:
        data = os.read(0, 65536)
        if not data:
            break
        tool.sendall(data)
    tool.shutdown(socket.SHUT_WR)
    threading.Event().wait(5)


def main():
    if sys.argv[1:2] == ["relay"]:
        return relay(sys.argv[2])
    import subprocess

    plan = json.loads(sys.stdin.readline())
    print(json.dumps(probe(plan)), flush=True)
    listener = socket.create_server(("127.0.0.1", 3128))
    threading.Thread(target=forward, args=(listener, plan["egress"]), daemon=True).start()
    if sys.stdin.readline() != "go\n":
        return 97
    return subprocess.call(plan["argv"], stdin=subprocess.DEVNULL)  # some CLIs wait for an open stdin


if __name__ == "__main__":
    sys.exit(main())

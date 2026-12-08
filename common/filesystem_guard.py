"""Run a command with only explicit persistent writes in a non-root Linux session."""

import ctypes
import errno
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys

CLONE_NEWNS = 0x00020000
CLONE_NEWIPC = 0x08000000
CLONE_NEWUSER = 0x10000000
CLONE_NEWPID = 0x20000000
MS_RDONLY = 1
MS_REMOUNT = 32
MS_BIND = 4096
MS_REC = 16384
MS_PRIVATE = 1 << 18
MOUNT_FLAGS = {"nosuid": 2, "nodev": 4, "noexec": 8, "nosymfollow": 256, "noatime": 1024,
               "nodiratime": 2048, "relatime": 1 << 21}


def mounts():
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        fields = line.split()
        point = re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), fields[4])
        yield Path(point), set(fields[5].split(","))


def mount(libc, path, flags, source=None, filesystem=None, data=None):
    if libc.mount(source, os.fsencode(path), filesystem, flags, data) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), path)


def drop_capabilities(libc, *, verify=False):
    # The setup has capabilities only in its new user namespace. Drop even
    # those capabilities before loading Bash, R, Nextflow or the user's script.
    for number in range(64):
        if libc.prctl(23, number, 0, 0, 0) == -1:  # PR_CAPBSET_READ
            if ctypes.get_errno() != errno.EINVAL:
                raise OSError("cannot inspect the namespace capability bounds")
            break
        if libc.prctl(24, number, 0, 0, 0) != 0:  # PR_CAPBSET_DROP
            raise OSError("cannot drop the namespace capability bounds")
    header = (ctypes.c_uint32 * 2)(0x20080522, 0)
    empty_capabilities = (ctypes.c_uint32 * 6)()
    if libc.capset(header, empty_capabilities) != 0:
        raise OSError("cannot clear the namespace capabilities")
    if verify:
        status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
        if (status["NoNewPrivs"].strip() != "1"
                or any(int(status[key], 16) for key in ("CapEff", "CapPrm", "CapBnd", "CapInh", "CapAmb"))):
            raise OSError("unexpected privileges in the isolated process")


def isolate(writable, private_tmp, directory, command):
    uid, gid = os.geteuid(), os.getegid()
    if not uid or not gid:
        raise ValueError("filesystem isolation must run as a non-root account")
    libc = ctypes.CDLL(None, use_errno=True)
    libc.mount.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_ulong, ctypes.c_char_p]
    if (libc.prctl(38, 1, 0, 0, 0) != 0
            or libc.unshare(CLONE_NEWUSER | CLONE_NEWNS | CLONE_NEWPID | CLONE_NEWIPC) != 0):
        error = ctypes.get_errno()
        raise OSError(error, "cannot create private Linux namespaces: " + os.strerror(error))
    Path("/proc/self/uid_map").write_text(f"{uid} {uid} 1")
    Path("/proc/self/setgroups").write_text("deny")
    Path("/proc/self/gid_map").write_text(f"{gid} {gid} 1")
    if os.getuid() != uid or os.getgid() != gid:
        raise OSError("filesystem isolation changed the account")
    mount(libc, "/", MS_REC | MS_PRIVATE)
    current = {path: flags for path, flags in mounts()}
    writable = {Path(path) for path in writable}
    for path in writable:
        if (path == Path("/") or path.resolve(strict=True) != path or not path.is_dir()
                or any(child != path and child.is_relative_to(path) for child in current)):
            raise ValueError(f"write scope contains a link or a nested mount: {path}")
        mount(libc, path, MS_BIND, os.fsencode(path))
    for path, flags in sorted(current.items(), key=lambda item: -len(item[0].parts)):
        if path in writable or "ro" in flags:
            continue
        preserved = sum(value for flag, value in MOUNT_FLAGS.items() if flag in flags)
        mount(libc, path, MS_BIND | MS_REMOUNT | MS_RDONLY | preserved)
    if private_tmp:
        if any(path.is_relative_to("/tmp") for path in writable):
            raise ValueError("private temporary mount overlaps an approved write scope")
        mount(libc, "/tmp", 2 | 4, b"tmpfs", b"tmpfs", b"mode=1777,size=64m")
        writable.add(Path("/tmp"))
    # statvfs reports the effective mount even when a mountpoint has layers.
    for path in {item[0] for item in mounts()}:
        if path in writable:
            if os.statvfs(path).f_flag & os.ST_RDONLY:
                raise OSError(f"approved write scope is read-only: {path}")
        elif not os.statvfs(path).f_flag & os.ST_RDONLY:
            raise OSError(f"unexpected writable mount in the analysis process: {path}")

    child_pid = os.fork()
    if child_pid:
        def forward(signum, _frame):
            try:
                os.kill(child_pid, signum)
            except ProcessLookupError:
                pass

        signal.signal(signal.SIGTERM, forward)
        signal.signal(signal.SIGINT, forward)
        drop_capabilities(libc)
        return os.waitstatus_to_exitcode(os.waitpid(child_pid, 0)[1])

    # The first process in the new PID namespace replaces the inherited
    # /proc and reaps the command. Other Pod sessions are outside this namespace.
    try:
        if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0:  # PR_SET_PDEATHSIG
            raise OSError("cannot bind the isolated command to its launcher")
        mount(libc, "/proc", MS_RDONLY | 2 | 4 | 8, b"proc", b"proc")
        drop_capabilities(libc, verify=True)
        os.chdir(directory)
        process = subprocess.Popen(command)

        def stop(signum, _frame):
            process.send_signal(signum)

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        return process.wait()
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 125


def isolated_command(writable, private_tmp, directory, command):
    source = sys.modules[__name__]._launcher_source
    return [sys.executable, "-I", "-S", "-B", "-c", source,
            json.dumps([list(map(str, writable)), private_tmp, str(directory), command])]


if __name__ == "__main__":
    try:
        result = isolate(*json.loads(sys.argv[1]))
    except (OSError, ValueError) as error:
        sys.exit(f"ERROR: {error}")
    sys.exit(result if result >= 0 else 128 - result)

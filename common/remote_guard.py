"""Run inside a Linux container. The local launcher passes the request as JSON."""
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_identity(user, home, uid, gid, require_passwd):
    require(0 < uid == os.getuid() == os.geteuid() and 0 < gid == os.getgid() == os.getegid(),
            "container effective and real UID/GID must match its declared non-root identity")
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
    require(status.get("NoNewPrivs", "").strip() == "1"
            and status.get("Seccomp", "").strip() == "2"
            and all(int(status.get(key, "1"), 16) == 0
                    for key in ("CapEff", "CapPrm", "CapAmb", "CapBnd", "CapInh")),
            "container lacks seccomp/no-new-privileges or has Linux capabilities")
    try:
        account = pwd.getpwuid(uid)
    except KeyError:
        require(not require_passwd, "selected Pod does not resolve the declared UID")
    else:
        require(account.pw_name == user and account.pw_dir == str(home),
                "container UID does not resolve to the authenticated cluster account and home")


def under(path, base):
    return path == base or base in path.parents


def write_directory(path, uid, *, create=False, missing_ok=False, private_tmp=False):
    """Check each component before allowing mkdir, including under a sticky /tmp."""
    path = Path(path)
    require(path.is_absolute() and ".." not in path.parts, "invalid writable path")
    require(path != Path("/"), "writable path cannot be filesystem root")
    current = Path("/")
    for part in path.parts[1:]:
        current /= part
        try:
            entry = current.lstat()
        except FileNotFoundError:
            if not create:
                require(missing_ok and os.access(current.parent, os.W_OK | os.X_OK),
                        f"cannot create directory {current}")
                return
            try:
                current.mkdir(mode=0o700)
            except FileExistsError:
                pass
            entry = current.lstat()
        require(stat.S_ISDIR(entry.st_mode), f"writable path has a symlink or non-directory: {current}")
        approved_tmp = current == Path("/tmp") and (private_tmp or
                                                    (entry.st_uid == 0 and entry.st_mode & stat.S_ISVTX))
        require(entry.st_uid in (uid, 0) and (not entry.st_mode & 0o022 or approved_tmp),
                f"unsafe owner or permissions on writable path component: {current}")
    require(entry.st_uid == uid and os.access(path, os.W_OK | os.X_OK),
            f"directory must be writable and owned by the cluster account: {path}")


def mount_table():
    mounts = []
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        fields = line.split()
        path = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[4])
        mounts.append((Path(path), "ro" in fields[5].split(",")))
    return mounts


def read_only(path, mounts):
    """Check the effective mount and any mounts nested under the shared tree."""
    path = path.resolve(strict=True)
    covering = [point for point, _ in mounts if under(path, point)]
    require(covering, f"cannot determine covering mount for {path}")
    deepest = max(covering, key=lambda point: len(point.parts))
    require(os.statvfs(path).f_flag & os.ST_RDONLY and
            all(ro for point, ro in mounts if point == deepest or under(point, path)),
            f"shared path needs an enforced read-only mount: {path}")
    require(os.access(path, os.R_OK | (os.X_OK if path.is_dir() else 0)), f"cannot read {path}")
    return path


def check_input_tree(source, mounts, check=None):
    (check or read_only)(source, mounts)

    def fail(error):
        raise error

    for folder, dirs, files in os.walk(source, onerror=fail):
        for name in dirs + files:
            path = Path(folder) / name
            if path.is_symlink():
                target = path.resolve(strict=True)
                require(under(target, source), f"input link leaves its read-only tree: {path}")


def checked_tree(root, allowed, readonly_inputs, uid):
    """Validate an existing mutable tree, including Nextflow's staged links."""
    def walk_error(error):
        raise error

    if not root.exists():
        return
    for folder, dirs, files in os.walk(root, followlinks=False, onerror=walk_error):
        for name in dirs + files:
            path = Path(folder) / name
            entry = path.lstat()
            require(entry.st_uid == uid, f"another account owns an entry in the writable tree: {path}")
            if stat.S_ISLNK(entry.st_mode):
                target = path.resolve()
                require(any(under(target, base) for base in allowed + readonly_inputs),
                        f"symlink leaves the declared work, results or input paths: {path}")
                if name in dirs:
                    dirs.remove(name)
                continue
            require(not entry.st_mode & 0o022, f"another account can modify {path}")
            require(stat.S_ISDIR(entry.st_mode) or
                    (stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1),
                    f"writable tree contains a special file or a hard link: {path}")


def hashes(code, files, mounts, env, shared_path):
    head = subprocess.run(
        ["/usr/bin/git", "--no-optional-locks", "-c", f"safe.directory={code}",
         "-C", str(code), "rev-parse", "HEAD"], env=env,
        capture_output=True, text=True, check=False,
    )
    checksums = {}
    for name in files:
        path = shared_path(code / name, mounts)
        require(under(path, code) and path.is_file(), f"invalid pipeline source file: {name}")
        sha256 = hashlib.sha256()
        with path.open("rb") as file:
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                sha256.update(chunk)
        checksums[name] = sha256.hexdigest()
    return {"git_head": head.stdout.strip() if head.returncode == 0 else "none", "files": checksums}


def environment(cfg, runtime):
    user = cfg["LAB_CLUSTER_USER"]
    # Inherit no Bash startup code, language search paths, or caller-provided cache paths.
    path = [str(Path(cfg["LAB_NEXTFLOW"]).parent), cfg["LAB_CONDA_BIN"],
            "/usr/local/bin", "/usr/bin", "/bin"]
    env = {
        "USER": user, "LOGNAME": user, "HOME": cfg["LAB_HOME"], "PATH": ":".join(dict.fromkeys(path)),
        "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1", "R_HISTFILE": "/dev/null",
        "R_ENVIRON_USER": "/dev/null", "R_PROFILE_USER": "/dev/null",
        "TMPDIR": str(runtime / "tmp"), "XDG_CACHE_HOME": str(runtime / "cache"),
        "XDG_CONFIG_HOME": str(runtime / "config"), "NXF_HOME": str(runtime / "nextflow"),
        "NXF_BASE": str(runtime / "atac-nextflow"),
        "NEXTFLOW_RUNTIME_ROOT": str(runtime / "cutrun-nextflow"),
        "CONDA_PKGS_DIRS": str(runtime / "conda-pkgs"),
        "R_USER_CACHE_DIR": str(runtime / "cache/R"),
        "MPLCONFIGDIR": str(runtime / "cache/matplotlib"),
        "RNASEQ_MSIGDB_CACHE": str(runtime / "cache/msigdb"),
        "RNASEQ_GENE_ANNO_CACHE": str(runtime / "cache/gene_anno"),
        "RNASEQ_ENV": cfg["LAB_UPSTREAM_ENV"], "DOWNSTREAM_ENV": cfg["LAB_DOWNSTREAM_ENV"],
        "REF_BASE": cfg["LAB_REFERENCE"], "CONDA_BASE": cfg["LAB_CONDA_ROOT"],
    }
    for key in ("LAB_HOME", "LAB_WORK_ROOT", "LAB_RESULTS_ROOT", "LAB_SCRATCH", "LAB_REFERENCE"):
        env[key] = cfg[key]
    return env


def exec_shell(script, env):
    args = ["/bin/bash", "--noprofile", "--norc"]
    args.extend(["-c", script] if script is not None else ["-s"])
    os.execve(args[0], args, env)


def ssh_identity(user, home, pod):
    import ctypes
    uid, gid = os.getuid(), os.getgid()
    require(os.uname().nodename == pod, "SSH reached a different Pod; check the port forward")
    require(uid == os.geteuid() > 0 and gid == os.getegid() > 0 and 0 not in os.getgroups(),
            "SSH requires a non-root account")
    account = pwd.getpwuid(uid)
    require(account.pw_name == user and account.pw_dir == str(home) and account.pw_gid == gid,
            "SSH account does not match authenticated user")
    # PR_SET_NO_NEW_PRIVS is inherited by child processes.
    require(ctypes.CDLL(None).prctl(38, 1, 0, 0, 0) == 0, "cannot disable privilege escalation")
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
    require(status["NoNewPrivs"].strip() == "1" and
            all(int(status[key], 16) == 0 for key in ("CapEff", "CapPrm", "CapAmb", "CapInh")),
            "unexpected SSH process capabilities")
    return uid, gid


def readable(path, mounts):
    path = path.resolve(strict=True)
    require(os.access(path, os.R_OK | (os.X_OK if path.is_dir() else 0)), f"cannot read {path}")
    return path


def main(request):
    cfg = request["cfg"]
    user = cfg["LAB_CLUSTER_USER"]
    home = Path(cfg["LAB_HOME"])
    mode = request["mode"]
    shared_path = read_only
    if request.get("ssh_pod") and mode != "gpu":
        uid, gid = ssh_identity(user, home, request["ssh_pod"])
        shared_path = readable
    else:
        uid, gid = request["uid"], request["gid"]
        verify_identity(user, home, uid, gid, require_passwd=mode != "gpu")
    os.umask(0o077)
    write_dir = partial(write_directory, uid=uid, private_tmp=request.get("private_tmp", False))
    write_dir(home)
    if mode == "identity":
        print(json.dumps({"uid": uid, "gid": gid}))
        return
    work = Path(cfg["LAB_WORK_ROOT"])
    results = Path(cfg["LAB_RESULTS_ROOT"])
    scratch = Path(cfg["LAB_SCRATCH"])
    mount_info = mount_table()

    for key in ("LAB_CONDA_BIN", "LAB_NEXTFLOW"):
        tool_dir = Path(cfg[key])
        if key == "LAB_NEXTFLOW":
            tool_dir = tool_dir.parent
        if tool_dir.exists() and mode != "gpu":
            shared_path(tool_dir, mount_info)
    if mode in {"check", "shell"}:
        shared = [Path(cfg[key]) for key in ("LAB_CODE_RNA", "LAB_CODE_CUT", "LAB_CODE_ATAC",
                                           "LAB_CONDA_ROOT", "LAB_REFERENCE", "LAB_NEXTFLOW")]
        for path in shared:
            if mode == "check" or path.exists() or path.is_symlink():
                shared_path(path, mount_info)
        for path in (work, results, scratch):
            write_dir(path, missing_ok=True)
        if mode == "check":
            for key, exe in (("LAB_UPSTREAM_ENV", "STAR"), ("LAB_DOWNSTREAM_ENV", "Rscript"),
                             ("LAB_CHIPSEQ_ENV", "bowtie2")):
                path = shared_path(Path(cfg[key]) / "bin" / exe, mount_info)
                require(os.access(path, os.X_OK), f"cannot execute {path}")
            require(os.access(cfg["LAB_NEXTFLOW"], os.X_OK), f"cannot execute {cfg['LAB_NEXTFLOW']}")
            for bundle in ("hg38", "mm39"):
                shared_path(Path(cfg["LAB_REFERENCE"]) / "CUTnRUN" / f"{bundle}_20261102_v1/reference_bundle.json",
                          mount_info)
            if not request.get("ssh_pod"):
                write_dir(Path("/tmp") / user / "nextflow", missing_ok=True)
            else:
                print("SSH login verified. Shared paths checked for readability only.", file=sys.stderr)
            print("REMOTE_ENV_READY")
            return
        runtime = scratch / "shell"
        write_dir(runtime, missing_ok=True)
        checked_tree(runtime, [runtime], [], uid)
        prepare_runtime(runtime, write_dir)
        os.chdir(home)
        exec_shell(request["script"], environment(cfg, runtime))

    if mode == "gpu":
        launch = Path(request["launch"])
        require(under(launch, work) and launch != work, "Job workdir must be below LAB_WORK_ROOT")
        runtime = scratch / "gpu" / request["name"]
        write_dir(launch)
        readonly = [read_only(Path(path), mount_info) for path in request["readonly_mounts"]]
        checked_tree(launch, [launch], readonly, uid)
        write_dir(runtime, missing_ok=True)
        checked_tree(runtime, [runtime], [], uid)
        prepare_runtime(runtime, write_dir)
        os.chdir(launch)
        env = environment(cfg, runtime)
        for name in ("PATH", "LD_LIBRARY_PATH"):
            directories = []
            for value in os.environ.get(name, "").split(os.pathsep):
                if not value or not Path(value).is_absolute() or not Path(value).is_dir():
                    continue
                try:
                    directories.append(str(read_only(Path(value), mount_info)))
                except ValueError:
                    continue
            if directories:
                env[name] = os.pathsep.join(dict.fromkeys(directories))
        for name in ("CUDA_VISIBLE_DEVICES", "NVIDIA_VISIBLE_DEVICES", "NVIDIA_DRIVER_CAPABILITIES"):
            if name in os.environ:
                env[name] = os.environ[name]
        exec_shell(request["script"], env)

    code = shared_path(Path(request["code"]), mount_info)
    env = environment(cfg, scratch / "probe")
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    current = hashes(code, request["files"], mount_info, env, shared_path)
    if mode == "hashes":
        print(json.dumps(current))
        return
    require(current == request["expected"], "pipeline changed during this operation")
    script = shared_path(code / request["argv"][0], mount_info)
    require(script.is_file() and under(script, code), "entrypoint must be within the read-only pipeline")
    command = ["/bin/bash", "--noprofile", "--norc", str(script), *request["argv"][1:]]
    if mode == "help":
        os.chdir(code)
        os.execve(command[0], [*command, "--help"], env)

    require(mode in {"plan", "pipeline"}, "unknown guard operation")
    environments = {
        "rnaseq": ("LAB_UPSTREAM_ENV", "LAB_DOWNSTREAM_ENV"),
        "cutrun": ("LAB_CHIPSEQ_ENV", "LAB_DOWNSTREAM_ENV"),
        "atac": ("LAB_CHIPSEQ_ENV",),
    }
    for key in ("LAB_CONDA_ROOT", "LAB_REFERENCE", "LAB_NEXTFLOW", *environments[request["pipeline"]]):
        shared_path(Path(cfg[key]), mount_info)
    launch = Path(request["launch"])
    digest = hashlib.sha256(request["output"].encode()).hexdigest()[:20]
    runtime = scratch / request["pipeline"] / digest
    mutable = [Path(path) for path in request["write"]]
    require(all(under(path, work) or under(path, results) for path in [*mutable, launch]),
            "writes must be within the configured work or results roots")
    # The RNA wrapper also uses /tmp/<user>/nextflow directly.
    legacy = Path("/tmp") / user / "nextflow"
    caches = [runtime, launch] + ([legacy] if request["pipeline"] == "rnaseq" else [])
    readers = []
    for name, kind in request["reads"]:
        source = Path(name).resolve(strict=True)
        own = kind == "fastq" and under(source, home)
        if own:
            require(not any(under(source, directory) or under(directory, source)
                            for directory in mutable + caches),
                    f"input overlaps writable output or cache: {source}")
        else:
            permitted = [Path(cfg["LAB_REFERENCE"]).resolve(strict=True)]
            if kind == "fastq":
                permitted.append(Path("/mnt/data1/lanPublic/input").resolve())
            require(any(under(source, root) for root in permitted), f"input is outside approved read paths: {source}")
            if kind != "fastq":
                shared_path(source, mount_info)
        if kind == "fastq":
            check_input_tree(source, mount_info, shared_path)
        require(source.is_dir() if kind == "fastq" else source.is_file(), f"invalid {kind} input: {source}")
        require(os.access(source, os.R_OK), f"cannot read input: {source}")
        readers.append(source)
    # Check scopes before the first mkdir. Links to the declared inputs are allowed
    # for Nextflow staging. SSH mode relies on storage permissions for immutability.
    roots = list(dict.fromkeys(mutable + caches))
    for root in roots:
        write_dir(root, missing_ok=True)
    for root in roots:
        if not any(other != root and under(root, other) for other in roots):
            checked_tree(root, roots, [code, *readers], uid)
    if mode == "plan":
        return
    for root in roots:
        write_dir(root, create=True)
    prepare_runtime(runtime, write_dir)
    os.chdir(launch)
    os.execve(command[0], command, environment(cfg, runtime))


def prepare_runtime(runtime, write_dir):
    for subdir in ("tmp", "cache", "config", "nextflow", "conda-pkgs", "cache/R",
                   "cache/matplotlib", "cache/msigdb", "cache/gene_anno"):
        write_dir(runtime / subdir, create=True)


if __name__ == "__main__":
    try:
        main(json.loads(sys.argv[1]))
    except (ValueError, OSError, KeyError, RuntimeError) as error:
        sys.exit(f"ERROR: {error}")

"""Run inside a Linux container. The local launcher passes the request as JSON."""
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
import subprocess
import sys
import tempfile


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


def overlap(one, other):
    return under(one, other) or under(other, one)


def protect_shared(destination, cfg):
    dest = destination.resolve()
    roots = ("LAB_CODE_RNA", "LAB_CODE_CUT", "LAB_CODE_ATAC", "LAB_REFERENCE", "LAB_CONDA_ROOT",
             "LAB_UPSTREAM_ENV", "LAB_DOWNSTREAM_ENV", "LAB_CHIPSEQ_ENV", "LAB_CONDA_BIN")
    shared = [Path(cfg[key]).resolve() for key in roots]
    shared.extend([Path(cfg["LAB_NEXTFLOW"]).resolve().parent,
                   Path(cfg["LAB_CODE_ROOT"]).resolve() / ".cache/rnaseq/gene_anno"])
    for path in shared:
        require(not overlap(dest, path), f"project destination overlaps a shared resource: {path}")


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


def checked_tree(root, allowed, readonly_inputs, uid, staged_at=None):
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
                staged = staged_at is None or under(path, staged_at)
                require(any(under(target, base) for base in allowed)
                        or (staged and any(under(target, base) for base in readonly_inputs)),
                        f"symlink leaves the declared work, results or input paths: {path}")
                if name in dirs:
                    dirs.remove(name)
                continue
            require(not entry.st_mode & 0o022, f"another account can modify {path}")
            require(stat.S_ISDIR(entry.st_mode) or
                    (stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1),
                    f"writable tree contains a special file or a hard link: {path}")


def checksum(path):
    sha256 = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            sha256.update(chunk)
    return sha256.hexdigest()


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
        checksums[name] = checksum(path)
    return {"git_head": head.stdout.strip() if head.returncode == 0 else "none", "files": checksums}


def environment(cfg, runtime):
    user = cfg["LAB_CLUSTER_USER"]
    # Inherit no Bash startup code, language search paths, or caller-provided cache paths.
    path = [str(Path(cfg["LAB_NEXTFLOW"]).parent), cfg["LAB_CONDA_BIN"],
            "/usr/local/bin", "/usr/bin", "/bin"]
    env = {
        "USER": user, "LOGNAME": user, "HOME": cfg["LAB_HOME"], "PATH": ":".join(dict.fromkeys(path)),
        "LANG": "C.UTF-8", "TZ": "UTC", "PYTHONDONTWRITEBYTECODE": "1", "R_HISTFILE": "/dev/null",
        "R_ENVIRON_USER": "/dev/null", "R_PROFILE_USER": "/dev/null",
        "TMPDIR": str(runtime / "tmp"), "XDG_CACHE_HOME": str(runtime / "cache"),
        "XDG_CONFIG_HOME": str(runtime / "config"), "NXF_HOME": str(runtime / "nextflow"),
        "NXF_BASE": str(runtime / "atac-nextflow"),
        "NEXTFLOW_RUNTIME_ROOT": str(runtime / "cutrun-nextflow"),
        "CONDA_PKGS_DIRS": str(runtime / "conda-pkgs"),
        "R_USER_CACHE_DIR": str(runtime / "cache/R"),
        "MPLCONFIGDIR": str(runtime / "cache/matplotlib"),
        "RNASEQ_MSIGDB_CACHE": str(runtime / "cache/msigdb"),
        "MSIGDB_CACHE_DIR": str(runtime / "cache/msigdb"),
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


def run_shell(request, home, scratch, write_dir, uid):
    cfg = request["cfg"]
    if not request.get("project"):
        require(request["script"] in {"id", "id -u", "id -un", "pwd", "id && pwd", "uname -n", "date -u"},
                "unplanned shell execution")
        os.chdir(home)
        exec_shell(request["script"], environment(cfg, scratch / "shell"))
    project = Path(request["project"])
    require(project != home and under(project, home), "shell project must be below your home")
    protect_shared(project, cfg)
    write_dir(project)
    script = request["script"] if request["script"] is not None else sys.stdin.read(65537)
    require(0 < len(script) <= 65536 and "\0" not in script, "invalid shell script")
    runtime = project / "_automation/skills/shell"
    plan = {"project": str(project), "target": request["target"], "uid": uid,
            "script": script, "private_runtime": str(runtime)}
    approval = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
    if request.get("plan"):
        print(json.dumps(dict(plan, plan_id=approval), indent=2, ensure_ascii=False))
        return 0
    require(request.get("confirm") == approval, "shell plan changed or was not confirmed")
    write_dir(runtime, missing_ok=True)
    checked_tree(runtime, [runtime], [], uid)
    prepare_runtime(runtime, write_dir)
    os.chdir(project)
    exec_shell(script, environment(cfg, runtime))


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


def cache_sources(cfg, runtime, species, gtf, mounts, shared_path):
    reference = Path(cfg["LAB_REFERENCE"])
    annotation_name = None
    if gtf.is_file():
        from datetime import datetime, timezone
        metadata = gtf.stat()
        modified = datetime.fromtimestamp(metadata.st_mtime, timezone.utc).strftime("%Y%m%d_%H%M%S")
        annotation_name = f"{gtf.name}_{metadata.st_size}_{modified}.rds"
    db = "Hs" if species == "hg38" else "Mm"
    caches = {
        "msigdb": (reference / "msigdb_cache",
                   re.compile(rf"msigdb\.[0-9][0-9A-Za-z.-]*\.{db}\.[A-Za-z0-9_.-]+\.rds")),
        "gene_anno": (Path(cfg["LAB_CODE_ROOT"]) / ".cache/rnaseq/gene_anno",
                      re.compile(re.escape(annotation_name)) if annotation_name else None),
    }
    seeds = []
    for category, (root, pattern) in caches.items():
        if not pattern or not root.is_dir() or not os.access(root, os.R_OK | os.X_OK):
            continue
        root = shared_path(root, mounts)
        for source in sorted(root.iterdir()):
            if not pattern.fullmatch(source.name) or source.is_symlink() or not source.is_file():
                continue
            dest = runtime / "cache" / category / source.name
            if dest.exists():
                continue
            source = shared_path(source, mounts)
            require(under(source, root), "cache file is outside the shared cache directory")
            seeds.append({"source": str(source), "destination": str(dest), "sha256": checksum(source)})
    return seeds


def seed_caches(seeds):
    for seed in seeds:
        source, destination = Path(seed["source"]), Path(seed["destination"])
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as data:
            require(stat.S_ISREG(os.fstat(data.fileno()).st_mode), "cache source ceased to be a regular file")
            with tempfile.NamedTemporaryFile(prefix=".cache-", dir=destination.parent, delete=False) as copy:
                temporary = Path(copy.name)
                try:
                    shutil.copyfileobj(data, copy)
                    copy.flush()
                    require(checksum(temporary) == seed["sha256"], f"shared cache changed: {source}")
                    os.link(temporary, destination)
                finally:
                    temporary.unlink()


def design_files(project, pipeline):
    files = {
        "rnaseq": ("condition.csv", "contrast.csv", "_automation/inputs/samplesheet.csv"),
        "cutrun": ("_automation/inputs/manifest.csv", "manifest/resolved_manifest.csv",
                   "manifest/effective_settings.json", "manifest/comparison_panels.json",
                   "manifest/peak_comparison.json", "manifest/locus_atlas.json"),
        "atac": ("_automation/inputs/samplesheet.csv", "_automation/inputs/contrasts.csv"),
    }
    return {name: checksum(project / name) for name in files[pipeline] if (project / name).is_file()}


def old_atac_launch(project, runtime, cfg, species):
    # Prior Skill versions used a stable digest of the result path, while
    # the standalone wrapper uses the account's Nextflow scratch directory.
    key = f"atac_{species}_{hashlib.md5(str(project).encode()).hexdigest()[:12]}"
    new = runtime / "atac-nextflow/launch" / key
    if (new / ".nextflow/history").is_file():
        return None
    digest = hashlib.sha256(str(project).encode()).hexdigest()[:20]
    previous = Path(cfg["LAB_SCRATCH"]) / "atac" / digest / "atac-nextflow"
    native = Path("/tmp") / cfg["LAB_CLUSTER_USER"] / "nextflow"
    candidates = [root / "launch" / key for root in (previous, native)]
    available = [path for path in candidates if (path / ".nextflow/history").is_file()]
    require(len(available) < 2, "multiple ATAC resume histories exist; ask the maintainer to identify the correct run")
    return available[0] if available else None


def declared_inputs(request, home, destinations, mounts, shared_path):
    cfg = request["cfg"]
    readers = []
    for name, kind in request["reads"]:
        source = Path(name).resolve(strict=True)
        own = kind == "fastq" and under(source, home)
        require(not any(overlap(source, path) for path in destinations),
                f"input overlaps writable output or cache: {source}")
        if not own:
            permitted = [Path(cfg["LAB_REFERENCE"]).resolve(strict=True)]
            if kind == "fastq":
                permitted.append(Path("/mnt/data1/lanPublic/input").resolve())
            require(any(under(source, root) for root in permitted), f"input is outside approved read paths: {source}")
        if kind == "fastq":
            require(source.is_dir(), f"invalid FASTQ directory: {source}")
            check_input_tree(source, mounts, shared_path)
        else:
            require(shared_path(source, mounts).is_file(), f"invalid reference bundle: {source}")
        readers.append(source)
    return readers


def rna_downstream_arguments(cfg, project, species, mounts, shared_path):
    annotation = {
        "hg38": "human_hg38/gencode.v49.primary_assembly.annotation.gtf",
        "mm10": "mouse_mm10/gencode.vM25.primary_assembly.annotation.gtf",
        "mm39": "mouse_mm39/gencode.vM38.primary_assembly.annotation.gtf",
    }[species]
    reference = Path(cfg["LAB_REFERENCE"])
    gtf = shared_path(reference / annotation, mounts)
    te = shared_path(reference / "TE_GTF" / f"{species}_te_annotation.tsv", mounts)
    design = [project / "condition.csv", project / "contrast.csv"]
    for path in design:
        require(path.is_file() and path.resolve() == path, f"missing owned design file: {path}")
    return ["--tx2gene-path", str(gtf), "--te-annotation-tsv", str(te),
            "--sample-table", str(design[0]), "--contrast-file", str(design[1]),
            "--msigdb-allow-download", "false"], gtf, [gtf, te]


def pipeline_execution(request, command, code, home, uid, mounts, shared_path, write_dir):
    from project_runtime import active, checked_lock, file_stamp, plan_id, records, start

    cfg = request["cfg"]
    pipeline, action = request["pipeline"], request["action"]
    options, target = request["options"], request["target"]
    project = Path(request["output"])
    require(project != home and under(project, home), "results must be a project directory below your home")
    protect_shared(project, cfg)
    write_dir(project, missing_ok=True)
    exists = project.is_dir()
    require(not exists or request["use_existing"],
            "project already exists; inspect it and plan with --use-existing for an approved reuse")
    require(exists or action not in ("downstream", "render-report") and not options.get("resume"),
            "this action needs an existing project")
    automation = project / "_automation"
    managed = automation / "skills"
    runtime = managed / "runtime"
    work = Path(options.get("work", automation / "work")) if pipeline != "rnaseq" else automation / "work"
    plots = Path(options.get("plots", project / "plots")) if pipeline == "rnaseq" else project
    legacy = []
    atac_launch = None
    legacy_marker = None
    rna_downstream = pipeline == "rnaseq" and action == "downstream"
    if pipeline == "rnaseq" and not rna_downstream:
        nf = Path("/tmp") / cfg["LAB_CLUSTER_USER"] / "nextflow"
        legacy = [nf / "home", nf / "launch" / project.name]
        for path in legacy:
            write_dir(path, missing_ok=True)
            checked_tree(path, [path], [], uid)
        legacy_marker = legacy[-1] / ".med-lab-project"
        if legacy_marker.exists():
            require(legacy_marker.is_file() and not legacy_marker.is_symlink()
                    and legacy_marker.read_text().strip() == str(project),
                    "another project with this name owns the RNA Nextflow launch directory")
        elif legacy[-1].is_dir() and any(legacy[-1].iterdir()):
            require(exists and request["use_existing"],
                    "RNA Nextflow launch name already exists; choose a distinct result directory name")
    if pipeline == "atac" and action == "run" and options.get("resume"):
        atac_launch = old_atac_launch(project, runtime, cfg, options["species"])
        if atac_launch:
            write_dir(atac_launch)
            checked_tree(atac_launch, [atac_launch], [], uid)
            legacy.append(atac_launch)
    for path in (work, plots, managed):
        require(under(path, project), f"unexpected path outside the result project: {path}")
        write_dir(path, missing_ok=True)
    for role in ("work", "plots"):
        if role in options:
            value = Path(options[role])
            require(under(value, project) and not any(overlap(value, path) for path in
                    (managed, automation / "inputs", automation / "logs")),
                    f"--{role} overlaps another project component")
    readers = declared_inputs(request, home, [project, *legacy], mounts, shared_path)
    seeds = []
    if rna_downstream:
        extras, gtf, refs = rna_downstream_arguments(cfg, project, options["species"], mounts, shared_path)
        functions = shared_path(code / "rnaseq-downstream/rnaseq-function.R", mounts)
        require(under(functions, code), "RNA downstream helper leaves the pipeline")
        source = functions.read_text()
        project_cache_only = 'Sys.getenv("RNASEQ_PROJECT_CACHE_ONLY", unset = "0") == "1"' in source
        personal_fallback = home / ".cache/R/msigdbr"
        require(project_cache_only or not os.access(personal_fallback, os.W_OK)
                or not any(personal_fallback.glob("msigdb.*.rds")),
                f"RNA would be able to write legacy sidecars outside the project: {personal_fallback}. "
                "Use a read-only mount or ask the maintainer to disable that upstream fallback.")
        command = [*command, *extras, "--msigdb-cache-dir", str(runtime / "cache/msigdb")]
        readers.extend(refs)
        if not request.get("skip_shared_cache"):
            seeds = cache_sources(cfg, runtime, options["species"], gtf, mounts, shared_path)
    checked_tree(project, [project], [code, *readers, Path(cfg["LAB_REFERENCE"]).resolve()], uid, staged_at=work)
    history = records(project)
    require(all(row["plan"]["pipeline"] == pipeline for row in history),
            "this result directory already contains a different Skill-managed pipeline")
    require(not any(active(record, target) for record in history), "an analysis is already active for this project")
    plan = {
        "pipeline": pipeline, "action": action, "account": cfg["LAB_CLUSTER_USER"], "uid": uid,
        "target": target, "code": str(code), "version": request["expected"], "argv": command[2:],
        "results": str(project), "existing_project": exists, "project_revision": file_stamp(project),
        "previous_run": history[-1]["run_id"] if history else None,
        "reads": [str(path) for path in readers], "design_sha256": design_files(project, pipeline),
        "work": str(work), "plots": str(plots),
        "native_logs": str(automation / "logs"), "run_records": str(managed / "runs"),
        "private_runtime": str(runtime), "extra_write_paths": [str(path) for path in legacy],
        "cache_seeds": seeds, "options": options,
        "effects": ("Pipeline may replace derived outputs and clear its own temporary files."
                    if exists else "Create a new project and its pipeline outputs."),
    }
    if request["mode"] == "plan":
        print(json.dumps(dict(plan, plan_id=plan_id(plan)), indent=2, ensure_ascii=False))
        return 0
    require(request.get("confirm") == plan_id(plan),
            "plan changed or was not confirmed; obtain and approve a new plan")
    if not exists:
        write_dir(project.parent, create=True)
        project.mkdir(mode=0o700)
    write_dir(managed, create=True)
    lock = checked_lock(managed / "active.lock")
    try:
        require(records(project) == history, "another analysis changed this project after planning")
        checked_tree(project, [project], [code, *readers, Path(cfg["LAB_REFERENCE"]).resolve()], uid, staged_at=work)
        require(design_files(project, pipeline) == plan["design_sha256"], "project design changed after planning")
        for path in (managed / "runs", runtime):
            write_dir(path, create=True)
        if action == "init":
            write_dir(runtime / "tmp", create=True)
        else:
            prepare_runtime(runtime, write_dir)
        seed_caches(seeds)
        env = environment(cfg, runtime)
        if atac_launch:
            env["NF_LAUNCH_DIR"] = str(atac_launch)
        if rna_downstream:
            # The R entrypoint receives explicit reference files. Its REF_BASE
            # fallback for MSigDB must not point back to the maintainer's tree.
            env["REF_BASE"] = str(runtime)
            env["RNASEQ_PROJECT_CACHE_ONLY"] = "1"
        if legacy_marker:
            write_dir(legacy_marker.parent, create=True)
            try:
                with legacy_marker.open("x") as file:
                    file.write(f"{project}\n")
            except FileExistsError:
                require(legacy_marker.is_file() and not legacy_marker.is_symlink()
                        and legacy_marker.read_text().strip() == str(project),
                        "another project claimed this RNA Nextflow launch name")
        if pipeline == "cutrun" and action in ("downstream", "render-report"):
            guard = shared_path(code / "tools/cutrun_cli/cutrun_run_guard.py", mounts)
            require(under(guard, code), "CUT&RUN lock helper leaves the pipeline")
            command = [sys.executable, "-I", "-B", str(guard), "--outdir", str(project),
                       "--launch-dir", str(runtime / "cutrun-downstream"), "--lock-only", "--", *command]
        return start(command, env, project, project, plan, target, options.get("background", False))
    finally:
        os.close(lock)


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
    scratch = Path(cfg["LAB_SCRATCH"])
    mount_info = mount_table()
    if mode == "inspect":
        from project_runtime import inspect
        project = Path(request["output"])
        require(project != home and under(project, home), "results must be a project directory below your home")
        protect_shared(project, cfg)
        write_dir(project)
        return inspect(request, project, request["target"])

    for key in ("LAB_CONDA_BIN", "LAB_NEXTFLOW"):
        tool_dir = Path(cfg[key])
        if key == "LAB_NEXTFLOW":
            tool_dir = tool_dir.parent
        if tool_dir.exists() and mode != "gpu":
            shared_path(tool_dir, mount_info)
    if mode in {"check", "shell"}:
        if mode == "shell":
            return run_shell(request, home, scratch, write_dir, uid)
        shared = [Path(cfg[key]) for key in ("LAB_CODE_RNA", "LAB_CODE_CUT", "LAB_CODE_ATAC",
                                           "LAB_CONDA_ROOT", "LAB_REFERENCE", "LAB_NEXTFLOW")]
        for path in shared:
            if mode == "check" or path.exists() or path.is_symlink():
                shared_path(path, mount_info)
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

    if mode == "gpu":
        launch = Path(request["launch"])
        require(under(launch, home) and launch != home, "Job workdir must be below your home")
        protect_shared(launch, cfg)
        runtime = launch / "_automation" / "skills" / "jobs" / request["name"]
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
    if script.suffix == ".R":
        interpreter = shared_path(Path(cfg["LAB_DOWNSTREAM_ENV"]) / "bin/Rscript", mount_info)
        command = [str(interpreter), "--vanilla", str(script), *request["argv"][1:]]
    else:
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
    return pipeline_execution(request, command, code, home, uid, mount_info, shared_path, write_dir)


def prepare_runtime(runtime, write_dir):
    for subdir in ("tmp", "cache", "config", "nextflow", "conda-pkgs", "cache/R",
                   "cache/matplotlib", "cache/msigdb", "cache/gene_anno"):
        write_dir(runtime / subdir, create=True)


if __name__ == "__main__":
    try:
        sys.exit(main(json.loads(sys.argv[1])))
    except (ValueError, OSError, KeyError, RuntimeError) as error:
        sys.exit(f"ERROR: {error}")

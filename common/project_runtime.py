"""Run supervision and read-only inspection for an explicitly selected project."""
from collections import Counter, deque
from datetime import datetime, timezone
import csv
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import time
from uuid import uuid4


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def plan_id(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def file_stamp(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def open_file(path, project):
    """Read an owned regular file without leaving the selected result tree."""
    if path.resolve(strict=True) != path or not path.is_relative_to(project):
        raise ValueError(f"not a regular path in the selected project: {path}")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise ValueError(f"not an owned regular project file: {path}")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def read_file(path, project, limit=2_000_000):
    with open_file(path, project) as file:
        text = file.read(limit + 1)
    if len(text) > limit:
        raise ValueError(f"file exceeds inspection limit: {path}")
    return text.decode("utf-8", errors="replace")


def atomic_record(path, value):
    pending = path.with_suffix(".pending")
    fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as file:
        json.dump(value, file, sort_keys=True)
        file.write("\n")
    os.replace(pending, path)


def process_identity(pid):
    if type(pid) is not int or pid <= 1:
        return None
    proc = Path("/proc") / str(pid)
    try:
        if proc.stat().st_uid != os.getuid():
            return None
        fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        if fields[0] in ("Z", "X"):
            return None
        return [pid, fields[19], Path("/proc/sys/kernel/random/boot_id").read_text().strip()]
    except (FileNotFoundError, ProcessLookupError, PermissionError):
        return None


def run_directory(project):
    return project / "_automation" / "skills" / "runs"


def records(project):
    directory = run_directory(project)
    if not directory.exists():
        return []
    if directory.resolve(strict=True) != directory:
        raise ValueError("project run directory contains a symlink")
    entries = []
    for path in directory.iterdir():
        if not re.fullmatch(r"[a-f0-9]{32}", path.name):
            continue
        state = path / "state.json"
        try:
            record = json.loads(read_file(state, project))
        except FileNotFoundError:
            continue
        if record.get("run_id") != path.name or record.get("results") != str(project):
            raise ValueError(f"invalid project run record: {state}")
        entries.append(record)
    return sorted(entries, key=lambda row: (row["started_ns"], row["run_id"]))


def active(record, target):
    if record.get("finished_at"):
        return False
    # A record in another still-running Pod must not be treated as stale using
    # this Pod's /proc. The project lock coordinates writers across sessions.
    prior = record.get("target") or {}
    if any(prior.get(key) != target.get(key) for key in ("namespace", "pod_uid", "container", "pod")):
        return None
    return any(process_identity(value[0]) == value for value in
               (record.get("supervisor"), record.get("child")) if value)


def checked_lock(path):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
        os.close(fd)
        raise ValueError("unsafe project lock")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        os.close(fd)
        raise ValueError("an analysis is already active for this project") from exc
    return fd


def supervise(command, env, launch, directory, record):
    """Own the wrapper's process group and keep its actual terminal outcome."""
    record["supervisor"] = process_identity(os.getpid())
    state = directory / "state.json"
    with (directory / "run.log").open("xb", buffering=0) as log:
        os.dup2(log.fileno(), 1)
        os.dup2(log.fileno(), 2)
        with open(os.devnull, "rb") as stdin:
            os.dup2(stdin.fileno(), 0)
        atomic_record(state, record)
        try:
            with subprocess.Popen(command, env=env, cwd=launch, stdin=subprocess.DEVNULL,
                                  start_new_session=True) as child:
                record["child"] = process_identity(child.pid)
                atomic_record(state, record)
                while child.poll() is None:
                    if (directory / "stop.request").exists() and not record.get("stop_sent"):
                        # This is our unreaped child and its dedicated process group.
                        try:
                            os.killpg(child.pid, signal.SIGTERM)
                            record["stop_sent"] = True
                        except ProcessLookupError:
                            pass
                    time.sleep(0.25)
                record["exit_code"] = child.returncode
        except OSError as exc:
            print(f"cannot start or supervise analysis: {exc}", file=sys.stderr, flush=True)
            record["exit_code"] = 125
        finally:
            record["finished_at"] = stamp()
            try:
                record["artifacts_after"] = artifact_snapshot(Path(record["results"]), record)
            except (OSError, ValueError) as exc:
                record["inspection_error"] = str(exc)
            atomic_record(state, record)
    return record["exit_code"]


def start(command, env, launch, project, plan, target, background):
    run_id = uuid4().hex
    directory = run_directory(project) / run_id
    directory.mkdir(mode=0o700)
    record = {"run_id": run_id, "results": str(project), "target": target, "plan": plan,
              "started_at": stamp(), "started_ns": time.time_ns()}
    record["artifacts_before"] = artifact_snapshot(project, record)
    # The caller holds the project lock. A forked supervisor inherits it for
    # its entire lifetime, including after the SSH or kubectl session closes.
    pid = os.fork()
    if pid == 0:
        try:
            os.setsid()
            rc = supervise(command, env, launch, directory, record)
        except BaseException:
            os._exit(125)
        os._exit(rc if 0 <= rc <= 255 else 1)
    for _ in range(40):
        if (directory / "state.json").is_file():
            print(json.dumps({"run_id": run_id, "log": str(directory / "run.log")}), flush=True)
            return 0 if background else os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
        if os.waitpid(pid, os.WNOHANG)[0]:
            break
        time.sleep(0.1)
    raise ValueError(f"supervisor did not acknowledge run {run_id}; inspect its log before retrying")


def tail_log(path, project, count):
    with open_file(path, project) as file:
        offset = file.seek(0, os.SEEK_END)
        file.seek(max(offset - 131072, 0))
        return list(deque(file.read().decode("utf-8", errors="replace").splitlines(), maxlen=count))


def native_logs(project, pattern):
    directory = project / "_automation/logs"
    if directory.resolve() != directory:
        raise ValueError("native log directory contains a symlink")
    return sorted(path for path in directory.glob(pattern) if path.is_file())


def artifact_paths(pipeline, project, record):
    if pipeline == "rnaseq":
        plots = Path(record["plan"]["plots"]) if record else project / "plots"
        return [project / "condition.csv", project / "contrast.csv", project / "RUN_MANIFEST.json",
                plots / "_summary/module_status.json", plots / "_summary/run_summary.txt"]
    if pipeline == "cutrun":
        return [project / p for p in ("_automation/inputs/manifest.csv", "manifest/resolved_manifest.csv",
                                     "09_downstream/module_status_latest.tsv", "09_downstream/module_status.tsv",
                                     "09_downstream/module_status_summary.json", "09_downstream/run_report.html")]
    return [project / p for p in ("_automation/inputs/samplesheet.csv", "_automation/inputs/contrasts.csv",
                                 "00_refcheck/refcheck.ok", "03_qc/qc_pass_fail.tsv", "QC_REPORT.md",
                                 "pipeline_report.html", "99_report/index.html", "08_downstream/peak_level/downstream.ok",
                                 "08_downstream/bin_level/downstream.ok")]


def artifact_snapshot(project, record):
    paths = artifact_paths(record["plan"]["pipeline"], project, record)
    paths += native_logs(project, "nextflow_*.trace.tsv")
    return {str(path): file_stamp(path) for path in paths if path.resolve() == path}


def new_evidence(path, signature, record):
    if not record:
        return None
    # Pod and NFS clocks can differ. Compare what was present before the run
    # and verify that a later run has not replaced what the worker recorded.
    before = record.get("artifacts_before", {})
    after = record.get("artifacts_after")
    if record.get("finished_at") and (after is None or after.get(str(path)) != signature):
        return False
    return before.get(str(path)) != signature


def find_evidence(request, project, record):
    evidence = []
    for path in artifact_paths(request["pipeline"], project, record):
        try:
            with open_file(path, project) as file:
                info = os.fstat(file.fileno())
        except FileNotFoundError:
            continue
        item = {"path": str(path), "bytes": info.st_size}
        if record:
            item["new_or_changed"] = new_evidence(
                path, [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns], record)
        evidence.append(item)
    return evidence


def status_counts(path, project):
    text = read_file(path, project)
    if path.suffix == ".tsv":
        rows = list(csv.DictReader(io.StringIO(text), delimiter="\t"))
    else:
        rows = json.loads(text)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        return {}
    return dict(Counter(str(row.get("status", row.get("Status", ""))).upper() for row in rows if
                        row.get("status", row.get("Status"))))


def cutrun_summary(path, project):
    data = json.loads(read_file(path, project))
    if not isinstance(data, dict):
        raise ValueError("expected a module summary object")
    counts = data.get("counts")
    fields = ("required_failures", "optional_failures", "invalid_output_contracts")
    if (not isinstance(counts, dict) or set(counts) != {"PASS", "FAIL", "RUNNING", "SKIP"}
            or any(type(n) is not int or n < 0 for n in counts.values())
            or type(data.get("module_count")) is not int or data["module_count"] != sum(counts.values())
            or any(not isinstance(data.get(key), list) or
                   not all(isinstance(name, str) for name in data[key]) for key in fields)
            or data.get("status") not in ("PASS", "PARTIAL", "FAIL", "INCOMPLETE")):
        raise ValueError("invalid or unsupported CUT&RUN summary")
    return {key: data[key] for key in ("status", "counts", *fields)}


def trace_summary(project, record):
    traces = [path for path in native_logs(project, "nextflow_*.trace.tsv")
              if record is None or new_evidence(path, file_stamp(path), record)]
    if not traces:
        return None
    path = traces[-1]
    with open_file(path, project) as file, io.TextIOWrapper(file, encoding="utf-8", errors="replace") as text:
        reader = csv.DictReader(text, delimiter="\t")
        counts = Counter()
        last = None
        for row in reader:
            status = row.get("status")
            if status:
                counts[status] += 1
                last = row.get("name") or row.get("process")
    return {"path": str(path), "tasks_by_status": dict(counts), "last_recorded_task": last}


def acceptance(summary, request, record):
    if not record or summary["state"] != "wrapper_completed":
        return {"state": "not_verified", "reason": summary["state"]}
    pipeline, action = request["pipeline"], record["plan"]["action"]
    options = record["plan"].get("options", {})
    fresh = [Path(a["path"]) for a in summary["artifacts"] if a["bytes"] and a["new_or_changed"]]
    if options.get("dry_run") or action == "preview":
        return {"state": "preflight_completed"}
    if action == "init":
        required = {"manifest.csv"} if pipeline == "cutrun" else {"samplesheet.csv", "contrasts.csv"}
        unchanged = sorted(required - {path.name for path in fresh})
        return {"state": "evidence_missing_or_inherited" if unchanged else "design_created",
                "not_updated": unchanged}
    trace = summary.get("trace") or {}
    status = trace.get("tasks_by_status", {})
    failed = sum(n for key, n in status.items() if key.startswith(("FAIL", "ABORT")))
    updated = [a for a in summary["artifacts"] if a.get("new_or_changed")]
    if pipeline == "cutrun" and action == "downstream":
        report = next((a for a in updated if Path(a["path"]).name == "module_status_summary.json"), None)
        if report:
            details = report.get("module_summary")
            if not details:
                return {"state": "invalid_module_summary"}
            counts = details["counts"]
            if (details["status"] != "PASS" or not counts["PASS"] or counts["FAIL"] or counts["RUNNING"]
                    or any(details[k] for k in ("required_failures", "optional_failures", "invalid_output_contracts"))):
                return {"state": "module_review_required", "details": details}
            # The cumulative ledger includes older failures, even after successful retries.
            updated = [a for a in updated if Path(a["path"]).name != "module_status.tsv"]
    if any("status_counts" in a and (not a["status_counts"] or a["status_counts"] == "unavailable")
           for a in updated):
        return {"state": "invalid_module_status"}
    failures = [a["path"] for a in updated if
                isinstance(a.get("status_counts"), dict) and any(
                    n for k, n in a["status_counts"].items() if k.startswith(("FAIL", "ERROR", "INCOMPLETE", "ABORT")))]
    if failed or failures:
        return {"state": "reported_failures", "trace_failures": failed, "module_files": failures}
    if pipeline == "rnaseq":
        required = {"module_status.json", "run_summary.txt"} if action == "downstream" else {"RUN_MANIFEST.json"}
    elif pipeline == "cutrun":
        required = {"run_report.html"} if action == "render-report" else (
            {"module_status_summary.json"} if action == "downstream" else {"resolved_manifest.csv"})
    else:
        required = {"refcheck.ok", "qc_pass_fail.tsv"}
        if action == "downstream":
            levels = options.get("levels", "both")
            expected = {"peak_level", "bin_level"} if levels == "both" else {f"{levels}_level"}
            fresh_levels = {path.parent.name for path in fresh if path.name == "downstream.ok"}
            required = set()
            if not expected <= fresh_levels:
                return {"state": "evidence_missing_or_inherited", "not_updated": sorted(expected - fresh_levels)}
    missing = sorted(required - {path.name for path in fresh})
    if missing:
        return {"state": "evidence_missing_or_inherited", "not_updated": missing}
    return {"state": "key_artifacts_verified", "scientific_review": "check sample QC and module-specific outputs"}


def inspect(request, project, target):
    if request["view"] == "design":
        names = {
            "cutrun": ("_automation/inputs/manifest.csv", "manifest/resolved_manifest.csv"),
            "atac": ("_automation/inputs/samplesheet.csv", "_automation/inputs/contrasts.csv"),
            "rnaseq": ("condition.csv", "contrast.csv"),
        }[request["pipeline"]]
        tables = {}
        for name in names:
            try:
                with open_file(project / name, project) as handle:
                    data = handle.read(1_000_001)
            except FileNotFoundError:
                continue
            if len(data) > 1_000_000:
                raise ValueError("design table exceeds the 1 MB inspection limit")
            tables[name] = {"sha256": hashlib.sha256(data).hexdigest(),
                            "csv": data.decode("utf-8-sig")}
        if not tables:
            raise ValueError("no current design tables found in this project")
        print(json.dumps({"results": str(project), "current_design": tables}, indent=2))
        return 0
    available = [r for r in records(project) if r["plan"]["pipeline"] == request["pipeline"]]
    selected = request.get("run_id")
    record = next((r for r in reversed(available) if not selected or r["run_id"] == selected), None)
    if selected and record is None:
        raise ValueError("run ID is absent from this project")
    view = request["view"]
    evidence = find_evidence(request, project, record)
    log = None
    if record:
        directory = run_directory(project) / record["run_id"]
        log = directory / "run.log"
        if view in ("plan-stop", "stop"):
            if active(record, target) is not True or not record.get("child"):
                raise ValueError("the selected run has no verified active child in this Pod")
            stop = {"action": "stop", "project": str(project), "run_id": record["run_id"],
                    "target": target, "child": record["child"]}
            if view == "plan-stop":
                print(json.dumps(dict(stop, plan_id=plan_id(stop)), indent=2))
            else:
                if request.get("confirm") != plan_id(stop):
                    raise ValueError("stop requires the current approved stop plan ID")
                try:
                    with (directory / "stop.request").open("x"):
                        pass
                except FileExistsError:
                    pass
                print(json.dumps(dict(stop, status="stop_requested")))
            return 0
    elif view in ("plan-stop", "stop"):
        raise ValueError("no Skill-managed run in this project")
    if log is None and view in ("logs", "progress"):
        logs = native_logs(project, "automation_*.log")
        log = logs[-1] if logs else None
    if view == "logs":
        if not log:
            raise ValueError("no recognized log file in this project")
        print("\n".join(tail_log(log, project, request["tail"])))
        return 0
    summary = {"results": str(project), "pipeline": request["pipeline"], "state": "no_run_record",
               "artifacts": evidence}
    if record:
        summary.update({k: record[k] for k in ("run_id", "started_at", "finished_at", "exit_code") if k in record})
        started = datetime.fromisoformat(record["started_at"])
        ended = datetime.fromisoformat(record["finished_at"]) if record.get("finished_at") else datetime.now(timezone.utc)
        summary["elapsed_seconds"] = max(0, int((ended - started).total_seconds()))
        if "exit_code" in record:
            summary["state"] = ("stopped" if record.get("stop_sent") else
                                "wrapper_completed" if record["exit_code"] == 0 else "wrapper_failed")
        else:
            running = active(record, target)
            summary["state"] = "running" if running else "interrupted" if running is False else "different_pod"
        if record.get("inspection_error"):
            summary["inspection_error"] = record["inspection_error"]
    for item in evidence:
        path = Path(item["path"])
        if path.name == "module_status_summary.json":
            try:
                item["module_summary"] = cutrun_summary(path, project)
            except ValueError:
                item["module_summary"] = None
        if path.name in ("module_status.json", "module_status_latest.tsv", "module_status.tsv"):
            try:
                item["status_counts"] = status_counts(path, project)
            except (ValueError, csv.Error):
                item["status_counts"] = "unavailable"
    if log and request["tail"]:
        summary["log_tail"] = tail_log(log, project, request["tail"])
    if log:
        summary["log"] = str(log)
    if view in ("progress", "verify", "report"):
        summary["trace"] = trace_summary(project, record)
    if view in ("verify", "report"):
        summary["acceptance"] = acceptance(summary, request, record)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 1 if view == "verify" and summary["acceptance"]["state"] not in {
        "design_created", "preflight_completed", "key_artifacts_verified"} else 0

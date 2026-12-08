#!/usr/bin/env python3
"""Parse private configuration and address only the authenticated user's Pod."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import stat
import subprocess
import sys

REMOTE_GUARD = Path(__file__).with_name("remote_guard.py")
ACCOUNT = re.compile(r"[a-z][a-z0-9-]{0,31}")
DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
DNS_NAME = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")
VOLUME_TYPES = {
    "configMap", "csi", "downwardAPI", "emptyDir", "ephemeral",
    "persistentVolumeClaim", "projected", "secret",
}


class LabError(Exception):
    """A configuration, identity, or permission check failed."""


def config_path() -> Path:
    return Path(os.environ.get("LAB_CONFIG", Path.home() / ".config/med-lab/config.env"))


def private_read(path: Path) -> str:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, encoding="utf-8") as file:
            info = os.fstat(file.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) not in (0o400, 0o600)):
                raise LabError(f"{path} must be an owned regular file with mode 600 or 400")
            return file.read()
    except (OSError, UnicodeError) as exc:
        raise LabError(f"cannot read private file {path}: {exc.strerror if isinstance(exc, OSError) else 'invalid UTF-8'}") from exc


def path_value(value: str, label: str) -> PurePosixPath:
    # The upstream wrappers interpolate some path values in generated scripts.
    # Limit remote paths to portable literal components.
    name = value.rstrip("/")
    path = PurePosixPath(name)
    if (not re.fullmatch(r"/[A-Za-z0-9._/-]+", name) or path.as_posix() != name
            or path.anchor != "/" or ".." in path.parts):
        raise LabError(f"{label} requires an absolute path with literal components and no '..'")
    return path


def owned_path(value: str, base: str, label: str, allow_base: bool = False) -> str:
    root = path_value(base, label)
    path = path_value(value, label)
    if not path.is_relative_to(root) or (path == root and not allow_base):
        raise LabError(f"{label} must be {'at or ' if allow_base else ''}below {root}")
    return str(path)


def defaults(user: str, maintainer: str, root: str, conda_root: str) -> dict[str, str]:
    home = f"/home/{user}"
    return {
        "LAB_CLUSTER_USER": user, "LAB_NAMESPACE": f"zhaoslab-{user}",
        "LAB_MAINTAINER": maintainer, "LAB_CODE_ROOT": root, "LAB_HOME": home,
        "LAB_CONDA_ROOT": conda_root, "LAB_REFERENCE": f"{root}/reference",
        "LAB_WORK_ROOT": f"{home}/lab-work", "LAB_RESULTS_ROOT": f"{home}/lab-results",
        "LAB_SCRATCH": f"/tmp/{user}", "LAB_POD": "", "LAB_CONTAINER": "",
        "LAB_SSH_HOST": "", "LAB_KUBE_CONTEXT": "", "LAB_KUBECTL": "kubectl",
        "LAB_CODE_RNA": f"{root}/RNA-seq/Pipeline/rnaseq",
        "LAB_CODE_CUT": f"{root}/CUTnRUN", "LAB_CODE_ATAC": f"{root}/ATAC-seq/pipeline_final",
        "LAB_UPSTREAM_ENV": f"{conda_root}/rnaseq",
        "LAB_DOWNSTREAM_ENV": f"{conda_root}/downstream",
        "LAB_CHIPSEQ_ENV": f"{conda_root}/chipseq", "LAB_CUT_REFERENCE_BUNDLE": "",
        "LAB_NEXTFLOW": f"{root}/softwares/nextflow", "LAB_CONDA_BIN": "/miniconda3/bin",
        "LAB_GPU_HOME_PVC": "", "LAB_GPU_SHARED_PVC": "", "LAB_GPU_INPUT_PVC": "",
        "LAB_GPU_IMAGE_PULL_SECRET": "",
    }


def validate_config(values: dict[str, str]) -> dict[str, str]:
    user = values.get("LAB_CLUSTER_USER", "")
    maintainer = values.get("LAB_MAINTAINER") or "machicheng"
    for label, account in (("LAB_CLUSTER_USER", user), ("LAB_MAINTAINER", maintainer)):
        if not ACCOUNT.fullmatch(account) or account in ("root", "nobody"):
            raise LabError(f"{label} must be an ordinary cluster account")
    root = values.get("LAB_CODE_ROOT") or f"/home/{maintainer}"
    conda_root = values.get("LAB_CONDA_ROOT") or f"{root}/.conda/envs"
    cfg = defaults(user, maintainer, root, conda_root)
    for key, value in values.items():
        if key == "LAB_EXEC_SU":
            # Accept the old config key during migration. It has no execution effect.
            if value not in ("0", "1"):
                raise LabError("invalid retired LAB_EXEC_SU setting")
        elif key not in cfg:
            raise LabError(f"unrecognized config key {key}")
        elif value:
            cfg[key] = value
    home = f"/home/{user}"
    if cfg["LAB_HOME"] != home or cfg["LAB_NAMESPACE"] != f"zhaoslab-{user}":
        raise LabError(f"LAB_HOME and LAB_NAMESPACE must match the cluster account {user}")
    if cfg["LAB_KUBECTL"] != "kubectl":
        raise LabError("use the trusted kubectl on PATH")
    for key, value in cfg.items():
        if value and key in {"LAB_POD", "LAB_GPU_HOME_PVC", "LAB_GPU_SHARED_PVC",
                             "LAB_GPU_INPUT_PVC", "LAB_GPU_IMAGE_PULL_SECRET"}:
            if not DNS_NAME.fullmatch(value) or not all(DNS_LABEL.fullmatch(p) for p in value.split(".")):
                raise LabError(f"invalid {key}")
        elif value and key == "LAB_CONTAINER" and not DNS_LABEL.fullmatch(value):
            raise LabError("invalid LAB_CONTAINER")
        elif value and key == "LAB_KUBE_CONTEXT" and not re.fullmatch(r"[a-zA-Z0-9:@._/-]+", value):
            raise LabError("invalid LAB_KUBE_CONTEXT")
        elif value and (key.startswith("LAB_CODE_") or key.endswith(("_ENV", "_ROOT"))
                        or key in {"LAB_CONDA_BIN", "LAB_REFERENCE", "LAB_NEXTFLOW",
                                   "LAB_SCRATCH", "LAB_CUT_REFERENCE_BUNDLE"}):
            cfg[key] = str(path_value(value, key))
    if cfg["LAB_SSH_HOST"]:
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", cfg["LAB_SSH_HOST"]):
            raise LabError("invalid SSH alias")
        if not values.get("LAB_SCRATCH"):
            cfg["LAB_SCRATCH"] = f"{home}/.med-lab/scratch"
    for key in ("LAB_WORK_ROOT", "LAB_RESULTS_ROOT"):
        cfg[key] = owned_path(cfg[key], home, key)
    for first, second in (("LAB_WORK_ROOT", "LAB_RESULTS_ROOT"),
                          ("LAB_WORK_ROOT", "LAB_SCRATCH"), ("LAB_RESULTS_ROOT", "LAB_SCRATCH")):
        a, b = PurePosixPath(cfg[first]), PurePosixPath(cfg[second])
        if a.is_relative_to(b) or b.is_relative_to(a):
            raise LabError(f"{first} and {second} must be separate directories")
    scratch = cfg["LAB_SCRATCH"]
    base = f"/tmp/{user}" if PurePosixPath(scratch).is_relative_to(f"/tmp/{user}") else home
    cfg["LAB_SCRATCH"] = owned_path(scratch, base, "LAB_SCRATCH", allow_base=base != home)
    return cfg


def load_config() -> dict[str, str]:
    values = {}
    for number, raw in enumerate(private_read(config_path()).splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not re.fullmatch(r"LAB_[A-Z0-9_]+", key) or key in values:
            raise LabError(f"invalid or duplicate assignment on config line {number}")
        if len(value) >= 2 and value[0] in ('"', "'") and value[0] == value[-1]:
            value = value[1:-1]
        values[key] = value
    return validate_config(values)


def positive_identity(value: object) -> bool:
    return type(value) is int and 0 < value < 2**32 - 1


def pod_identity(spec: dict, container_name: str) -> tuple[int, int]:
    """Require an explicitly non-root Pod before starting any process in it."""
    if spec.get("os", {}).get("name", "linux") != "linux" or any(
        spec.get(field) for field in ("hostNetwork", "hostPID", "hostIPC", "shareProcessNamespace")
    ):
        raise LabError("Pod must use isolated Linux namespaces")
    for volume in spec.get("volumes", []):
        if len((set(volume) - {"name"}) & VOLUME_TYPES) != 1 or set(volume) - VOLUME_TYPES - {"name"}:
            raise LabError("Pod contains a disallowed volume type")
    pod_security = spec.get("securityContext", {})
    identities = set()
    selected = None
    for kind in ("containers", "initContainers", "ephemeralContainers"):
        for container in spec.get(kind, []):
            security = {**pod_security, **container.get("securityContext", {})}
            uid, gid = security.get("runAsUser"), security.get("runAsGroup")
            capabilities = security.get("capabilities", {})
            if (not positive_identity(uid) or not positive_identity(gid)
                    or security.get("runAsNonRoot") is not True
                    or security.get("allowPrivilegeEscalation") is not False
                    or security.get("readOnlyRootFilesystem") is not True
                    or security.get("privileged")
                    or security.get("seccompProfile", {}).get("type") != "RuntimeDefault"
                    or "ALL" not in capabilities.get("drop", [])
                    or capabilities.get("add")
                    or security.get("procMount", "Default") != "Default"
                    or any(port.get("hostPort") for port in container.get("ports", []))):
                raise LabError("Pod containers must declare a non-root UID/GID, a read-only root, "
                               "no escalation, drop ALL capabilities and use RuntimeDefault seccomp")
            identities.add((uid, gid))
            if kind == "containers" and container["name"] == container_name:
                selected = (uid, gid)
    if len(identities) != 1:
        raise LabError("all Pod containers must use the same member UID/GID")
    if selected is None:
        raise LabError("selected container is not a workload container")
    return selected


class Cluster:
    def __init__(self, cfg: dict[str, str]):
        self.cfg = cfg
        context = cfg["LAB_KUBE_CONTEXT"]
        if not context:
            result = subprocess.run(["kubectl", "config", "current-context"],
                                    capture_output=True, text=True, check=False)
            if result.returncode or not result.stdout.strip():
                raise LabError("cannot determine the current Kubernetes context")
            context = result.stdout.strip()
        self.base = ["kubectl", f"--context={context}", f"--namespace={cfg['LAB_NAMESPACE']}"]
        subject = self.api_json("auth", "whoami", "-o", "json", purpose="authenticate the Kubernetes account")
        actual = subject.get("status", {}).get("userInfo", {}).get("username")
        if actual != cfg["LAB_CLUSTER_USER"]:
            raise LabError("Kubernetes authenticated username does not match LAB_CLUSTER_USER")
        self.pod = None
        self.pod_uid = None
        self.container = None
        self.private_tmp = False

    def api_json(self, *args: str, purpose: str, data: str | None = None) -> dict:
        result = subprocess.run(
            [*self.base, "--request-timeout=30s", *args], input=data,
            capture_output=True, text=True, check=False,
        )
        # Admission errors for Jobs may contain parts of the payload.
        if result.returncode:
            raise LabError(f"Kubernetes failed to {purpose}")
        try:
            obj = json.loads(result.stdout)
        except ValueError as exc:
            raise LabError(f"invalid Kubernetes response while attempting to {purpose}") from exc
        if not isinstance(obj, dict):
            raise LabError(f"unexpected Kubernetes response while attempting to {purpose}")
        return obj

    def select(self, pod: str = "") -> tuple[int, int] | None:
        pod = pod or self.pod or self.cfg["LAB_POD"]
        if not pod:
            objects = self.api_json("get", "pods", "--field-selector=status.phase=Running", "-o", "json",
                                    purpose="list Running Pods").get("items", [])
            names = [obj["metadata"]["name"] for obj in objects if obj.get("status", {}).get("phase") == "Running"]
            if len(names) != 1:
                raise LabError("expected one Running Pod in your namespace; set LAB_POD if several are running")
            pod = names[0]
        if not all(DNS_LABEL.fullmatch(part) for part in pod.split(".")):
            raise LabError("invalid Pod name")
        obj = self.api_json("get", "pod", pod, "-o", "json", purpose="read the selected Pod")
        meta, status, spec = obj["metadata"], obj["status"], obj["spec"]
        if (meta.get("namespace") != self.cfg["LAB_NAMESPACE"] or meta.get("name") != pod
                or not meta.get("uid") or meta.get("deletionTimestamp") or status.get("phase") != "Running"):
            raise LabError("selected Pod is outside your namespace or unavailable")
        if self.pod_uid is not None and self.pod_uid != meta["uid"]:
            raise LabError("Pod changed during this operation; retry after checking the new Pod")
        names = [item["name"] for item in spec.get("containers", [])]
        container = self.cfg["LAB_CONTAINER"] or (names[0] if len(names) == 1 else "")
        if container not in names:
            raise LabError("set LAB_CONTAINER when the selected Pod has multiple containers")
        if not any(item.get("name") == container and item.get("ready") and
                   "running" in item.get("state", {}) for item in status.get("containerStatuses", [])):
            raise LabError("selected container is not Ready")
        if self.cfg["LAB_SSH_HOST"]:
            self.pod, self.pod_uid, self.container = pod, meta["uid"], container
            return None
        try:
            identity = pod_identity(spec, container)
        except LabError as exc:
            raise LabError(f"{exc}. For a platform Pod, configure LAB_SSH_HOST for your own SSH login (see README).") from exc
        selected = next(item for item in spec["containers"] if item["name"] == container)
        empty_volumes = {item["name"] for item in spec.get("volumes", []) if "emptyDir" in item}
        self.private_tmp = any(mount["mountPath"] == "/tmp" and not mount.get("readOnly")
                               and mount["name"] in empty_volumes and not mount.get("subPath")
                               and not mount.get("subPathExpr") for mount in selected.get("volumeMounts", []))
        self.pod, self.pod_uid, self.container = pod, meta["uid"], container
        return identity

    def remote(self, request: dict, *, pod: str = "", stdin: str | None = None,
               capture: bool = False) -> subprocess.CompletedProcess:
        identity = self.select(pod)
        source = REMOTE_GUARD.read_text()
        modules = []
        if request["mode"] in {"plan", "pipeline", "inspect", "job-project"}:
            modules.append("project_runtime")
        if request["mode"] in {"plan", "pipeline", "help", "check"} or request.get("project"):
            modules.append("filesystem_guard")
        for name in modules:
            driver = REMOTE_GUARD.with_name(f"{name}.py").read_text()
            source = ("import types, sys\n"
                      f"module = sys.modules[{name!r}] = types.ModuleType({name!r})\n"
                      f"module._launcher_source = {driver!r}\n"
                      f"exec(compile(module._launcher_source, {name!r}, 'exec'), module.__dict__)\n"
                      + source)
        request = dict(request, target={
            "context": self.base[1], "pod": self.pod, "pod_uid": self.pod_uid,
            "container": self.container, "namespace": self.cfg["LAB_NAMESPACE"],
        })
        if identity is None:
            user = self.cfg["LAB_CLUSTER_USER"]
            payload = dict(request, cfg=self.cfg, ssh_pod=self.pod)
            remote = shlex.join(["python3", "-I", "-S", "-B", "-c", source,
                                 json.dumps(payload)])
            cmd = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                   "-o", "ConnectTimeout=10", "-l", user, self.cfg["LAB_SSH_HOST"], remote]
            return subprocess.run(cmd, input=stdin, capture_output=capture, text=True, check=False)
        uid, gid = identity
        payload = dict(request, uid=uid, gid=gid, private_tmp=self.private_tmp, cfg=self.cfg)
        # Use Python in isolated mode before invoking any user command or shell startup code.
        cmd = [*self.base, "--request-timeout=120s", "exec", self.pod, "-c", self.container]
        if stdin is not None:
            cmd.append("-i")
        cmd.extend(["--", "python3", "-I", "-S", "-B", "-c", source,
                    json.dumps(payload)])
        return subprocess.run(cmd, input=stdin, capture_output=capture, text=True, check=False)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("config")
    sub.add_parser("pod")
    sub.add_parser("check")
    for name in ("exec", "plan-exec"):
        execute = sub.add_parser(name)
        execute.add_argument("--pod", default="")
        execute.add_argument("--stdin", action="store_true")
        execute.add_argument("--project")
        if name == "exec":
            execute.add_argument("--confirm")
        execute.add_argument("script", nargs="?")
    args = parser.parse_args()
    cfg = load_config()
    if args.command == "config":
        for key, value in cfg.items():
            print(f"{key}={value}")
        return 0
    cluster = Cluster(cfg)
    if args.command == "pod":
        cluster.select()
        print(cluster.pod)
        return 0
    if args.command == "check":
        return cluster.remote({"mode": "check"}).returncode
    if bool(args.script) == args.stdin:
        raise LabError("provide exactly one shell command or --stdin")
    project = owned_path(args.project, cfg["LAB_HOME"], "--project") if args.project else None
    diagnostics = {"id", "id -u", "id -un", "pwd", "id && pwd", "uname -n", "date -u"}
    plan = args.command == "plan-exec"
    if not project and (plan or args.stdin or args.script not in diagnostics):
        raise LabError("use plan-exec with --project for a script; only basic identity diagnostics run directly")
    if project and not plan and not getattr(args, "confirm", None):
        raise LabError("obtain and approve the current shell plan before execution")
    request = {"mode": "shell", "script": args.script, "project": project, "plan": plan,
               "confirm": getattr(args, "confirm", None)}
    return cluster.remote(request, pod=args.pod, stdin=sys.stdin.read(65537) if args.stdin else None).returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (LabError, OSError, ValueError, KeyError) as error:
        sys.exit(f"ERROR: {error}")

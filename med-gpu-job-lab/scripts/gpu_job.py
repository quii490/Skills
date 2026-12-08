#!/usr/bin/env python3
"""Check, plan or submit an unprivileged med.thu CPU/GPU Job."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys

sys.dont_write_bytecode = True
if not Path(__file__).with_name("lab_runtime.py").exists():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "common"))
from lab_runtime import Cluster, DNS_LABEL, LabError, REMOTE_GUARD, load_config, owned_path, pod_identity

IMAGE = re.compile(r"base\.med\.thu/[a-z0-9][a-z0-9._/-]*@sha256:[a-f0-9]{64}")


def get_identity(cluster):
    response = cluster.remote({"mode": "identity"}, capture=True)
    if response.returncode:
        raise LabError(response.stderr.strip() or "cannot verify the workload UID/GID")
    return json.loads(response.stdout)


def get_project(cluster, launch):
    response = cluster.remote({"mode": "job-project", "output": launch}, capture=True)
    if response.returncode:
        raise LabError(response.stderr.strip() or "cannot verify the existing Job project")
    return json.loads(response.stdout)


def check_pvcs(cluster, cfg):
    if not cfg["LAB_GPU_HOME_PVC"] or not cfg["LAB_GPU_IMAGE_PULL_SECRET"]:
        raise LabError("ask the administrator for your LAB_GPU_HOME_PVC and LAB_GPU_IMAGE_PULL_SECRET")
    names = [cfg[key] for key in ("LAB_GPU_HOME_PVC", "LAB_GPU_SHARED_PVC", "LAB_GPU_INPUT_PVC") if cfg[key]]
    if len(set(names)) != len(names):
        raise LabError("personal and shared storage must have distinct PVCs")
    for name in names:
        claim = cluster.api_json("get", "pvc", name, "-o", "json", purpose=f"inspect PVC {name}")
        if (claim.get("metadata", {}).get("namespace") != cfg["LAB_NAMESPACE"]
                or claim.get("metadata", {}).get("name") != name
                or claim.get("status", {}).get("phase") != "Bound"):
            raise LabError(f"PVC is outside your namespace or unbound: {name}")


def manifest(args, cfg, identity):
    if not DNS_LABEL.fullmatch(args.name) or len(args.name) > 52:
        raise LabError("Job name must be a DNS label of at most 52 characters")
    if not IMAGE.fullmatch(args.image):
        raise LabError("--image must be an approved base.med.thu image pinned by digest")
    if not args.script.strip() or len(args.script.encode()) > 16_384 or "\0" in args.script:
        raise LabError("--script must be a nonempty command of no more than 16 KiB")
    if args.cpu < 1 or args.memory_gi < 1 or args.gpu < 0:
        raise LabError("CPU and memory must be positive and GPU count nonnegative")
    launch = owned_path(args.workdir, cfg["LAB_HOME"], "--workdir")
    subpath = PurePosixPath(launch).relative_to(cfg["LAB_HOME"]).as_posix()
    volumes = [
        {"name": "tmp", "emptyDir": {}},
        {"name": "project", "persistentVolumeClaim": {"claimName": cfg["LAB_GPU_HOME_PVC"], "readOnly": False}},
    ]
    mounts = [
        {"name": "tmp", "mountPath": "/tmp"},
        {"name": "project", "mountPath": launch, "subPath": subpath, "readOnly": False},
    ]
    readonly_mounts = []
    for key, name, path in (
        ("LAB_GPU_SHARED_PVC", "lab-share", cfg["LAB_CODE_ROOT"]),
        ("LAB_GPU_INPUT_PVC", "lab-input", "/mnt/data1/lanPublic/input"),
    ):
        claim = cfg[key]
        if claim:
            if any(path == mount["mountPath"] or path.startswith(mount["mountPath"] + "/")
                   or mount["mountPath"].startswith(path + "/") for mount in mounts):
                raise LabError("GPU storage mounts must not overlap")
            volumes.append({"name": name, "persistentVolumeClaim": {"claimName": claim, "readOnly": True}})
            mounts.append({"name": name, "mountPath": path, "readOnly": True})
            readonly_mounts.append(path)

    request = dict(identity, mode="gpu", cfg=cfg, launch=launch, name=args.name,
                   readonly_mounts=readonly_mounts, script=args.script)
    resources = {"cpu": str(args.cpu), "memory": f"{args.memory_gi}Gi"}
    if args.gpu:
        resources["nvidia.com/gpu"] = str(args.gpu)
    pod_spec = {
        "restartPolicy": "Never",
        "automountServiceAccountToken": False,
        "enableServiceLinks": False,
        "imagePullSecrets": [{"name": cfg["LAB_GPU_IMAGE_PULL_SECRET"]}],
        "securityContext": {
            "runAsNonRoot": True, "runAsUser": identity["uid"], "runAsGroup": identity["gid"],
            "seccompProfile": {"type": "RuntimeDefault"},
        },
        "volumes": volumes,
        "containers": [{
            "name": "analysis", "image": args.image,
            "command": ["python3", "-I", "-S", "-B", "-c", REMOTE_GUARD.read_text()],
            "args": [json.dumps(request)],
            "resources": {"requests": resources, "limits": resources},
            "volumeMounts": mounts,
            "securityContext": {
                "privileged": False, "allowPrivilegeEscalation": False,
                "capabilities": {"drop": ["ALL"]}, "readOnlyRootFilesystem": True,
            },
        }],
    }
    pod_identity(pod_spec, "analysis")
    return {
        "apiVersion": "batch/v1", "kind": "Job",
        "metadata": {"name": args.name, "namespace": cfg["LAB_NAMESPACE"]},
        "spec": {"backoffLimit": 0, "template": {"spec": pod_spec}},
    }


def normalized_volumes(volumes):
    # Kubernetes omits explicit false values from the response.
    normalized = []
    for volume in volumes:
        value = volume.copy()
        if "persistentVolumeClaim" in value:
            claim = value["persistentVolumeClaim"]
            value["persistentVolumeClaim"] = dict(claim, readOnly=claim.get("readOnly", False))
        normalized.append(value)
    return normalized


def verify_admission(expected, admitted):
    sent = expected["spec"]["template"]["spec"]
    actual = admitted["spec"]["template"]["spec"]
    identity = pod_identity(actual, "analysis")
    if (admitted.get("kind") != "Job"
            or any(admitted["metadata"].get(key) != expected["metadata"][key] for key in ("name", "namespace"))
            or identity != pod_identity(sent, "analysis") or actual.get("automountServiceAccountToken") is not False
            or len(actual.get("containers", [])) != 1 or actual.get("initContainers") or actual.get("ephemeralContainers")
            or actual.get("imagePullSecrets") != sent["imagePullSecrets"]
            or normalized_volumes(actual.get("volumes", [])) != normalized_volumes(sent["volumes"])):
        raise LabError("admission changed the Job's identity, isolation or storage")
    actual_container, sent_container = actual["containers"][0], sent["containers"][0]
    for key in ("image", "command", "args"):
        if actual_container.get(key) != sent_container[key]:
            raise LabError(f"admission changed the Job's {key}")
    if actual_container.get("env") or actual_container.get("envFrom"):
        raise LabError("admission added environment variables or sources to the Job")
    actual_mounts = [dict(mount, readOnly=mount.get("readOnly", False))
                     for mount in actual_container.get("volumeMounts", [])]
    sent_mounts = [dict(mount, readOnly=mount.get("readOnly", False))
                   for mount in sent_container["volumeMounts"]]
    if actual_mounts != sent_mounts or actual_container.get("volumeDevices"):
        raise LabError("admission changed the Job's volume mounts")
    if actual_container.get("securityContext", {}).get("readOnlyRootFilesystem") is not True:
        raise LabError("admission removed the read-only container root")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    for name in ("plan", "submit"):
        action = sub.add_parser(name)
        action.add_argument("--name", required=True)
        action.add_argument("--image", required=True)
        action.add_argument("--workdir", required=True)
        action.add_argument("--use-existing", action="store_true",
                            help="include an existing project's contents in the reviewed write scope")
        action.add_argument("--script", required=True, help="command with no credentials")
        action.add_argument("--cpu", type=int, default=8)
        action.add_argument("--memory-gi", type=int, default=32)
        action.add_argument("--gpu", type=int, default=1)
        if name == "submit":
            action.add_argument("--confirm", required=True, help="ID of the plan approved by the user")
    args = parser.parse_args()
    cfg = load_config()
    cluster = Cluster(cfg)
    identity = get_identity(cluster)
    check_pvcs(cluster, cfg)
    if args.cmd == "check":
        # Check Job creation authorization without creating anything.
        review = {
            "apiVersion": "authorization.k8s.io/v1", "kind": "SelfSubjectAccessReview",
            "spec": {"resourceAttributes": {
                "namespace": cfg["LAB_NAMESPACE"], "verb": "create", "group": "batch", "resource": "jobs",
            }},
        }
        response = cluster.api_json("create", "-f", "-", "-o", "json", data=json.dumps(review),
                                    purpose="check Job creation authorization")
        if response.get("status", {}).get("allowed") is not True:
            raise LabError("you cannot create Jobs in your namespace")
        print("GPU_ENV_READY")
        return

    launch = owned_path(args.workdir, cfg["LAB_HOME"], "--workdir")
    obj = manifest(args, cfg, identity)
    project = get_project(cluster, launch)
    if project["entries"] and not args.use_existing:
        raise LabError("Job project contains existing files; inspect it and plan with --use-existing")
    data = json.dumps(obj)
    render = cluster.api_json("create", "--dry-run=server", "-f", "-", "-o", "json", data=data,
                              purpose="validate the Job through server dry-run")
    verify_admission(obj, render)
    proof = hashlib.sha256(json.dumps({"context": cluster.base[1], "job": obj, "project": project},
                                     sort_keys=True).encode()).hexdigest()
    if args.cmd == "plan":
        print(json.dumps({"plan_id": proof, "job": args.name, "namespace": cfg["LAB_NAMESPACE"],
                          "uid": identity["uid"], "workdir": launch, "script": args.script,
                          "image": args.image, "cpu": args.cpu, "memory_gi": args.memory_gi, "gpu": args.gpu,
                          "writable": [launch, "Job-private /tmp"],
                          "project_entries": project["entries"],
                          "private_runtime": str(Path(launch) / "_automation/skills/jobs" / args.name)},
                         indent=2))
        return
    if args.confirm != proof:
        raise LabError("Job plan changed or was not confirmed; obtain and approve a new plan")
    created = cluster.api_json("create", "-f", "-", "-o", "json", data=data, purpose="create the Job")
    try:
        verify_admission(obj, created)
    except (LabError, ValueError, KeyError) as error:
        raise LabError(f"job/{args.name} was created but its returned manifest failed verification: {error}") from error
    print(f"Created job/{args.name} in {cfg['LAB_NAMESPACE']}")


if __name__ == "__main__":
    try:
        main()
    except (LabError, OSError, ValueError, KeyError) as error:
        sys.exit(f"ERROR: {error}")

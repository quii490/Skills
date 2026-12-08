#!/usr/bin/env python3
"""Offline Kubernetes responses for the security regression tests."""
import json
import os
from pathlib import Path
import sys


def pod(name="analysis", *, uid=1201, containers=1, privileged=False):
    def container(n):
        return {"name": n, "securityContext": {
            "allowPrivilegeEscalation": False, "privileged": privileged,
            "readOnlyRootFilesystem": True, "capabilities": {"drop": ["ALL"]},
        }}
    names = ["pipeline", "sidecar"][:containers]
    return {
        "metadata": {"name": name, "namespace": "zhaoslab-tester", "uid": f"fixture-{name}"},
        "spec": {"containers": [container(n) for n in names], "securityContext": {
            "runAsUser": uid, "runAsGroup": 1201, "runAsNonRoot": True,
            "seccompProfile": {"type": "RuntimeDefault"},
        }},
        "status": {"phase": "Running", "containerStatuses": [
            {"name": n, "ready": True, "state": {"running": {}}} for n in names
        ]},
    }


def main():
    args = sys.argv[1:]
    scenario = os.environ.get("MOCK_LAB_SCENARIO", "")
    log = Path(os.environ["MOCK_LAB_LOG"])

    if args == ["config", "current-context"]:
        print("offline-cluster")
        return
    if args[:2] != ["--context=offline-cluster", "--namespace=zhaoslab-tester"]:
        sys.exit("mock received unexpected kube context or namespace")
    command = args[3:]
    record = {"command": command[:3] if command[0] != "exec" else ["exec", command[1]]}
    if command[0] == "exec":
        payload = json.loads(command[-1])
        record.update(payload=payload)
    with log.open("a") as file:
        file.write(json.dumps(record) + "\n")

    if command[:2] == ["auth", "whoami"]:
        if scenario == "whoami-down":
            sys.exit("identity lookup unavailable")
        output = {"status": {"userInfo": {"username": "other" if scenario == "wrong-user" else "tester"}}}
    elif command[:2] == ["get", "pods"]:
        output = {"items": [pod(), pod("other")] if scenario == "multi-pod" else [pod()]}
    elif command[:2] == ["get", "pod"]:
        output = pod(command[2], uid=0 if scenario == "root" else 1201,
                     containers=2 if scenario == "multi-container" else 1,
                     privileged=scenario == "privileged")
    elif command[:2] == ["get", "pvc"]:
        output = {"metadata": {"namespace": "zhaoslab-tester", "name": command[2]},
                  "status": {"phase": "Bound"}}
    elif command[0] == "exec":
        mode = payload["mode"]
        if mode == "hashes":
            if scenario == "hashes-down":
                sys.exit("cannot read reviewed files")
            output = {"git_head": "simulated", "files": {f: "0" * 64 for f in payload["files"]}}
        elif mode == "help":
            if scenario == "incompatible":
                print("--help")
                return
            root = payload["code"].split("/")[-1]
            name = {"rnaseq": "rnaseq", "CUTnRUN": "cutrun", "pipeline_final": "atacseq"}[root]
            entry = "downstream" if any("downstream" in arg for arg in payload["argv"]) else "run"
            print((Path(__file__).resolve().parents[1] / f"{name}-pipeline-lab" / "references/generated"
                   / f"help_{entry}.txt").read_text(), end="")
            return
        elif mode == "identity":
            output = {"uid": payload["uid"], "gid": payload["gid"]}
        elif mode == "job-project":
            output = {"path": payload["output"], "entries": [], "revision": "stable-project"}
            if scenario == "gpu-existing":
                output["entries"].append({"path": payload["output"] + "/existing.txt"})
        elif mode == "check":
            print("REMOTE_ENV_READY")
            return
        elif mode == "shell":
            if payload.get("plan"):
                output = {"plan_id": "a" * 64}
            elif "-i" in command:
                print(sys.stdin.read(), end="")
                return
            else:
                print("checked shell")
                return
        elif mode == "plan":
            output = {"plan_id": "a" * 64}
        elif mode in ("pipeline", "inspect"):
            return
        else:
            sys.exit("mock received unknown guard mode")
    elif command[0] == "create":
        output = json.load(sys.stdin)
        if output["kind"] == "SelfSubjectAccessReview":
            output["status"] = {"allowed": True}
        else:
            with log.open("a") as file:
                file.write(json.dumps({"job": output}) + "\n")
            # Model default omission of false fields in Kubernetes responses.
            spec = output["spec"]["template"]["spec"]
            for volume in spec["volumes"]:
                claim = volume.get("persistentVolumeClaim", {})
                if claim.get("readOnly") is False:
                    del claim["readOnly"]
            for mount in spec["containers"][0]["volumeMounts"]:
                if mount.get("readOnly") is False:
                    del mount["readOnly"]
            if scenario == "mutated-job":
                spec["containers"][0]["securityContext"]["privileged"] = True
            elif scenario == "mutated-job-env":
                spec["containers"][0]["env"] = [{"name": "UNEXPECTED_ENV", "value": "fixture"}]
            elif scenario == "mutated-job-env-from":
                spec["containers"][0]["envFrom"] = [{"configMapRef": {"name": "fixture"}}]
            elif scenario == "mutated-job-home":
                mount = spec["containers"][0]["volumeMounts"][1]
                del mount["subPath"]
                mount["mountPath"] = "/home/tester"
    else:
        sys.exit("mock received unexpected operation")
    print(json.dumps(output))


if __name__ == "__main__":
    main()

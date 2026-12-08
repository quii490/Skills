#!/usr/bin/env python3
"""Inspect, plan and run a shared pipeline through the checked Pod launcher."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

# The tracked per-skill entrypoint links here. Installed copies are self-contained.
SKILL_DIR = Path(__file__).absolute().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True
from lab_runtime import Cluster, LabError, load_config, owned_path, path_value, private_read

SPEC = SKILL_DIR / "references/adapt_spec.json"
SNAP = SKILL_DIR / "references/code_snapshot.json"
FLAG = re.compile(r"--[A-Za-z0-9][A-Za-z0-9-]*")
ENUMS = {
    "species": {"hg38", "mm10", "mm39"},
    "strand": {"unstranded", "forward", "reverse"},
    "layout": {"auto", "PE", "SE"},
    "preset": {"quick", "standard", "full"},
    "levels": {"peak", "bin", "both"},
    "tier": {"small", "standard", "full"},
    "analysis_profile": {"basic", "full"},
    "assay": {"chipseq", "cutrun", "cuttag"},
    "allow_no_control": {"true", "false"},
    "run_te_locus": {"true", "false"},
    "run_telescope_locus_de": {"true", "false"},
    "run_nuc_phasing": {"true", "false"},
}
COUNT_ROLES = {"threads", "peak_jobs", "max_cpus", "heatmap"}
NUMBER_ROLES = {"padj", "lfc", "basemean"}
OUTPUT_ROLES = {"outdir", "results", "work", "plots"}
MODULE_LISTS = {"only_tools", "skip_tools"}
CUT_MODULE = re.compile(r"(?:locus_atlas|peak_comparison|comparison_panels|analysis\.[a-z][a-z0-9-]{0,62})")


def checked(call):
    if call.returncode:
        raise LabError((call.stderr or call.stdout).strip() or "Pod command failed")
    return call.stdout


def live_hashes(cluster, request):
    return json.loads(checked(cluster.remote(dict(request, mode="hashes"), capture=True)))


def live_help(cluster, request, current, spec):
    return {
        entry: checked(cluster.remote(
            dict(request, mode="help", argv=argv, expected=current), capture=True))
        for entry, argv in spec["entrypoints"].items()
    }


def capabilities(help_by_entry):
    return {entry: sorted(set(FLAG.findall(value))) for entry, value in help_by_entry.items()}


def cache_path(cfg, spec, create=False):
    # Private and keyed by configuration, so another context cannot reuse an
    # unrelated snapshot even when the library code paths have the same names.
    directory = Path.home().resolve()
    for part in (".config", "med-lab", "adapt"):
        directory /= part
        if create:
            directory.mkdir(mode=0o700, exist_ok=True)
        if directory.exists() or directory.is_symlink():
            info = directory.lstat()
            forbidden = 0o077 if part == "adapt" else 0o022
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_mode & forbidden):
                raise LabError("adapter cache needs owned directories without symlinks or shared write access")
    key = hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:16]
    return directory / f"{spec['pipeline']}-{key}.json"


def load_snapshot(cfg, spec):
    cache = cache_path(cfg, spec)
    if cache.exists() or cache.is_symlink():
        return json.loads(private_read(cache))
    return json.loads(SNAP.read_text())


def interface_gaps(spec, available):
    """Check declared roles and the extra flags inserted by the adapter itself."""
    required, optional = [], []
    for name, action in spec["actions"].items():
        flags = set(available.get(action["entry"], []))
        mandatory = set(action["required"] + action.get("force", []))
        for role in sorted(mandatory.union(action.get("optional", [])) - {"background"}):
            if not flags.intersection(spec["roles"][role]):
                (required if role in mandatory else optional).append(f"{name}: {role}")
        implicit = {"--no-resume"} if name == "run" else set()
        if spec["pipeline"] == "rnaseq" and name == "downstream":
            implicit.update({"--tx2gene-path", "--te-annotation-tsv", "--sample-table",
                             "--contrast-file", "--msigdb-allow-download", "--msigdb-cache-dir"})
            if not flags.intersection(spec["roles"]["plots"]):
                required.append("downstream: plots")
        required.extend(f"{name}: {flag}" for flag in sorted(implicit - flags))
    return required, optional


def refresh(cluster, cfg, spec, request, current, *, save=False):
    help_by_entry = live_help(cluster, request, current, spec)
    new = capabilities(help_by_entry)
    if not all(new.values()):
        raise LabError("a pipeline entrypoint returned no supported flags")
    required, optional = interface_gaps(spec, new)
    if required:
        raise LabError("DRIFT: missing required flags: " + ", ".join(required))
    if optional:
        print("Unavailable optional roles: " + ", ".join(optional), file=sys.stderr)
    previous = load_snapshot(cfg, spec).get("capabilities", {})
    record = dict(current, capabilities=new, help=help_by_entry, code_root=request["code"],
                  context=cluster.base[1])
    if not save:
        return record
    path = cache_path(cfg, spec, create=True)
    fd, name = tempfile.mkstemp(prefix=".snapshot-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(record, output, indent=2)
            output.write("\n")
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)
    # Surface flag changes so the caller can review semantics before running.
    for entry, flags in new.items():
        added = sorted(set(flags) - set(previous.get(entry, [])))
        removed = sorted(set(previous.get(entry, [])) - set(flags))
        print(f"{entry}: +{' '.join(added)}  -{' '.join(removed)}", file=sys.stderr)
    print(f"Saved private snapshot {path}", file=sys.stderr)
    return record


def matches(snapshot, request, current, cluster):
    return (snapshot.get("code_root") == request["code"]
            and snapshot.get("context", cluster.base[1]) == cluster.base[1]
            and all(snapshot.get(key) == current[key] for key in ("files", "git_head")))


def validated_args(args, spec, cfg):
    action = spec["actions"].get(args.action)
    if action is None:
        raise LabError(f"unknown action {args.action}; choose from {', '.join(spec['actions'])}")
    required = action.get("required", [])
    forced = action.get("force", [])
    allowed = set(required) | set(forced) | set(action.get("optional", []))
    booleans = set(spec.get("booleans", []))
    pairs = {}
    tokens = iter(args.rest)
    for token in tokens:
        if token == "--extra" or token.startswith("--extra="):
            raise LabError("--extra was removed; use a named role from the pipeline specification")
        if not FLAG.fullmatch(token):
            raise LabError(f"invalid option {token}")
        role = token[2:].replace("-", "_")
        if role not in allowed or role in pairs:
            raise LabError(f"unexpected or repeated option {token} for {args.action}")
        if role in booleans:
            pairs[role] = True
            continue
        value = next(tokens, "")
        if not value or value.startswith("--"):
            raise LabError(f"{token} requires a value")
        if role in OUTPUT_ROLES:
            pairs[role] = owned_path(value, cfg["LAB_HOME"], token)
        elif role in {"fastq", "reference_bundle"}:
            path = path_value(value, token)
            if role == "reference_bundle":
                pairs[role] = owned_path(str(path), cfg["LAB_REFERENCE"], token)
            else:
                pairs[role] = str(path)
        elif role in ENUMS:
            if value not in ENUMS[role] or (role == "species" and spec["pipeline"] == "cutrun" and value == "mm10"):
                raise LabError(f"unsupported value for {token}")
            pairs[role] = value
        elif role in COUNT_ROLES:
            if not re.fullmatch(r"[1-9][0-9]{0,7}", value):
                raise LabError(f"{token} requires a positive integer")
            pairs[role] = value
        elif role in NUMBER_ROLES:
            if not re.fullmatch(r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value):
                raise LabError(f"{token} requires a nonnegative number")
            if not math.isfinite(float(value)):
                raise LabError(f"{token} requires a finite number")
            if role == "padj" and not 0 < float(value) <= 1:
                raise LabError("--padj must be greater than 0 and at most 1")
            pairs[role] = value
        elif role == "max_mem":
            if not re.fullmatch(r"[1-9][0-9]*(?:\.[0-9]+)? ?(?:[KMGT]i?B|B)", value, re.IGNORECASE):
                raise LabError(f"{token} requires a memory size such as '120 GB'")
            pairs[role] = value
        elif role == "profile" or role in MODULE_LISTS:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*(?:,[A-Za-z0-9][A-Za-z0-9_-]*)*", value):
                raise LabError(f"{token} requires comma-separated names")
            pairs[role] = value
        elif role == "modules":
            names = value.split(",")
            if len(value) > 4096 or len(names) != len(set(names)) or not all(CUT_MODULE.fullmatch(n) for n in names):
                raise LabError("--modules requires distinct supported names or analysis IDs")
            pairs[role] = value
        else:
            raise LabError(f"{token} has no input validation rule")
    for role in required:
        if role not in pairs:
            raise LabError(f"missing --{role.replace('_', '-')} (required for {args.action})")
    pairs.update({role: True for role in forced})
    output = pairs.get("results") or pairs["outdir"]
    for role in ("work", "plots"):
        if role in pairs:
            pairs[role] = owned_path(pairs[role], output, f"--{role}")
    return action["entry"], pairs


def pipeline_request(spec, snapshot, request, entry, pairs, args):
    argv = list(spec["entrypoints"][entry])
    flags = set(snapshot["capabilities"].get(entry, []))
    if spec["pipeline"] == "rnaseq" and entry == "downstream":
        pairs.setdefault("plots", pairs["results"] + "/plots")
    for role, value in pairs.items():
        # The adapter supervises foreground wrappers and records their exit codes.
        if role == "background":
            continue
        flag = next((f for f in spec["roles"][role] if f in flags and FLAG.fullmatch(f)), None)
        if not flag:
            raise LabError(f"pipeline entrypoint {entry} does not support the {role} role")
        argv.append(flag)
        if value is not True:
            argv.append(value)
    if args.action == "run" and not pairs.get("resume"):
        if "--no-resume" not in flags:
            raise LabError(f"DRIFT: {entry} lacks the flag for a fresh run (--no-resume)")
        argv.append("--no-resume")
    output = pairs.get("results") or pairs["outdir"]
    return dict(
        request, argv=argv, expected={key: snapshot[key] for key in ("files", "git_head")},
        pipeline=spec["pipeline"], output=output, action=args.action,
        options=pairs, use_existing=args.use_existing, confirm=getattr(args, "confirm", None),
        skip_shared_cache=args.skip_shared_cache,
        reads=[[value, role] for role, value in pairs.items() if role in {"fastq", "reference_bundle"}],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("refresh", help="review the current pipeline and store its capabilities privately")
    check = sub.add_parser("check")
    check.add_argument("--deep", action="store_true")
    flags = sub.add_parser("flags")
    flags.add_argument("--help-text", action="store_true")
    for name in ("plan", "run"):
        command = sub.add_parser(name)
        command.add_argument("--use-existing", action="store_true",
                             help="include existing project outputs in the reviewed write scope")
        if SPEC.parent.parent.name.startswith("rnaseq"):
            command.add_argument("--skip-shared-cache", action="store_true",
                                 help="skip copying cache files from the maintainer's shared reference path")
        else:
            command.set_defaults(skip_shared_cache=False)
        if name == "run":
            command.add_argument("--confirm", required=True, help="ID of the plan approved by the user")
        command.add_argument("action")
        command.add_argument("rest", nargs=argparse.REMAINDER)
    design = sub.add_parser("design", help="read the current project sample and comparison tables")
    design.add_argument("--results", required=True)
    design.set_defaults(run_id=None)
    for name in ("status", "progress", "logs", "verify", "report", "plan-stop", "stop"):
        command = sub.add_parser(name)
        command.add_argument("--results", required=True)
        command.add_argument("--run-id")
        if name == "stop":
            command.add_argument("--confirm", required=True)
        if name in ("progress", "logs"):
            command.add_argument("--tail", type=int, default=20)
    args = parser.parse_args()
    cfg, spec = load_config(), json.loads(SPEC.read_text())
    probe = {"code": cfg[spec["code_var"]], "files": spec["files"],
             "optional_files": spec.get("optional_files", [])}
    if args.cmd == "flags":
        snapshot = load_snapshot(cfg, spec)
        for entry, flags in snapshot["capabilities"].items():
            print(f"== {entry}")
            if args.help_text:
                help_text = snapshot.get("help", {}).get(entry)
                print(help_text or (SKILL_DIR / "references/generated" / f"help_{entry}.txt").read_text())
            else:
                print("\n".join(flags))
        return 0

    if args.cmd in ("plan", "run"):
        entry, pairs = validated_args(args, spec, cfg)
        if args.cmd == "run" and not re.fullmatch(r"[a-f0-9]{64}", args.confirm):
            raise LabError("run requires the full approved plan ID")
    elif args.cmd not in ("check", "refresh"):
        output = owned_path(args.results, cfg["LAB_HOME"], "--results")
        tail = getattr(args, "tail", 0)
        if not 0 <= tail <= 100 or (args.run_id and not re.fullmatch(r"[a-f0-9]{32}", args.run_id)):
            raise LabError("use a recorded run ID and a tail of at most 100 lines")
        return Cluster(cfg).remote({
            "mode": "inspect", "output": output, "pipeline": spec["pipeline"],
            "view": args.cmd, "run_id": args.run_id, "tail": tail,
            "confirm": getattr(args, "confirm", None),
        }).returncode
    cluster = Cluster(cfg)
    current = live_hashes(cluster, probe)
    if args.cmd == "refresh":
        refresh(cluster, cfg, spec, probe, current, save=True)
        return 0
    snapshot = load_snapshot(cfg, spec)
    changed = not matches(snapshot, probe, current, cluster)
    if changed or (args.cmd == "check" and args.deep):
        snapshot = refresh(cluster, cfg, spec, probe, current)
    if args.cmd == "check":
        required, optional = interface_gaps(spec, snapshot["capabilities"])
        if required or (args.deep and optional):
            raise LabError("DRIFT: missing flags: " + ", ".join(required + optional))
        print(f"OK: {spec['pipeline']} {'declared' if args.deep else 'required'} flags verified ({current['git_head']})")
        return 0

    required, _ = interface_gaps(spec, snapshot["capabilities"])
    if required:
        raise LabError("DRIFT: missing required flags: " + ", ".join(required))
    request = pipeline_request(spec, snapshot, probe, entry, pairs, args)
    return cluster.remote(dict(request, mode="plan" if args.cmd == "plan" else "pipeline")).returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (LabError, OSError, ValueError, KeyError) as error:
        sys.exit(f"ERROR: {error}")

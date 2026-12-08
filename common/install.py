"""Install the five lab skills and retain replaced files as private backups."""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
import fcntl
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

from lab_runtime import LabError, private_read, validate_config

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ("med-pod-exec-lab", "rnaseq-pipeline-lab", "cutrun-pipeline-lab",
          "atacseq-pipeline-lab", "med-gpu-job-lab")


def owned_directory(path, create=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        if not create:
            raise
        path.mkdir(mode=0o700)
        info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022):
        raise LabError(f"expected an owned directory with no group/public write access: {path}")


def prepare_directory(path, home):
    if not path.is_absolute() or ".." in path.parts or not path.is_relative_to(home) or path == home:
        raise LabError("local install paths must be below your home and contain no '..'")
    current = home
    owned_directory(current)
    for part in path.relative_to(home).parts:
        current /= part
        owned_directory(current, create=True)


@contextmanager
def installation_lock(path):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o077):
            raise LabError(f"unsafe installation lock: {path}")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def stage_skill(name, parent):
    target = parent / name
    # The repository links shared entrypoints to common/. The installed
    # directory gets ordinary files so it works as a standalone skill.
    shutil.copytree(ROOT / name, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
    for file in ("lab_runtime.py", "remote_guard.py"):
        shutil.copy2(ROOT / "common" / file, target / "scripts")
    if name.endswith("-pipeline-lab"):
        shutil.copy2(ROOT / "common/project_runtime.py", target / "scripts")
        shutil.copy2(ROOT / "common/shared-pitfalls.md", target / "references")


def new_config(path, values):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as config:
        config.write("# Literal KEY=value settings. This file is data, not a shell script.\n")
        for key, value in values.items():
            config.write(f"{key}={value}\n")


def configure(args):
    supplied = {
        "LAB_CLUSTER_USER": args.cluster_user, "LAB_MAINTAINER": args.maintainer,
        "LAB_SSH_HOST": args.ssh_host, "LAB_NAMESPACE": args.namespace, "LAB_POD": args.pod, "LAB_CONTAINER": args.container,
        "LAB_WORK_ROOT": args.work_root, "LAB_RESULTS_ROOT": args.results_root,
        "LAB_SCRATCH": args.scratch, "LAB_KUBE_CONTEXT": args.context,
    }
    cfg = validate_config(supplied)
    return {key: cfg[key] for key in supplied}


def install(args):
    home = Path.home()
    target = Path(args.target).expanduser().absolute()
    policy = home / ".config/med-lab"
    config = policy / "config.env"
    if target.is_relative_to(policy) or policy.is_relative_to(target):
        raise LabError("skill installation target and med-lab configuration must be separate")
    values = None if args.no_config else configure(args)
    prepare_directory(target, home)
    if values is not None:
        prepare_directory(policy, home)

    with ExitStack() as stack:
        stack.enter_context(installation_lock(target / ".med-lab-install.lock"))
        if values is not None:
            stack.enter_context(installation_lock(policy / ".med-lab-config.lock"))
        existing = []
        for name in SKILLS:
            destination = target / name
            if destination.exists() or destination.is_symlink():
                owned_directory(destination)
                existing.append(name)
        if existing and not args.force:
            raise LabError("skills already exist; use --force to retain a backup and install the update")
        config_exists = values is not None and (config.exists() or config.is_symlink())
        if config_exists:
            private_read(config)
        update_config = values is not None and (args.force or not config_exists)

        # Stage every file before moving an existing installation.
        with tempfile.TemporaryDirectory(prefix=".med-lab-stage-", dir=target.parent) as directory:
            staged = Path(directory)
            for name in SKILLS:
                stage_skill(name, staged)
            previous = Path(tempfile.mkdtemp(prefix=".med-lab-backup-", dir=target.parent)) if existing else None
            config_stage = None
            if update_config:
                config_stage = Path(tempfile.mkdtemp(prefix=".med-lab-config-", dir=policy))
                new_config(config_stage / "new.env", values)

            installed, moved = [], []
            try:
                for name in SKILLS:
                    dest = target / name
                    if name in existing:
                        saved = previous / name
                        dest.rename(saved)
                        moved.append((dest, saved))
                    (staged / name).rename(dest)
                    installed.append((dest, staged / name))
                if update_config:
                    if config_exists:
                        saved = config_stage / "previous.env"
                        config.rename(saved)
                        moved.append((config, saved))
                    (config_stage / "new.env").rename(config)
                    installed.append((config, config_stage / "new.env"))
            except BaseException:
                # Move new files back before restoring anything. Keep backups
                # available even if an OS error prevents automatic rollback.
                try:
                    for dest, source in reversed(installed):
                        dest.rename(source)
                    for dest, saved in reversed(moved):
                        saved.rename(dest)
                except OSError as exc:
                    raise LabError(f"installation interrupted, check backups at {previous} and {config_stage}") from exc
                raise
            if previous is not None:
                print(f"Previous skills saved in {previous}")
            if config_exists and update_config:
                print(f"Previous config saved in {config_stage / 'previous.env'}")
            elif config_stage is not None:
                config_stage.rmdir()
        if update_config:
            print(f"WROTE {config}")
        elif config_exists:
            print(f"KEEP existing config: {config}")
        print(f"INSTALLED to {target}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", default=str(Path.home() / ".dsh/skills"))
    parser.add_argument("--cluster-user", default="")
    parser.add_argument("--namespace", default="")
    parser.add_argument("--maintainer", default="machicheng")
    parser.add_argument("--work-root", default="")
    parser.add_argument("--results-root", default="")
    parser.add_argument("--scratch", default="")
    parser.add_argument("--ssh-host", default="", help="SSH alias for a personal login to the selected Pod")
    parser.add_argument("--pod", default="")
    parser.add_argument("--container", default="")
    parser.add_argument("--context", default="")
    parser.add_argument("--force", action="store_true", help="retain a backup and replace the installed skills")
    parser.add_argument("--no-config", action="store_true")
    install(parser.parse_args())


if __name__ == "__main__":
    try:
        main()
    except (LabError, OSError) as error:
        sys.exit(f"ERROR: {error}")

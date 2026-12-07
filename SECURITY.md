# Security and safety policy

This repository contains cluster automation skills. They are powerful enough to create files in a shared pod, submit GPU Jobs, and delete data. Treat the rules below as hard requirements for any agent or human using them.

## Accounts

- Use **only your own cluster account** in `LAB_CLUSTER_USER`.
- Never use `sudo`, root-level business commands, or `su -` another person's account.
- Never borrow someone else's kubeconfig, Harbor credentials, or SSH keys.
- `kubectl exec` may land as root; switch to your own account immediately (`su - <you>`) before running any workload command.
- Non-owner validation must use a dedicated test account created by the administrator, with explicit consent.

## Files and directories

- Write only to the current project directory, the DSH workspace, and approved directories under your own `/home/<you>`.
- Never write to another user's home, `/mnt` public read-only paths, or system directories.
- Confirm account, namespace, and absolute target path with the user before any cluster write or long-running job.

## Deletion and moves

- List path, size, reason, and impact first, and wait for explicit per-path approval for **any** delete, move, rename, overwrite, `chmod`, or `chown`.
- Forbidden without explicit approval for the exact command and path: `rm -rf`, `rm -r`, wildcard deletion, `find -delete`, `rsync --delete`, `git clean -fd`, `kubectl delete`, `helm uninstall`.
- Never recursively delete on the cluster. Prefer `mv` to a user-approved `archive/<date>/` directory.
- On the local machine, deletion must go through `~/.dsh/skills/cleanup-sweep/scripts/safe_delete.py` with explicit absolute paths, default dry-run, and `--yes --apply` only after approval.
- Respect read-only data: original FASTQ, raw mass-spec exports, frozen labels, git repositories, and other people's working directories are never cleanup targets.

## Reporting

If a skill or agent violates these rules, stop, report the exact command/path, and do not attempt to hide or silently clean it. For repository issues, open an issue at https://github.com/quii490/Skills/issues.

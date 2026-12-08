# Changelog

## 2026-12-09 Review and onboarding

- Bind plans to input tree metadata and explicit reference bundle checksums.
- Check optional and implicit flags in deep checks and compare packaged entrypoint help in CI.
- Add read-only design table inspection and advisory filesystem space in plans.
- Reject incomplete CUT&RUN summaries and distinguish inherited designs from newly generated ones.
- Document a first CUT&RUN session, supported controls, upgrade conditions and a common maintenance checklist.

## 2026-12-08 Project-scoped execution

- Added read-only planning and explicit confirmation for analysis, project scripts, and Job submission.
- Kept work in the native result layout and recorded progress, terminal status, and artifact evidence per run.
- Verified current pipeline entrypoints and added support for selected TE locus, reporting, and ATAC parameters.
- Added project-scoped RNA cache seeding from shared data and preserved non-root SSH support.
- Enforced read-only mounts outside approved project scopes, verified existing outputs before reuse, and limited Job writes to the selected PVC subdirectory.
- Added planned CUT&RUN downstream profiles and module selection for the unified pipeline from `39c84aa`.

## 2026-12-07 Security hardening

- Fixed the remote preflight for standard Conda layouts and completed snapshot hashes for the reviewed RNA-seq and CUT&RUN revisions.
- Made Job preflight reject environment variables or sources added by admission.
- Bound Pod execution to authenticated identity and verified non-root security settings.
- Confined pipeline outputs and caches to checked user paths. Removed raw argument tails and restored automatic capability discovery on drift with required flag checks.
- Replaced privileged Helm submission with direct unprivileged Jobs using PVCs and an existing imagePullSecret.
- Replaced recursive install upgrades with private backups. Removed shell evaluation of configuration and arbitrary cleanup.
- Added offline regression tests for the installed entrypoints.

## 2026-12-07

- Documentation/security: removed personal-account examples; added an explicit "never `su -` another person" policy and dedicated-test-account requirement.
- Added `SECURITY.md` and README rules: no root business commands, only own/approved directories, no `rm -rf` or recursive deletion, and explicit per-path approval for any delete/move/chmod.
- `med-pod-exec-lab` and `med-gpu-job-lab` cleanup steps now require confirmation; no runtime behavior change; offline tests unchanged.

## 2026-11-13

- Audit against current med.thu pipelines:
  - CUT&RUN code at `8e394ea` (annotate drops peaks on contigs absent from TxDb; summarize_peaks keeps trailing empty fields).
  - Added CUT&RUN immutable reference bundles (`hg38_20261102_v1`, `mm39_20261102_v1`) to the shared skill and `check_remote_env.sh`.
  - RNA-seq `9158a8b` and ATAC help/flags remain consistent with snapshots.
- Added `med-gpu-job-lab` (own Harbor credentials, per-user namespace/values).
- Added `pipeline_adapt.py`: `check`, `refresh`, `plan`, `run` with automatic refresh on pipeline code changes and role/alias-based flag resolution.
- Removed `code_drift.sh` (superseded by `pipeline_adapt.py`).
- Made tests portable (macOS/Linux) and added GitHub Actions.

## 2026-10-31

- Initial shared bundle: `med-pod-exec-lab`, `rnaseq-pipeline-lab`, `cutrun-pipeline-lab`, `atacseq-pipeline-lab`.

# med.thu Job contract

`gpu_job.py` creates a `batch/v1` Job in the caller's namespace with the non-root UID/GID validated in the caller's computation Pod. The registry pulls an approved digest using an existing `imagePullSecret` from that namespace. The launcher needs the Secret name.

Supply an existing project below `/home/<account>`. The PVC root must correspond to that account's home. Only the approved project subdirectory is mounted at its original path, using Kubernetes `subPath`. Optional shared and public PVCs mount read-only at non-overlapping `LAB_CODE_ROOT` and `/mnt/data1/lanPublic/input`. The image needs Python 3, Bash and the software used by the command. The administrator owns the identity and PVC mappings and enforces them at admission.

CPU, memory and GPU requests equal their limits. GPU count uses `nvidia.com/gpu`. The Job sends stdout/stderr to Kubernetes logs. Task files and results stay on the personal volume. Review the Job and Pod events if scheduling or image pulls fail.

The old `med-helm/med 1.1.0` chart used a privileged container to start SSSD/SSH and switch accounts. The repository disables that entrypoint. Existing jobs and old local credential files require separate review by their owner.

A server dry-run validates the Job object returned by admission. The cluster's Pod admission rules, quotas, image pulls and actual mounts need verification on a dedicated test account.

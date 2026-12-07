#!/usr/bin/env bash
# Keep existing callers from accidentally using the privileged legacy Job path.
echo 'ERROR: the privileged Helm renderer was retired. Use gpu_job.py plan or submit with administrator-provisioned PVCs and imagePullSecret.' >&2
exit 2

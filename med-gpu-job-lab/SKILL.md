---
name: med-gpu-job-lab
description: "在 med.thu 本人 namespace 预检、提交和监控非特权 GPU/CPU Job。使用管理员提供的 PVC、已批准的镜像和个人 imagePullSecret。Use for non-root batch Jobs on med.thu with approved per-user storage and resource requests."
---

# Med GPU/CPU Job

管理员需要提供本人 namespace 的 `LAB_GPU_HOME_PVC` 和 `LAB_GPU_IMAGE_PULL_SECRET`。共享 pipeline 及公共数据可选 `LAB_GPU_SHARED_PVC` 和 `LAB_GPU_INPUT_PVC`，以只读方式使用。配置字段只记录 Kubernetes 对象名。使用现有的已验证计算 Pod 来核对本人 UID/GID。

```bash
source "$SKROOT/med-pod-exec-lab/scripts/lab_config.sh"
GPU="$SKROOT/med-gpu-job-lab/scripts/gpu_job.py"
python3 "$GPU" check
```

把 `JOB_IMAGE` 设置为管理员批准的 `base.med.thu/…@sha256:…`。以已存在的个人项目目录作为 `--workdir`，例如 `"$LAB_WORK_ROOT/train"`。先用 `plan` 完成服务器 dry-run。获得本次 Job 提交授权后，用同样的参数运行 `submit`。

```bash
job_args=(--name lab-train --image "$JOB_IMAGE" --workdir "$LAB_WORK_ROOT/train"
          --script 'python3 train.py' --cpu 8 --memory-gi 32 --gpu 1)
python3 "$GPU" plan "${job_args[@]}"
python3 "$GPU" submit "${job_args[@]}"
```

纯 CPU 工作设 `--gpu 0`。命令和参数会写入 Job 模板，避免凭据或令牌进入其中。向管理员确认资源配额、镜像和节点调度。不要再用旧版 privileged Helm Chart 或生成带密码的 values 文件。

```bash
kubectl get jobs -n "$LAB_NAMESPACE"
kubectl logs -n "$LAB_NAMESPACE" job/lab-train
```

查看 Pending 或失败的 Job 时读 Pod events。清理前先收集日志和结果，核对精确 Job 名称及其所属 namespace 并获用户授权。

- [集群约定](references/cluster-contract.md)

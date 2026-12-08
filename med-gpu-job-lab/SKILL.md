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

把 `JOB_IMAGE` 设置为管理员批准的 `base.med.thu/…@sha256:…`。让用户指定已存在的个人项目目录作为 `--workdir`。Job 只把个人卷中的这个子目录挂为可写，另有本次 Job 的临时卷。先用 `plan` 完成服务器 dry-run。向用户展示命令、资源、存储、已有内容及具体写入或覆盖范围，再提交经确认的同一计划。

```bash
job_args=(--name lab-train --image "$JOB_IMAGE" --workdir "$PROJECT_DIR" --use-existing
          --script 'python3 train.py' --cpu 8 --memory-gi 32 --gpu 1)
python3 "$GPU" plan "${job_args[@]}"
# 用户同意计划后，填写返回的完整 plan_id。
python3 "$GPU" submit --confirm "$PLAN_ID" "${job_args[@]}"
```

纯 CPU 工作设 `--gpu 0`。命令和参数会写入 Job 模板，避免凭据或令牌进入其中。向管理员确认资源配额、镜像和节点调度。不要再用旧版 privileged Helm Chart 或生成带密码的 values 文件。
目录已有脚本、数据或结果时，核对当前内容并显式用 `--use-existing`。空目录可省略该选项。

```bash
kubectl get jobs -n "$LAB_NAMESPACE"
kubectl logs -n "$LAB_NAMESPACE" job/lab-train
```

查看 Pending 或失败的 Job 时读 Pod events。清理前先收集日志和结果，核对精确 Job 名称及其所属 namespace 并获用户授权。

- [集群约定](references/cluster-contract.md)

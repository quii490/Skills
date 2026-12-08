# Skills for the med.thu cluster

实验室成员可以共用维护者的 pipeline、Conda 环境和参考基因组。管理员把共享资源挂载为只读。分析以成员自己的集群 UID/GID 运行，结果、work 和缓存使用成员本人的目录。

| Skill | 用途 |
|---|---|
| [med-pod-exec-lab](med-pod-exec-lab/SKILL.md) | 查 Pod、检查环境、以本人身份执行命令 |
| [rnaseq-pipeline-lab](rnaseq-pipeline-lab/SKILL.md) | Bulk RNA-seq 上游、TE 定量和差异表达下游 |
| [cutrun-pipeline-lab](cutrun-pipeline-lab/SKILL.md) | CUT&RUN、CUT&Tag 和 ChIP-seq |
| [atacseq-pipeline-lab](atacseq-pipeline-lab/SKILL.md) | Bulk ATAC-seq 上游、可及性与核小体分析 |
| [med-gpu-job-lab](med-gpu-job-lab/SKILL.md) | 在本人 namespace 提交非特权 CPU/GPU Job |

## 使用平台默认 Pod 和 machicheng 的共享环境

成员使用自己的 kubeconfig、SSH 密钥和集群账号。创建 Pod 时请挂载本人 home，并由维护者授权挂载下列共享路径，保留原绝对路径，优先使用只读挂载。仅安装 Skill 无法授予存储权限。不要将整个维护者私人目录开放给其他人。

| 内容 | 默认位置 |
|---|---|
| RNA-seq | `/home/machicheng/RNA-seq/Pipeline/rnaseq` |
| CUT&RUN | `/home/machicheng/CUTnRUN` |
| ATAC-seq | `/home/machicheng/ATAC-seq/pipeline_final` |
| Conda 环境 | `/home/machicheng/.conda/envs/` 下的 `rnaseq`、`downstream`、`chipseq` |
| 参考数据 | `/home/machicheng/reference` |
| Nextflow | `/home/machicheng/softwares/nextflow` |

已有指向本人 Pod 的 SSH 别名时，直接使用该别名。如果需要本地转发，先在单独的终端运行以下命令，将 POD_NAME 换成本人的 Pod 名称。

```bash
LAB_ACCOUNT="$(kubectl auth whoami -o jsonpath='{.status.userInfo.username}')"
kubectl -n "zhaoslab-$LAB_ACCOUNT" get pods
kubectl -n "zhaoslab-$LAB_ACCOUNT" port-forward --address 127.0.0.1 pod/POD_NAME 9999:22
```

在本机 `~/.ssh/config` 中为这个连接配置别名，例如下面的 `LabPod`。首次连接先通过可信渠道核对主机指纹。Skill 使用密钥登录和严格主机密钥校验。

```sshconfig
Host LabPod
    HostName localhost
    Port 9999
```

在仓库目录的另一个终端执行以下命令，按需将 LabPod 替换成已有别名。只有一个运行中的 Pod 时会自动选择，多个时安装参数加 `--pod POD_NAME`。

```bash
LAB_ACCOUNT="$(kubectl auth whoami -o jsonpath='{.status.userInfo.username}')"
ssh -l "$LAB_ACCOUNT" LabPod 'id && uname -n'
SKROOT="$HOME/.codex/skills"
bash install.sh --cluster-user "$LAB_ACCOUNT" --ssh-host LabPod --target "$SKROOT"
bash "$SKROOT/med-pod-exec-lab/scripts/check_remote_env.sh"
python3 "$SKROOT/rnaseq-pipeline-lab/scripts/pipeline_adapt.py" check --deep
```

升级时用 `--force --no-config`，在已有配置中填写 `LAB_SSH_HOST=LabPod`，并将旧的 `LAB_SCRATCH` 改为本人 home 下的私有目录。配置默认维护者为 machicheng，`LAB_CLUSTER_USER` 始终填本人。

SSH 模式核对 API 账号、Pod 主机名、实际 UID/GID 和 home。分析启动前以非 root 身份验证该 Pod 支持进程级挂载隔离，再把获批写入范围以外的文件系统设为只读。GPU Job 需要由管理员配置个人 PVC 和镜像拉取凭据。

## 安装和升级

本机需要 macOS 或 Linux、Bash、Python 3.9+ 和受信任的 `kubectl`。Pod 镜像也需要 Bash 与 Python 3。集群需支持 `kubectl auth whoami`，并由管理员配置下文的权限边界。

```bash
git clone https://github.com/quii490/Skills.git
cd Skills
bash install.sh --cluster-user "$LAB_ACCOUNT" --target "$HOME/.dsh/skills"
```

把 `LAB_ACCOUNT` 设置为自己的集群账号。Codex CLI 用户把安装目录换为 `"$HOME/.codex/skills"`。升级时使用 `--force --no-config` 保留现有配置。安装器先检查全部目标并暂存新版，再把旧版移到安装目录旁的私有备份。它会打印备份路径。首次安装的配置以 600 权限创建。

## 配置和自检

编辑 `~/.config/med-lab/config.env`。每行用一个字面值 `KEY=value`，注释单独占一行。账号、namespace 和 home 必须一致。已有配置里的 `LAB_EXEC_SU=0` 或 `1` 均可删除，运行入口统一要求非 root Pod。

```dotenv
LAB_CLUSTER_USER=lab-example
LAB_NAMESPACE=zhaoslab-lab-example
LAB_KUBE_CONTEXT=
LAB_POD=
LAB_CONTAINER=
LAB_SCRATCH=/tmp/lab-example
```

按部署情况设置 `LAB_CODE_RNA`、`LAB_CODE_CUT`、`LAB_CODE_ATAC`、`LAB_CONDA_ROOT`、`LAB_REFERENCE` 和 `LAB_NEXTFLOW`。仓库默认值沿用维护者的原路径。若 namespace 内已有多个 Running Pod 或目标 Pod 有多个容器，填写对应名称。远端目录参数使用绝对路径和字面路径分量。

```bash
SKROOT="$HOME/.dsh/skills"
source "$SKROOT/med-pod-exec-lab/scripts/lab_config.sh"
bash "$SKROOT/med-pod-exec-lab/scripts/check_remote_env.sh"
```

`REMOTE_ENV_READY` 表示当前实际身份、共享挂载和本人写入目录通过本次检查。检查不会创建目录。平台默认 Pod 请使用上面的 SSH 登录方式。

## 确认项目后运行

1. 使用本人账号。缺少输入、输出、样本设计或运行阶段时先问用户。结果目录必须由用户给出并确认，使用本人 home 下的项目绝对路径。
2. 执行 `plan`，把版本、目录、资源参数和额外写入路径给用户核对。复用时展示 `write_scope` 的已有目录和文件、`existing_artifacts` 的已知产物以及 `cleanup_scope` 的临时文件范围。大型目录按其一级子目录汇总。分析进程中的输入、参考和共享资源以只读方式访问。
3. 用户同意本次具体操作后，用计划中的完整 `plan_id` 执行同一参数。目标 Pod、版本、参数、输入路径、既有项目或设计变化时重新计划。已有目录需显式使用 `--use-existing`，续跑、重算和可能覆盖的范围先说明。
4. 用 `progress` 查看阶段与日志，结束后用 `verify` 和 `report` 核对状态、产物路径与新旧。删除、移动、覆盖已有用户文件或修改权限时，逐项说明影响并另行确认。

```bash
RNA="$SKROOT/rnaseq-pipeline-lab/scripts/pipeline_adapt.py"
# RESULT_DIR、FASTQ_DIR、SPECIES 和 STRAND 由用户提供或确认。
rna_args=(--fastq "$FASTQ_DIR" --results "$RESULT_DIR" --species "$SPECIES"
          --strand "$STRAND" --background)
python3 "$RNA" plan run "${rna_args[@]}"
# 用户确认计划后，将返回的 plan_id 赋给 PLAN_ID。
python3 "$RNA" run --confirm "$PLAN_ID" run "${rna_args[@]}"
python3 "$RNA" progress --results "$RESULT_DIR"
python3 "$RNA" verify --results "$RESULT_DIR"
```

管线使用原生的阶段目录。Work 默认是 `结果目录/_automation/work`，Skill 的运行记录和私有缓存放在 `结果目录/_automation/skills`。RNA-seq 正式上游的原生 Nextflow launcher 还使用 `/tmp/本人账号/nextflow`，计划会明确列出。其下游从共享缓存读取经过核对的文件，按计划复制到项目内，已有私有缓存保留。各项目使用自己的工作缓存。

适配器在版本变化时读取已知入口的帮助，并匹配已支持的参数。日常使用的 `check`、`plan` 和查询不会写入本地快照缓存。手动 `refresh` 时才保存本机私有快照。维护者负责审阅参数语义、默认值、输入契约和内部写入行为。遇到 `DRIFT` 时报告受影响入口和参数。

预计耗时较长的上游或下游任务，在计划和运行中加 `--background`。启动返回运行编号，关闭连接后也可以用该编号查询。项目查询使用 `status`、`progress`、`logs`、`verify`、`report`，均可用 `--run-id` 选指定运行。停止前执行 `plan-stop`，经用户同意后用 `stop --confirm` 提交停止请求，再复核状态。一般身份诊断用 `lab_exec -- 'id && pwd'`。

## 权限边界与发布验收

仓库入口会检查 authenticated username、Pod UID/GID、容器安全设置、只读挂载和写入目录。Kubernetes RBAC、准入策略和存储权限负责约束绕过本仓库直接提交的请求。管理员配置和专用测试账号验收见 [SECURITY.md](SECURITY.md)。

```bash
bash tests/run_all.sh
```

测试使用本机临时目录和模拟 Kubernetes 响应，覆盖安装备份、账号和 Pod 检查、路径与软链接、三条 pipeline 的计划与执行、GPU Job 的安全参数和取消旧版清理。

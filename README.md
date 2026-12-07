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

SSH 模式核对 API 账号、Pod 主机名、实际 UID/GID 和 home，并限制进程提权。Agent 仅可读取共享资源和原始输入，写入范围限于本人项目与私有缓存。共享路径自检验证可读性，系统级防写依赖挂载和 ACL。RNA-seq 还会检查 `/tmp/本人账号/nextflow` 的父目录权限。GPU Job 仍需个人 PVC 和镜像拉取凭据。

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
LAB_WORK_ROOT=/home/lab-example/lab-work
LAB_RESULTS_ROOT=/home/lab-example/lab-results
LAB_SCRATCH=/tmp/lab-example
```

按部署情况设置 `LAB_CODE_RNA`、`LAB_CODE_CUT`、`LAB_CODE_ATAC`、`LAB_CONDA_ROOT`、`LAB_REFERENCE` 和 `LAB_NEXTFLOW`。仓库默认值沿用维护者的原路径。若 namespace 内已有多个 Running Pod 或目标 Pod 有多个容器，填写对应名称。远端目录参数使用绝对路径和字面路径分量。

```bash
SKROOT="$HOME/.dsh/skills"
source "$SKROOT/med-pod-exec-lab/scripts/lab_config.sh"
bash "$SKROOT/med-pod-exec-lab/scripts/check_remote_env.sh"
```

`REMOTE_ENV_READY` 表示当前实际身份、共享挂载和本人写入目录通过本次检查。检查不会创建目录。平台默认 Pod 请使用上面的 SSH 登录方式。

## 运行分析

严格模式要求 FASTQ 输入树以只读方式挂载，内部链接须指向树内。建议个人输入也使用独立只读挂载，避免在容器内暴露同一数据的可写路径。

三条 pipeline 均通过 `pipeline_adapt.py`。先用 `check --deep` 检查版本和参数。版本变化时自动读取只读管线的帮助，匹配已支持的参数别名并缓存。遇到 `DRIFT` 时停止并联系维护者检查接口。参数语义、默认行为和新增必填项仍需维护者核对。快照更新写入本人本机的私有缓存。适配器只接受经过定义和校验的参数，遇到未支持的 flag 时更新并审查 `adapt_spec.json`。

```bash
RNA="$SKROOT/rnaseq-pipeline-lab/scripts/pipeline_adapt.py"
result="$LAB_RESULTS_ROOT/project-rna"
work="$LAB_WORK_ROOT/project-rna"
fastq="/mnt/data1/lanPublic/input/project/fastq"

python3 "$RNA" check --deep
python3 "$RNA" plan run --fastq "$fastq" --results "$result" --work "$work" \
  --species hg38 --strand reverse --resume --background
python3 "$RNA" run run --fastq "$fastq" --results "$result" --work "$work" \
  --species hg38 --strand reverse --resume --background
```

`plan` 会检查 Pod 内实际路径并打印一条在本机运行的命令。`run` 会重新核对身份、版本和路径，再建立工作目录并启动分析。CUT&RUN 和 ATAC-seq 的 manifest 初始化、预览及下游示例见各自的 Skill。运行前核对样本设计及对照，尤其是 CUT&RUN 的 IgG/Input 和 RNA-seq 的 case/control。

Pod 常规诊断可以使用 `lab_pod` 和 `lab_exec -- 'id && pwd'`。CPU/GPU Job 通过非特权 Job 入口提交，具体参数见 [GPU 使用说明](med-gpu-job-lab/SKILL.md)。

## 权限边界与发布验收

仓库入口会检查 authenticated username、Pod UID/GID、容器安全设置、只读挂载和写入目录。Kubernetes RBAC、准入策略和存储权限负责约束绕过本仓库直接提交的请求。管理员配置和专用测试账号验收见 [SECURITY.md](SECURITY.md)。

```bash
bash tests/run_all.sh
```

测试使用本机临时目录和模拟 Kubernetes 响应，覆盖安装备份、账号和 Pod 检查、路径与软链接、三条 pipeline 的计划与执行、GPU Job 的安全参数和取消旧版清理。

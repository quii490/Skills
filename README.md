# Skills for the med.thu cluster

实验室成员可以共用维护者的 pipeline、Conda 环境和参考基因组。管理员把共享资源挂载为只读。分析以成员自己的集群 UID/GID 运行，结果、work 和缓存使用成员本人的目录。

| Skill | 用途 |
|---|---|
| [med-pod-exec-lab](med-pod-exec-lab/SKILL.md) | 查 Pod、检查环境、以本人身份执行命令 |
| [rnaseq-pipeline-lab](rnaseq-pipeline-lab/SKILL.md) | Bulk RNA-seq 上游、TE 定量和差异表达下游 |
| [cutrun-pipeline-lab](cutrun-pipeline-lab/SKILL.md) | CUT&RUN、CUT&Tag 和 ChIP-seq |
| [atacseq-pipeline-lab](atacseq-pipeline-lab/SKILL.md) | Bulk ATAC-seq 上游、可及性与核小体分析 |
| [med-gpu-job-lab](med-gpu-job-lab/SKILL.md) | 在本人 namespace 提交非特权 CPU/GPU Job |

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

`REMOTE_ENV_READY` 表示当前实际身份、共享挂载和本人写入目录通过本次检查。检查不会创建目录。Pod 如果仍以 root 启动，请由管理员提供非特权 Pod。

## 运行分析

FASTQ 输入树必须以只读方式挂载，内部链接须指向树内。个人输入也需独立只读挂载，避免在容器内暴露同一数据的可写路径。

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

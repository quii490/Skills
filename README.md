# 在 med.thu 集群上用自己的账号分析数据

**第一次用？** 你可以用中文告诉 Agent（能替你操作电脑的助手）想做什么。Skill 是助手使用的操作指南和配套程序。你负责确认样本、对照、结果位置和允许执行的步骤。遇到拿不准的地方，直接说“我不知道，请先解释”。

- **还没装好** → 请管理员协助完成[首次安装和连接](#首次安装和连接)，再回到这里。
- **已经装好** → 先复制下面第一段话。每次只批准你看懂的那一步。
- **已经有结果** → 先查已有运行编号和状态，别从头再跑。旧版用户可看[升级方法](#已安装共享版怎样升级)。

## 例子：第一次跑 CUT&RUN

假设你要比较处理组和未处理组的同一种标记。下面的名字和路径都是虚构示例，**请换成自己的信息**。不知道路径时，请先向交付数据的人索取集群上的完整路径。不要让它遍历整个集群。

### 1. 先把任务说清楚，只做检查

在对话框里发送下面这段话。方括号里的内容可以填“不确定”。

```text
请用共享版 cutrun-pipeline-lab 和我本人的集群账号，先只读检查，不创建目录、不提交任务。
原始数据（FASTQ）在 [集群上的绝对路径]。我想把结果放在 [本人名下的新项目路径]。
实验是 CUT&RUN，物种和参考版本是 [填写或说不确定]，检测的标记是 [填写]。
我想比较 [处理组] 相对于 [未处理组]。样本、重复和 IgG 或 Input 对应关系见 [我的说明]。
请核对当前账号、Pod（集群里运行任务的环境）、共享环境、管线版本和可用空间。把能确认的内容整理成表，缺什么先问我。
只用本人普通权限，不碰别人的目录，不改原始文件和共享环境。不要自行选目录或换用旧版入口。
每次写入前，先说明在哪写、会改动哪些旧结果、使用多少资源，等我确认这一步。
不得自行删除、移动、改权限、强制重算或停止任务。检查不通过就停下来解释。
```

**路径怎么选？** 假设账号是 `lab-example`，原始文件在 `/home/lab-example/raw/cut01`，可指定新目录 `/home/lab-example/cut01_results`。两个目录要分开。不要选整个个人目录、原始数据目录或含其他项目的文件夹。管线可在批准范围内更新生成物，重要旧结果请保留在范围外。

**样本表怎么看？** 以下只示范对应关系。实际配对以实验记录为准，不能靠文件名猜。

| 样本 | 实验条件 | 生物学重复 | 对应背景对照 |
|---|---|---|---|
| A1、A2 | 未处理 | 分别为 1、2 | A1 对 IgG_A1，A2 对 IgG_A2 |
| B1、B2 | 处理 | 分别为 1、2 | B1 对 IgG_B1，B2 对 IgG_B2 |

这里要比较的是 B 相对于 A。IgG 或 Input 用于估计背景，和“未处理组”用途不同。同一样本的 R1、R2 是一对测序文件，不能当作两个生物学重复。缺文件、缺对照、物种不明或不确定哪些样本独立时，先问实验负责人。无对照的探索性分析需要单独同意。

### 2. 分步确认，不用自己输命令

下面每一行都是一次单独的对话。先看助手给出的计划，再决定是否批准。**只读计划不会创建项目，初始化和预览都会写文件。**

| 阶段 | 可以直接发给助手的话 | 何时继续 |
|---|---|---|
| 初始化 | “请先给我只生成样本表的计划。列出账号、输入、输出和可能覆盖的文件。” | 看懂后回复“同意刚才这份初始化计划。只生成样本表，完成后停下。” |
| 核对样本 | “请把生成的样本表逐行展示，核对样本数、文件配对、分组、重复和每个背景对照。列出猜测和缺项。” | 有误先给修改前后对照，经确认后修正设计表并重做计划。无法安全修改时请维护者协助。 |
| 预览 | “请先列出预览计划，包括要复用的项目。等我确认后只做预览，告诉我能否启动。” | 预览检查运行安排，不产生正式分析结果。 |
| 正式分析 | “请列出正式运行计划，说明资源、预计写入范围、是否续跑。确认后在后台运行，发我运行编号和日志位置。” | 看到计划再回复“只同意这次正式运行。结束后先汇报，不自动加跑下游。” |
| 下游分析 | “先检查上一步结果。为了回答 B 相对 A 的问题，还需要哪些分析？请列出实际选中的模块、对比方向和缺少的配置，等我确认。” | 只批准需要的模块。基础报告不一定包含组间比较，不能根据报告标题推断已经做过。 |
| 验收 | “请逐项列出成功、失败、跳过和沿用旧结果的模块，给出每个样本的质量问题、报告路径和本次新增文件。哪些结论目前不能下？” | 对照最初的问题，确认两组、重复、方向和所需产物都正确。 |

助手负责传递计划编号（`plan_id`）。计划有变化就重新看一遍。运行编号（`run_id`）用来找回任务，建议和结果路径一起保存。

### 3. 查进度、断线和失败时怎么说

- **查进度**　“只查询项目 [路径]、运行 [编号]。现在在哪一步？上次有新日志是什么时候？有没有失败或卡住的迹象？没有可靠依据就别估百分比。”
- **连接断了**　“先核对原任务是否仍在运行。找不到记录也不要重复提交。告诉我你能确认什么。”
- **运行失败**　“先解释第一处错误和受影响样本，保留现场。列出可复用结果和要重算的范围，给我续跑计划，先别执行。”
- **想停止**　“只为运行 [编号] 生成停止计划，告诉我会影响哪些结果。等我确认后再停止，保留目录并核对最终状态。”

后台运行允许稍后回来查询。需要持续跟进时，明确告诉助手“请在本次对话中跟进到结束，有失败或需要我决定时通知我”。关闭对话后不要假设会自动收到通知。

### 4. 结果在哪里

以下路径都从你选的结果目录算起。只会出现已执行步骤对应的文件。

| 想看什么 | 位置或判断方法 |
|---|---|
| 样本有没有分错 | `_automation/inputs/manifest.csv`，正式运行后再对照 `manifest/resolved_manifest.csv` |
| 本次任务和日志 | `_automation/skills/runs/<运行编号>/`，中间计算文件通常在 `_automation/work/`，续跑前不要清理 |
| 信号和富集区域 | `05_tracks/` 和 `06_peaks/`，请助手核对每个预期样本 |
| 下游模块和报告 | `09_downstream/module_status_latest.tsv`、`09_downstream/module_status_summary.json` 和生成时的 `09_downstream/run_report.html` |

**看到“完成”还要问三件事**。样本质量是否合格？要求的比较是否真的执行？文件是这次产生的还是以前留下的？助手的 `verify` 只检查关键证据。即使显示通过，也要核对样本质量和每个目标模块。

## 共享版能做哪些事

| 管线 | 可直接通过共享版选择 | 尚未单独开放的例子 |
|---|---|---|
| CUT&RUN / CUT&Tag / ChIP-seq | 初始化、预览、正式运行、续跑、峰和信号轨道分析、下游 basic/full、已配置的峰比较、位点图谱、比较面板、`analysis.ID`、重建报告 | 自定义外部命令、单独调整 spike-in 和重复读段策略 |
| RNA-seq | 从已有 FASTQ 启动、预检、仅比对、链方向、TE 位点、下游模块筛选、差异阈值、重算和续跑 | 从登录号下载、切换比对器、全部绘图细节 |
| ATAC-seq | 初始化、quick/standard/full 预设、核小体相位、续跑、峰或固定区间下游 | 单独切换每项预设内的分析，如 motif 和 footprinting |

预设可能自动包含部分分析。能在原管线帮助里看到某个选项，不代表共享版可以单独控制它。只用已支持的选项，缺功能时请维护者评估，禁止绕开检查拼接任意命令。支持入口、成功运行和科学验收是三个不同的问题。

## 已提供的工具

| Skill | 用途 |
|---|---|
| [med-pod-exec-lab](med-pod-exec-lab/SKILL.md) | 查 Pod、检查环境、以本人身份执行命令 |
| [rnaseq-pipeline-lab](rnaseq-pipeline-lab/SKILL.md) | Bulk RNA-seq 上游、TE 定量和差异表达下游 |
| [cutrun-pipeline-lab](cutrun-pipeline-lab/SKILL.md) | CUT&RUN、CUT&Tag 和 ChIP-seq |
| [atacseq-pipeline-lab](atacseq-pipeline-lab/SKILL.md) | Bulk ATAC-seq 上游、可及性与核小体分析 |
| [med-gpu-job-lab](med-gpu-job-lab/SKILL.md) | 在本人 namespace 提交非特权 CPU/GPU Job |

## 首次安装和连接

在自己的电脑上准备 Git、Bash、Python 3.9+、kubectl 和 SSH。Pod 里需要 Bash、Python 3.9+ 和可用的进程隔离。请管理员确认你能用自己的账号登录 Pod、读取共享目录并写入个人目录。只有安装这一步需要下载 Skills，分析时直接读取集群上的管线。

在电脑终端中进入一个适合存放仓库的目录，首次执行以下两行。已经下载过的请打开原来的 Skills 文件夹。

```bash
git clone https://github.com/quii490/Skills.git
cd Skills
```

### 使用平台默认 Pod 和共享环境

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

保持转发窗口开启。在另一个终端先进入下载的 Skills 文件夹，再执行以下命令。将 LabPod 换成你的别名。DSH 用户将下方 SKROOT 改为 `"$HOME/.dsh/skills"`。只有一个运行中的 Pod 时会自动选择，多个时安装参数加 `--pod POD_NAME`。

```bash
LAB_ACCOUNT="$(kubectl auth whoami -o jsonpath='{.status.userInfo.username}')"
ssh -l "$LAB_ACCOUNT" LabPod 'id && uname -n'
SKROOT="$HOME/.codex/skills"
bash install.sh --cluster-user "$LAB_ACCOUNT" --ssh-host LabPod --target "$SKROOT"
bash "$SKROOT/med-pod-exec-lab/scripts/check_remote_env.sh"
python3 "$SKROOT/cutrun-pipeline-lab/scripts/pipeline_adapt.py" check --deep
```

看到 `REMOTE_ENV_READY` 和 `OK: cutrun declared flags verified` 后，在 Agent 中新开对话，请它确认已找到 `cutrun-pipeline-lab`。如果缺少共享挂载、主机指纹不符或出现权限错误，停止并找管理员。不要把密钥、密码、完整配置或原始数据贴到聊天里。

### 已安装共享版，怎样升级

在仓库目录先查看 `git status`，有自己的改动时请维护者协助。确认可升级后按顺序执行，每步成功再继续。DSH 用户同样替换 SKROOT。

```bash
git pull --ff-only origin main
SKROOT="$HOME/.codex/skills"
bash install.sh --target "$SKROOT" --force --no-config
bash "$SKROOT/med-pod-exec-lab/scripts/check_remote_env.sh"
python3 "$SKROOT/cutrun-pipeline-lab/scripts/pipeline_adapt.py" check --deep
```

升级会保留现有配置并打印旧版备份位置。旧个人版与共享版名称不同，只有旧个人版时按首次安装处理。配置默认维护者为 machicheng，`LAB_CLUSTER_USER` 始终填本人。平台 Pod 的原有配置请核对 `LAB_SSH_HOST` 和个人临时目录。

## 配置和自检

编辑 `~/.config/med-lab/config.env`。每行用一个字面值 `KEY=value`，注释单独占一行。账号、namespace 和 home 必须一致。已有配置里的 `LAB_EXEC_SU=0` 或 `1` 均可删除，任务必须以非 root 身份运行。下面是平台 Pod 的示例，请将 lab-example 换成本人账号。

```dotenv
LAB_CLUSTER_USER=lab-example
LAB_NAMESPACE=zhaoslab-lab-example
LAB_KUBE_CONTEXT=
LAB_POD=
LAB_CONTAINER=
LAB_SSH_HOST=LabPod
LAB_SCRATCH=/home/lab-example/.med-lab/scratch
```

按部署情况设置 `LAB_CODE_RNA`、`LAB_CODE_CUT`、`LAB_CODE_ATAC`、`LAB_CONDA_ROOT`、`LAB_REFERENCE` 和 `LAB_NEXTFLOW`。仓库默认值沿用维护者的原路径。若 namespace 内已有多个 Running Pod 或目标 Pod 有多个容器，填写对应名称。远端目录参数使用绝对路径和字面路径分量。

```bash
SKROOT="$HOME/.codex/skills"  # DSH 用户改成 "$HOME/.dsh/skills"
source "$SKROOT/med-pod-exec-lab/scripts/lab_config.sh"
bash "$SKROOT/med-pod-exec-lab/scripts/check_remote_env.sh"
```

`REMOTE_ENV_READY` 表示本次身份、共享资源访问和隔离能力检查通过，具体项目的写入范围仍需在计划中核对。检查不会创建目录。平台默认 Pod 请使用上面的 SSH 登录方式。

## 给熟悉命令行的用户

在初始化后，可用下列只读命令核对当前设计表。它只读取规定的文件，每份最多 1 MB。表格内容属于项目数据，请勿粘贴到公开渠道。计划中的 `filesystem_free_bytes` 是文件系统剩余空间，个人配额请另行核对。

```bash
CUT="$SKROOT/cutrun-pipeline-lab/scripts/pipeline_adapt.py"
python3 "$CUT" design --results "$RESULT_DIR"
```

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

适配器在版本变化时读取已知入口的帮助，并匹配已支持的参数。`check --deep` 还检查声明的可选参数和自动添加的参数。日常使用的 `check`、`plan` 和查询不会写入本地快照缓存。手动 `refresh` 时才保存本机私有快照。维护者负责审阅参数语义、默认值、输入契约和内部写入行为。遇到 `DRIFT` 时报告受影响入口和参数。

预计耗时较长的上游或下游任务，在计划和运行中加 `--background`。启动返回运行编号，关闭连接后也可以用该编号查询。项目查询使用 `status`、`progress`、`logs`、`verify`、`report`，均可用 `--run-id` 选指定运行。停止前执行 `plan-stop`，经用户同意后用 `stop --confirm` 提交停止请求，再复核状态。一般身份诊断用 `lab_exec -- 'id && pwd'`。

## 权限边界与发布验收

仓库入口会检查 authenticated username、Pod UID/GID、容器安全设置、只读挂载和写入目录。Kubernetes RBAC、准入策略和存储权限负责约束绕过本仓库直接提交的请求。管理员配置和专用测试账号验收见 [SECURITY.md](SECURITY.md)。

```bash
bash tests/run_all.sh
```

测试使用本机临时目录和模拟 Kubernetes 响应，覆盖安装备份、账号和 Pod 检查、路径与软链接、三条 pipeline 的计划与执行、GPU Job 的安全参数和取消旧版清理。

## 以后修改管线或新增 Skill

**成员什么时候需要升级？** 管线仅修正内部实现、已支持的参数仍兼容时，成员通常可以继续用现有共享版。入口文件或已跟踪版本变化后，下次计划会重新读取帮助。新增开关、改变参数含义、改变输出目录或新增管线时，由维护者先审阅。需要新功能或本地安全修复时再升级本机。GitHub 更新不会自动替换已安装的文件。

**维护者每次按同一顺序处理。** 详细清单见 [AGENTS.md](AGENTS.md)。可以把下面一段连同修改说明发给维护助手。

```text
请按本仓库 AGENTS.md 审阅 [管线名称和改动位置]。先以本人普通账号只读核对版本、入口、参数、
默认值、输入、写入和清理范围。列出自动兼容、需要适配、未开放的功能。沿用统一的计划确认、
项目隔离、进度查询和结果验收。同步测试、快照、使用说明和新手示例。
先报告测试目录、输入和清理范围，得到授权再跑集群写入测试。分开说明接口核对、实际运行和未验证项。
```

维护者可在配置完成的仓库根目录逐个检查，每项都应有自己的结果。出现错误时先排查原因。

```bash
for adapter in *-pipeline-lab/scripts/pipeline_adapt.py
do
  echo "$adapter"
  python3 "$adapter" check --deep || break
done
bash tests/run_all.sh
```

`flags --help-text` 展示本机快照里的原管线帮助。共享版实际可选参数以各目录的 `references/adapt_spec.json` 和参数校验为准。仅比对帮助无法发现同名参数含义变化，也无法覆盖未跟踪脚本、环境和参考数据的全部变化。

---
name: rnaseq-pipeline-lab
description: "共享版 med.thu bulk RNA-seq 流程：使用维护者只读的代码与 conda 环境，把结果/work 写到你自己的 /home/你的账号；支持从 FASTQ 起跑、只跑下游、续跑和验收。Run the med.thu RNA-seq pipeline with a shared read-only code/env install and per-user outputs. 不适用于 CUT&RUN（cutrun-pipeline-lab）或 ATAC（atacseq-pipeline-lab）。"
---

# RNA-seq pipeline (shared)

默认共享代码、参考和环境位于 `/home/machicheng`（Conda 为 `/home/machicheng/.conda/envs`）。平台 Pod 设置 `LAB_SSH_HOST` 后用本人账号登录。代码/环境是维护者的，**只读**；你的输出只能写自己的目录。

> 路径约定：下面用 `$SKROOT` 表示 skill 安装根。DSH 是 `$HOME/.dsh/skills`，Codex 是 `$HOME/.codex/skills`。

## 使用前

```bash
source "$SKROOT/med-pod-exec-lab/scripts/lab_config.sh"
ADAPTER="$SKROOT/rnaseq-pipeline-lab/scripts/pipeline_adapt.py"
bash "$SKROOT/med-pod-exec-lab/scripts/check_remote_env.sh"
python3 "$ADAPTER" check --deep
```

自检通过后在本机使用 `plan` 与 `run`。版本变化时自动读取只读管线的帮助，匹配已支持的参数别名并缓存。遇到 `DRIFT` 时停止并联系维护者检查接口。参数语义、默认行为和新增必填项仍需维护者核对。输出和 work 使用本人项目。核对用户授权、真实集群身份和路径后再写入。

## 运行与复跑

为每个项目设置独立的结果目录名。旧 RNA wrapper 的 `/tmp/<账号>/nextflow/launch` 以结果目录末级名区分历史。

```bash
RES="$LAB_RESULTS_ROOT/project-rna"
WORK="$LAB_WORK_ROOT/project-rna"
rna_args=(--fastq "/home/$LAB_CLUSTER_USER/lab-data/fastq" --results "$RES"
          --work "$WORK" --species hg38 --strand reverse --layout auto
          --resume --max-cpus 24 --max-mem "120 GB")
python3 "$ADAPTER" plan run "${rna_args[@]}"
python3 "$ADAPTER" run run "${rna_args[@]}" --background
```

要让上游 wrapper 做预检，可给 `run run` 加 `--dry-run`。此步骤可能写预检和设计文件。首次运行后先核对 `condition.csv` 和 `contrast.csv`，包括分组和 case/control 方向。

```bash
python3 "$ADAPTER" run downstream --results "$RES" --species hg38 --strand reverse \
  --plots "$LAB_RESULTS_ROOT/project-rna-plots" --padj 0.05 --lfc 0.58 --basemean 10
```

按本次任务明确要求重算时使用 `--no-resume-modules`。复用共享结果进行下游时，把需要的产物复制到自己独立的结果目录。

## 验收

- 上游：`00_refcheck/refcheck.ok`、`multiqc/`、`RUN_MANIFEST.json`；
- 下游：`index.html`、`module_checklist.txt`、`_summary/run_summary.txt`；
- `inherited>0` 时产物可能来自上次，不能宣称“本次重跑”；
- 代码/参数指纹以 `RUN_MANIFEST.json` 和 `_summary/deg_summary.csv` 为准。

## 参考

- [流程约定](references/pipeline-contract.md)
- [共享环境和续跑](references/shared-pitfalls.md)

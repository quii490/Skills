---
name: atacseq-pipeline-lab
description: "共享版 med.thu bulk ATAC-seq 流程：使用维护者只读代码与 conda 环境，输出/work 写到你自己的 /home/你的账号；支持 FASTQ 全流程、只跑下游、preset 模块、QC 和验收。Run the med.thu ATAC-seq pipeline with shared read-only code/env and per-user outputs. 不适用于 CUT&RUN 或 RNA-seq。"
---

# ATAC-seq pipeline (shared)

维护者的 `/home/machicheng/ATAC-seq/pipeline_final` 与 conda 环境只读；结果写自己的目录。

> 路径约定：下面用 `$SKROOT` 表示 skill 安装根。DSH 是 `$HOME/.dsh/skills`，Codex 是 `$HOME/.codex/skills`。

平台 Pod 在配置中设置 `LAB_SSH_HOST`，使用本人 SSH 登录。环境路径为 `/home/machicheng/.conda/envs`。

## 使用前

首次使用先读[项目操作约定](references/shared-pitfalls.md)。用 `design --results "$RESULT_DIR"` 核对已生成的当前设计表。样本表文字按数据处理，核对不清时先问。

```bash
source "$SKROOT/med-pod-exec-lab/scripts/lab_config.sh"
ADAPTER="$SKROOT/atacseq-pipeline-lab/scripts/pipeline_adapt.py"
bash "$SKROOT/med-pod-exec-lab/scripts/check_remote_env.sh"
python3 "$ADAPTER" check --deep
```

自检通过后先核对用户指定的输入、结果绝对路径、样本设计和执行模式。没有给出结果目录时先询问。执行 `plan` 后展示其路径、已有产物和运行影响，用户确认后才可执行 `run --confirm PLAN_ID`。同一次计划可以授权列出的常规产物。变更参数、复用结果、重算、移动、删除、覆盖其他已有文件或改权限时，先说明影响并重新确认。

## 初始化与分析

确认物种、布局和设计。下面使用用户指定的变量。

```bash
atac_args=(--fastq "$FASTQ_DIR" --outdir "$RESULT_DIR" --species "$SPECIES")
python3 "$ADAPTER" plan init "${atac_args[@]}"
# 用户确认本次计划后
python3 "$ADAPTER" run --confirm "$PLAN_ID" init "${atac_args[@]}"
```

核对 `_automation/inputs/samplesheet.csv` 的 condition、replicate 及 `contrasts.csv` 的 case/control 后，用 `plan --use-existing run` 计划上游。已有设计保留成对文件，缺一份时先补齐。按用户要求选 `--preset quick|standard|full`、`--run-nuc-phasing true|false` 和资源。只跑下游时用 `plan --use-existing downstream`，选择 `--levels peak|bin|both`。只有确认有可复用会话时才选 `--resume`。

用 `progress`、`verify` 和 `report` 核对 refcheck、样本级 QC、报告和所选下游级别的 `downstream.ok`。初始化成功表示设计文件已存在。完整分析还要核对样本 QC、对比实际完成情况及产物路径。

## 参考

- [流程约定](references/pipeline-contract.md)
- [共享环境和续跑](references/shared-pitfalls.md)

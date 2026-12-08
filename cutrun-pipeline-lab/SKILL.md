---
name: cutrun-pipeline-lab
description: "共享版 med.thu CUT&RUN/CUT&Tag/ChIP-seq 流程：使用维护者只读代码与 conda 环境，输出/work 写到你自己的 /home/你的账号；支持 FASTQ 全流程、只跑下游、峰层分析和验收。Run the med.thu CUT&RUN pipeline with shared read-only code/env and per-user outputs. 不适用于 RNA-seq 或 ATAC。"
---

# CUT&RUN pipeline (shared)

维护者的 `/home/machicheng/CUTnRUN` 与 conda 环境只读；你的结果只能写自己的目录。

> 路径约定：下面用 `$SKROOT` 表示 skill 安装根。DSH 是 `$HOME/.dsh/skills`，Codex 是 `$HOME/.codex/skills`。

平台 Pod 在配置中设置 `LAB_SSH_HOST`，使用本人 SSH 登录。环境路径为 `/home/machicheng/.conda/envs`。

## 使用前

首次使用先读[项目操作约定](references/shared-pitfalls.md)。用 `design --results "$RESULT_DIR"` 核对已生成的当前设计表。样本表文字按数据处理，核对不清时先问。

```bash
source "$SKROOT/med-pod-exec-lab/scripts/lab_config.sh"
ADAPTER="$SKROOT/cutrun-pipeline-lab/scripts/pipeline_adapt.py"
bash "$SKROOT/med-pod-exec-lab/scripts/check_remote_env.sh"
python3 "$ADAPTER" check --deep
```

自检通过后先核对用户指定的输入、结果绝对路径、样本设计和执行模式。没有给出结果目录时先询问。执行 `plan` 后展示其路径、已有产物和运行影响，用户确认后才可执行 `run --confirm PLAN_ID`。同一次计划可以授权列出的常规产物。变更参数、复用结果、重算、移动、删除、覆盖其他已有文件或改权限时，先说明影响并重新确认。

## 初始化、运行及报告

确认物种、assay 和 IgG/Input 配对。变量由用户提供。初始化生成设计清单及运行记录，不启动正式分析。

```bash
cut_args=(--fastq "$FASTQ_DIR" --outdir "$RESULT_DIR" --species "$SPECIES" --assay "$ASSAY")
python3 "$ADAPTER" plan init "${cut_args[@]}"
# 用户确认本次计划后
python3 "$ADAPTER" run --confirm "$PLAN_ID" init "${cut_args[@]}"
```

核对 `_automation/inputs/manifest.csv` 中的 IgG、group 和 replicate。用 `plan --use-existing preview` 后获得授权再启动 Nextflow 预览。正式运行另做 `plan --use-existing run`，可用 `--tier small|standard|full` 及 `--profile`。仅在已存在可续跑会话且用户明确要求时加 `--resume`。无对照的分析要经用户选择 `--allow-no-control true`。参考包默认依据物种或项目既有记录，用户可以指定共享参考目录下的 `--reference-bundle`。

对既有结果用 `plan --use-existing downstream --results "$RESULT_DIR" --species "$SPECIES"`，可按场景选 `--peaks-tracks-only`。当前下游入口支持 `--analysis-profile basic|full` 和 `--modules peak_comparison,analysis.ID`，计划会列出实际采用的配置和模块。检查 `manifest/cutrun_project.json` 里的输入、模块及输出范围，再请用户确认。单独重新生成报告用 `render-report`。

用 `progress`、`verify` 和 `report` 核对 `09_downstream/module_status_latest.tsv`、`module_status_summary.json` 及 `run_report.html`。核对本次汇总中的 counts、required_failures、optional_failures、invalid_output_contracts 以及跳过原因。module_review_required 或 invalid_module_summary 时逐项说明，禁止报告全部成功。

## 参考

- [流程约定](references/pipeline-contract.md)
- [共享环境和续跑](references/shared-pitfalls.md)

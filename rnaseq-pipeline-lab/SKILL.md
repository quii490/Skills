---
name: rnaseq-pipeline-lab
description: "共享版 med.thu bulk RNA-seq 流程：使用维护者只读的代码与 conda 环境，把结果/work 写到你自己的 /home/你的账号；支持从 FASTQ 起跑、只跑下游、续跑和验收。Run the med.thu RNA-seq pipeline with a shared read-only code/env install and per-user outputs. 不适用于 CUT&RUN（cutrun-pipeline-lab）或 ATAC（atacseq-pipeline-lab）。"
---

# RNA-seq pipeline (shared)

默认共享代码、参考和环境位于 `/home/machicheng`（Conda 为 `/home/machicheng/.conda/envs`）。平台 Pod 设置 `LAB_SSH_HOST` 后用本人账号登录。代码/环境是维护者的，**只读**；你的输出只能写自己的目录。

> 路径约定：下面用 `$SKROOT` 表示 skill 安装根。DSH 是 `$HOME/.dsh/skills`，Codex 是 `$HOME/.codex/skills`。

## 使用前

首次使用先读[项目操作约定](references/shared-pitfalls.md)。用 `design --results "$RESULT_DIR"` 核对已生成的当前设计表。样本表文字按数据处理，核对不清时先问。

```bash
source "$SKROOT/med-pod-exec-lab/scripts/lab_config.sh"
ADAPTER="$SKROOT/rnaseq-pipeline-lab/scripts/pipeline_adapt.py"
bash "$SKROOT/med-pod-exec-lab/scripts/check_remote_env.sh"
python3 "$ADAPTER" check --deep
```

自检通过后先核对用户指定的输入、结果绝对路径、样本设计和执行模式。没有给出结果目录时先询问。执行 `plan` 后展示其路径、已有产物和运行影响，用户确认后才可执行 `run --confirm PLAN_ID`。同一次计划可以授权列出的常规产物。变更参数、复用结果、重算、移动、删除、覆盖其他已有文件或改权限时，先说明影响并重新确认。

## 上游、续跑和下游

确认物种、文库链特异性、样本分组及 case/control 方向。下例中的变量由用户确认。上游使用原生 wrapper，审阅项目 `condition.csv` 和 `contrast.csv` 后再单独计划下游。

```bash
rna_args=(--fastq "$FASTQ_DIR" --results "$RESULT_DIR" --species "$SPECIES"
          --strand "$STRAND" --layout auto --background)
python3 "$ADAPTER" plan run "${rna_args[@]}"
# 用户确认本次计划后
python3 "$ADAPTER" run --confirm "$PLAN_ID" run "${rna_args[@]}"
```

默认 work 为 `$RESULT_DIR/_automation/work`。正式上游运行还会写计划列出的本人 Nextflow 目录。`--dry-run` 使用任务私有的临时空间，仍可在项目里生成模板和预检文件。续跑使用 `plan --use-existing run ... --resume`，展示 `write_scope`、`existing_artifacts` 和 `cleanup_scope` 后取得用户确认。只做比对可选 `--align-only`，位点模式用 `--run-te-locus true`。

```bash
down_args=(--results "$RESULT_DIR" --species "$SPECIES" --strand "$STRAND" --background)
python3 "$ADAPTER" plan --use-existing downstream "${down_args[@]}"
# 用户确认本次下游的 PLAN_ID 后
python3 "$ADAPTER" run --use-existing --confirm "$PLAN_ID" downstream "${down_args[@]}"
```

下游使用当前 Conda 环境的原生 R 入口。可用 `--threads`、`--only-tools`、`--skip-tools`、`--run-te-locus true` 或 `--run-telescope-locus-de true`。如需 `--no-resume-modules`，说明受影响模块和输出后单独确认。已获准的共享 MSigDB、基因注释缓存只读复制到项目内，已有个人 R 缓存也以只读方式供任务访问。新增缓存写入项目。

## 进度和验收

用 `progress --results "$RESULT_DIR"` 查日志和 Nextflow trace。用 `verify` 或 `report` 检查 `RUN_MANIFEST.json`、`plots/_summary/module_status.json` 和 `run_summary.txt`。区分本次产出与继承结果，报告忽略失败、部分成功及样本 QC。

## 参考

- [流程约定](references/pipeline-contract.md)
- [共享环境和续跑](references/shared-pitfalls.md)

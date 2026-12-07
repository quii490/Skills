---
name: cutrun-pipeline-lab
description: "共享版 med.thu CUT&RUN/CUT&Tag/ChIP-seq 流程：使用维护者只读代码与 conda 环境，输出/work 写到你自己的 /home/你的账号；支持 FASTQ 全流程、只跑下游、峰层分析和验收。Run the med.thu CUT&RUN pipeline with shared read-only code/env and per-user outputs. 不适用于 RNA-seq 或 ATAC。"
---

# CUT&RUN pipeline (shared)

维护者的 `/home/machicheng/CUTnRUN` 与 conda 环境只读；你的结果只能写自己的目录。

> 路径约定：下面用 `$SKROOT` 表示 skill 安装根。DSH 是 `$HOME/.dsh/skills`，Codex 是 `$HOME/.codex/skills`。

平台 Pod 在配置中设置 `LAB_SSH_HOST`，使用本人 SSH 登录。环境路径为 `/home/machicheng/.conda/envs`。

## 使用前

```bash
source "$SKROOT/med-pod-exec-lab/scripts/lab_config.sh"
ADAPTER="$SKROOT/cutrun-pipeline-lab/scripts/pipeline_adapt.py"
bash "$SKROOT/med-pod-exec-lab/scripts/check_remote_env.sh"
python3 "$ADAPTER" check --deep
```

自检通过后在本机使用 `plan` 与 `run`。版本变化时自动读取只读管线的帮助，匹配已支持的参数别名并缓存。遇到 `DRIFT` 时停止并联系维护者检查接口。参数语义、默认行为和新增必填项仍需维护者核对。输出和 work 使用本人项目。核对用户授权、真实集群身份和路径后再写入。

## FASTQ、参考包和 manifest

```bash
RES="$LAB_RESULTS_ROOT/project-cutrun"
cut_args=(--fastq "/home/$LAB_CLUSTER_USER/lab-data/cutrun"
          --outdir "$RES" --species hg38 --assay cutrun)
python3 "$ADAPTER" plan init "${cut_args[@]}"
python3 "$ADAPTER" run init "${cut_args[@]}"
```

核对 `$RES/_automation/inputs/manifest.csv` 中的 `igg`、`is_igg`、`group` 和 `replicate`。先在获准目录 `run preview`，查看 `$RES/_automation/preflight_*.json`。正式流程使用冻结参考包。

```bash
python3 "$ADAPTER" run preview "${cut_args[@]}"
python3 "$ADAPTER" run run "${cut_args[@]}" \
  --reference-bundle "$LAB_REFERENCE/CUTnRUN/hg38_20261102_v1/reference_bundle.json" \
  --profile conda,par --resume --background
```

mm39 使用 `$LAB_REFERENCE/CUTnRUN/mm39_20261102_v1/reference_bundle.json`。保持参考包及其绝对路径可读。无 IgG/Input 的探索性分析由使用者明确选择 `--allow-no-control true`，记录限制。

## 下游

```bash
python3 "$ADAPTER" run downstream --results "$RES" --species hg38 \
  --threads 8 --peak-jobs 4 --tier standard --resume
```

`09_downstream/` 会写入目标结果目录。要分析维护者的结果，复制获准使用的阶段产物到自己的结果目录。HOMER 环境使用共享只读安装。

## 验收

- `09_downstream/module_status_summary.json` 的 `counts` 与 `required_failures`；
- `run_report.html`、`qc_metrics.tsv`；
- exit 42 = SKIP；
- `status: PASS` 仍可能有 optional FAIL，必须看 counts；
- n=1 时报告描述性结论。

## 参考

- [流程约定](references/pipeline-contract.md)
- [共享环境和续跑](references/shared-pitfalls.md)

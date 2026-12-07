---
name: atacseq-pipeline-lab
description: "共享版 med.thu bulk ATAC-seq 流程：使用维护者只读代码与 conda 环境，输出/work 写到你自己的 /home/你的账号；支持 FASTQ 全流程、只跑下游、preset 模块、QC 和验收。Run the med.thu ATAC-seq pipeline with shared read-only code/env and per-user outputs. 不适用于 CUT&RUN 或 RNA-seq。"
---

# ATAC-seq pipeline (shared)

维护者的 `/home/machicheng/ATAC-seq/pipeline_final` 与 conda 环境只读；结果写自己的目录。

> 路径约定：下面用 `$SKROOT` 表示 skill 安装根。DSH 是 `$HOME/.dsh/skills`，Codex 是 `$HOME/.codex/skills`。

平台 Pod 在配置中设置 `LAB_SSH_HOST`，使用本人 SSH 登录。环境路径为 `/home/machicheng/.conda/envs`。

## 使用前

```bash
source "$SKROOT/med-pod-exec-lab/scripts/lab_config.sh"
ADAPTER="$SKROOT/atacseq-pipeline-lab/scripts/pipeline_adapt.py"
bash "$SKROOT/med-pod-exec-lab/scripts/check_remote_env.sh"
python3 "$ADAPTER" check --deep
```

自检通过后在本机使用 `plan` 与 `run`。版本变化时自动读取只读管线的帮助，匹配已支持的参数别名并缓存。遇到 `DRIFT` 时停止并联系维护者检查接口。参数语义、默认行为和新增必填项仍需维护者核对。输出和 work 使用本人项目。核对用户授权、真实集群身份和路径后再写入。

## 初始化和分析

```bash
RES="$LAB_RESULTS_ROOT/project-atac"
atac_args=(--fastq "/home/$LAB_CLUSTER_USER/lab-data/atac"
           --outdir "$RES" --species hg38)
python3 "$ADAPTER" plan init "${atac_args[@]}"
python3 "$ADAPTER" run init "${atac_args[@]}"
```

核对 `$RES/_automation/inputs/` 中的 `samplesheet.csv` 和 `contrasts.csv` 后再跑上游。用 quick 跑小规模自检，standard 包含 HOMER，full 启用更多模块。

```bash
python3 "$ADAPTER" run run "${atac_args[@]}" --preset quick \
  --background --resume --max-cpus 24 --max-mem "120 GB"
python3 "$ADAPTER" run downstream --outdir "$RES" --species hg38 --levels both
```

下游会更新 `$RES/08_downstream`。复用共享结果时把所需产物复制到自己独立的结果目录。

## 验收

- `00_refcheck/refcheck.ok`；
- `03_qc/qc_pass_fail.tsv`：样本级 PASS/WARN/FAIL；
- `08_downstream/{peak_level,bin_level}/downstream.ok`；
- `QC_REPORT.md`、`pipeline_report.html`；
- `--init-only`/design 未完成时 exit 0/3 的语义不同，必须读日志。

## 参考

- [流程约定](references/pipeline-contract.md)
- [共享环境和续跑](references/shared-pitfalls.md)

---
name: med-pod-exec-lab
description: "共享版 med.thu Pod 操作。用本人集群身份查询 Pod、检查挂载、读取日志和运行已授权的个人项目脚本。Use for read-only Pod checks and authorized work inside the user's own non-root med.thu Pod. GPU/CPU Job 提交使用 med-gpu-job-lab。"
---

# Med Pod Exec

在本机加载本人配置。DSH 的 `SKROOT` 为 `$HOME/.dsh/skills`，Codex CLI 为 `$HOME/.codex/skills`。

```bash
source "$SKROOT/med-pod-exec-lab/scripts/lab_config.sh"
bash "$SKROOT/med-pod-exec-lab/scripts/check_remote_env.sh"
POD="$(lab_pod)"
lab_exec "$POD" -- 'id && pwd'
```

平台 Pod 通过配置 LAB_SSH_HOST 使用本人的 SSH 别名。使用本 Skill 的身份校验入口。禁止直接 kubectl exec、su、sudo 和切换用户。账号或 Pod 身份不符时停止。SSH 模式只验证共享路径可读，Agent 必须将共享目录和输入视作只读。未配置 SSH 时采用严格非特权 Pod 校验。多个 Running Pod 时设置 `LAB_POD`，多容器时设置 `LAB_CONTAINER`。

日常身份诊断使用 `lab_exec -- 'id && pwd'`。需要运行本人项目脚本时，先用 `lab_plan_exec --project "$PROJECT_DIR" -- "$SCRIPT"` 查看计划。先给用户列出会新建、写入和覆盖的具体路径，再取得确认。使用 `lab_run_exec --project "$PROJECT_DIR" --confirm "$PLAN_ID" -- "$SCRIPT"` 执行同一脚本。脚本文本也可通过 stdin 交给 `lab_plan_exec --stdin` 和 `lab_exec_stdin`，并提供同一项目和确认码。脚本使用本人项目作为工作目录。任意脚本的权限边界依赖存储 ACL，Agent 仍需逐项审阅实际行为。

保留共享代码、环境、参考和原始数据只读。修改、移动、删除或覆盖已存在的文件前，列出来源、目标及影响，单独向用户确认。禁止递归删除项目目录和按关键词批量结束进程。组学任务通过对应 pipeline Skill 的计划、运行和查询入口处理。

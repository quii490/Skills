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

自检要求 Pod 以本人的普通用户 UID/GID 启动，并保护共享挂载。账号不符、Pod 为 root 或有特权、自检失败时停止。请管理员修正 Pod 和存储配置。多个 Running Pod 时设置 `LAB_POD`，多容器时设置 `LAB_CONTAINER`。

用 `lab_exec [pod] -- 'command'` 运行单条 Shell 命令。用 `lab_exec_stdin "$script" "$POD"` 发送已审阅的脚本。两种方式都经过同一身份校验。用 pipeline 对应的 `run` 入口启动三条组学分析。不要把其 `plan` 打印的本机命令交给远端 Shell。

写入前核对请求授权、所属 namespace 和绝对路径。把脚本、临时文件、日志和产物放在本人项目内。保持共享代码、Conda 环境、参考及原始数据只读。对于已有文件，先获得具体删除、移动、覆盖或权限修改的许可。禁止集群目录递归删除。

用限定路径的 `tail` 或项目状态文件监控任务。停止任务前确认用户已授权、PID 属于本人且与目标任务吻合。避免按关键词批量杀进程。

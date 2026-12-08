# 集群权限和发布验收

## 成员的权限

- 使用本人的 kubeconfig、namespace 和集群账号。各入口用 `kubectl auth whoami` 获取 API server 认证的用户名，核对容器真实 UID/GID 和账号对应的 home。严格模式要求非特权容器。平台已有 Pod 可显式配置 `LAB_SSH_HOST`，用本人非 root SSH 会话操作。
- 共享 pipeline、Conda 环境、参考基因组和公开输入使用只读挂载。结果、工作目录、缓存、日志和临时文件写在本人目录内。批量流程的目标目录必须属于当前项目，并通过链接和所有权检查。原始数据只作为输入。
- 操作 Agent 在启动写入任务前核对请求授权的账号、namespace 与目标路径。删除、移动、覆盖已有用户文件或改变其权限前，先列路径、大小、原因和影响，由用户对具体操作确认。禁止对项目、机构或共享数据递归删除。流程在已授权项目内依其已审阅代码维护自己生成的缓存及派生文件。
- 运行和提交前生成只读计划。用户确认后用相同计划 ID 执行，复核目标、命令和项目状态。已有项目需显式同意复用。计划 ID 绑定执行范围，Agent 仍须等用户确认。停止请求只发给当前 Pod 的本人任务监督进程。
- 管线及自定义项目脚本在启动前验证 Linux 挂载隔离能力。任务以本人 UID/GID 运行，只能写获批目录和任务临时空间。共享资源及其余已有目录在任务进程中只读。自定义脚本须使用用户选定的新目录或空目录。对从 Skill 之外发起的操作，集群的 RBAC、准入与存储权限仍负责执行隔离。

## 管理员配置

1. 将 API server 认证的用户名、Linux UID/GID、个人存储和 `zhaoslab-<账号>` 绑定到同一名成员。普通成员专用 namespace 内只放该成员可使用的资源。启用 `SelfSubjectReview`。如果现有认证返回的是邮箱或其他主体 ID，由管理员定义并验收可信映射后再接入。
2. 在 namespace 内授予最低 RBAC。分析需要列出并读取 Pod、经 `pods/exec` 进入本人的计算容器，以及按需读取 `pods/log`。Job 用户另需创建和读取 Job，以及读取获准的 PVC 元数据。管理员持有 namespace、RoleBinding、准入策略、PV 和存储配置的变更权限。限制 impersonation、Secret 读取和跨 namespace 的 Pod/Job 访问。
3. 对成员 namespace 启用 Pod Security Admission `enforce: restricted`。再用 ValidatingAdmissionPolicy 或等效的准入校验锁定该 namespace 的数值 UID/GID、授权镜像、个人 PVC 及共享 PVC 的固定挂载。每个容器需要 `runAsNonRoot: true`、正数 `runAsUser/runAsGroup`、`privileged: false`、`allowPrivilegeEscalation: false`、`capabilities.drop: [ALL]`、只读根文件系统和 `RuntimeDefault` seccomp。约束附加组、ServiceAccount 和调试容器。集群动态修改或控制器创建的 Pod 也需通过同一策略。
4. 为每个成员挂载自己的可写 home 和私有临时空间。在存储侧拒绝跨账号写入及删除。只读共享使用专门的卷或挂载，检查所有嵌套挂载和别名。其上不承载其他成员的私人目录。共享目录的发布权限仅授予维护者，成员无权替换代码或环境。存在嵌套挂载时，可在支持的 Kubernetes 上启用 `recursiveReadOnly: Enabled`。现有 Pod 需单独核对，准入策略不会重新创建已运行的 Pod。
5. CPU/GPU Job 可用时，由管理员提供绑定的个人 PVC 和同 namespace 内的 Harbor `imagePullSecret`。准入只允许该 Secret 用作镜像拉取。Job 使用 `subPath` 挂载获批的个人项目子目录，使用无自动凭据的 ServiceAccount 配置。验证 GPU 设备插件、镜像、个人存储和资源配额。

[示例 namespace、RBAC 与准入策略](deployment/member-namespace.example.yaml) 使用虚构账号、UID 和镜像。管理员可按实际映射调整示例，在测试 namespace 校验 CEL、存储、设备及现有集群策略后部署。示例限制成员创建 Job 和访问本人 Pod，计算 Pod、PVC 与拉取凭据另行提供。

参考 Kubernetes 的 [RBAC 指南](https://kubernetes.io/docs/concepts/security/rbac-good-practices/)、[Pod Security Standards](https://kubernetes.io/docs/concepts/security/pod-security-standards/)、[Validating Admission Policy](https://kubernetes.io/docs/reference/access-authn-authz/validating-admission-policy/) 和 [卷挂载行为](https://kubernetes.io/docs/concepts/storage/volumes/)。

## 上线前验收

由管理员分配专用测试账号和测试 namespace。使用隔离的测试输入、凭据和目录。

| 验收项 | 应看到的结果 |
|---|---|
| 本人身份、namespace 与计算 Pod | `auth whoami`、Pod UID/GID、容器 UID/GID 和 home 一致。用 `check_remote_env.sh` 检查 |
| RBAC 与准入规则 | 管理员通过访问审查和准入验收确认，角色只覆盖本人资源。root、privileged、其他 UID/GID、额外 ServiceAccount 及非授权卷均被拒绝 |
| 共享存储 | 使用实际计算 Pod 核对所有共享路径、卷及嵌套挂载。验证测试共享树对成员只读，个人目录只能由本人写入 |
| 项目写入隔离 | 同一账号创建两个独立的测试目录，确认获批目录可写，相邻目录的创建、覆盖、移动、删除和权限变更均被拒绝 |
| 三条分析 pipeline | 先核对版本和参数，再在小型测试输入跑启动及下游。审阅上游 wrapper 及所调用脚本的内部写入、缓存和清理路径，检查恢复运行 |
| CPU/GPU Job | 在测试 namespace 先做 `plan`。另以小型 Job 验证实际生成的 Pod、PVC、日志、镜像拉取和 GPU 配额 |

Job 的服务器 dry-run 检查 Job 请求及其返回模板。管理员还需验收控制器最终创建的 Pod 和实际挂载。见 [Pod Security Admission](https://kubernetes.io/docs/concepts/security/pod-security-admission/)。

安全问题请私下联系仓库维护者。不要把令牌、kubeconfig、旧版带密码的 Helm values、个人研究数据或集群 Secret 放进 Git、日志、公开 issue 或聊天。

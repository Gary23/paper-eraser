# Paper Eraser 正式开发 Harness 流程规范（单人 + 多子 Agent 协作版）

本文件规定 `paper-eraser` 主流程跑通后的**正式开发 Harness 流程**。流程面向**单人开发 + 个人自用 + 口语化需求输入 + 多阶段子 Agent 接力执行**，省去多人团队的繁琐仪式，把重心放在**需求文档化、设计步骤化、状态可追溯、子 Agent 模型精准调度、离线门禁自动兜底**。

---

## 一、核心原则

1. **一需求一目录**：每个新功能或非琐碎修复都必须建立独立目录 `docs/features/<NNN-slug>/`（可用 `./scripts/new_feature.sh <NNN-slug>` 一键生成）。
2. **三件套必齐**：每个需求目录固定维护 3 份文档：
   - `requirement.md`：把口语需求结构化为需求范围与验收标准。
   - `design.md`：技术方案、跨端影响面与**编号化实施步骤（`Step 1..N`）**。
   - `harness-state.md`：记录 Harness 每个阶段的**步骤、状态、执行子 Agent/模型、步骤内容与验证结果**，供下一阶段子 Agent 直接读取接力。
3. **按步骤编码**：编码子 Agent 必须严格按 `design.md` 中的 `Step 1..N` 顺序实现，每完成一步就更新 `harness-state.md`。
4. **先门禁后真机**：任何代码修改必须先通过本地离线 Harness 门禁（`./scripts/verify.sh` 及按需 Android/视觉检查），再部署到阿里云或安装到真机。

---

## 二、需求目录结构规范

```text
docs/features/
├── _template/                 # 标准模板（勿直接修改内容作为需求记录）
│   ├── requirement.md
│   ├── design.md
│   └── harness-state.md
└── 001-example-feature/       # 单个需求独立目录（三位序号 + 英文短横线命名）
    ├── requirement.md
    ├── design.md
    └── harness-state.md
```

### 三份文档的职责边界

| 文档 | 核心内容 | 谁写 / 谁读 |
| :--- | :--- | :--- |
| `requirement.md` | 用户口语需求整理、目标、非目标（Out of Scope）、验收标准（含真机现象） | Stage 1 子 Agent 写；Stage 2~6 所有子 Agent 只读 |
| `design.md` | 涉及模块、三端契约变更（Python / TS / Kotlin）、`Step 1..N` 实施步骤、测试计划 | Stage 2 子 Agent 写；Stage 3~5 子 Agent 按步骤执行与核对 |
| `harness-state.md` | **流程状态机**：各 Stage 状态、步骤记录、当前阻塞点、验证命令输出摘要 | 主 Agent 与各阶段子 Agent **每完成一步必须更新** |

---

## 三、Harness 六阶段流水线（子 Agent 接力规范）

每个阶段均由主 Agent 派发子 Agent 执行（简单局部微调除外）。子 Agent 启动时**必须先读取当前需求目录下的 `requirement.md`、`design.md` 和 `harness-state.md`**，完成后回写 `harness-state.md`。

### Stage 1：需求整理（Requirement）
- **输入**：用户的一句话/一段口语需求。
- **动作**：创建 `docs/features/<NNN-slug>/`，结合 `AGENTS.md` 红线（不越界 Phase 2、不直连 TextIn、不硬编码密钥）整理出 `requirement.md`。若有关键歧义，最多向用户提 1~2 个选择题确认。
- **产出**：`requirement.md` + 初始化 `harness-state.md`（Stage 1 标为 `DONE`）。

### Stage 2：技术设计与步骤拆解（Design）
- **输入**：`requirement.md` + 现有代码上下文。
- **动作**：
  - 评估影响范围（Backend / TS Contracts / Android / Deploy）；
  - 若涉及接口或枚举变更，明确 `backend/domain` ↔ `frontend/src/contracts` ↔ `android/core/model` 三端对齐方案；
  - 在 `design.md` 中拆出清晰的 **实施步骤 `Step 1..N`**（每步明确要改的文件、逻辑和配套离线测试）。
- **产出**：`design.md` + 更新 `harness-state.md`（Stage 2 标为 `DONE`）。

### Stage 3：按步骤编码与补测试（Implement）
- **输入**：`requirement.md` + `design.md` + `harness-state.md`。
- **动作**：严格按 `design.md` 的 `Step 1..N` 逐项编码，**禁止跳步或夹带无关重构**；每完成一个 Step 补齐对应离线单元测试（Python `unittest` 或 Android JUnit），并在 `harness-state.md` 记录该 Step 状态与改动文件。
- **产出**：代码改动 + 离线单测 + `harness-state.md`（Stage 3 各 Step 与总状态更新）。

### Stage 4：离线门禁校验（Verify）
- **输入**：Stage 3 完成后的工作区。
- **动作**：按改动范围运行离线门禁（禁止在自动化测试中请求真实付费接口）：
  - 全量后端与跨端契约校验：`./scripts/verify.sh`
  - 涉及 Android 改动：`./scripts/verify.sh --android`（或 `cd android && ./gradlew testDebugUnitTest assembleDebug`）
  - 涉及 OpenCV 预处理改动：`.venv/bin/python scripts/preview_preprocess.py --synthetic` 目检对比图
- **产出**：门禁命令全部通过，将命令与结果摘要写入 `harness-state.md`（Stage 4 标为 `DONE`）。

### Stage 5：独立审查（Review，按需/高风险必做）
- **触发条件**：涉及安全/认证/密钥、跨端协议变更、OpenCV 复杂算法、并发/存储逻辑，或单次改动跨多模块时必做；极小 UI 文案/样式微调可标记 `SKIPPED` 并注明原因。
- **动作**：派发**独立 Review 子 Agent**（不与 Stage 3 同一对话上下文），对照 `requirement.md`、`design.md` 和 `git diff` 审查正确性、边界与 `AGENTS.md` 红线。若有问题，修复后重跑 Stage 4。
- **产出**：审查结论写入 `harness-state.md`（Stage 5 标为 `DONE` 或 `SKIPPED`）。

### Stage 6：部署与真机安装验收（Deploy & Smoke）
- **输入**：门禁通过的工作区。
- **动作**：
  - 若改动了后端：`./scripts/deploy_aliyun.sh` 更新服务端，确认 `/api/v1/health` 正常。
  - 若改动了 Android：手机连接电脑执行 `cd android && ./gradlew installDebug`（或用 `assembleDebug` 生成 APK 安装）。
  - 用户真机 1 分钟冒烟（走通新功能 + 主链路）确认可用后，提交 `git commit`，并将 `harness-state.md` 的 Stage 6 标为 `DONE`。

---

## 四、任务、子 Agent 与模型调度映射表

以下映射基于 T3 Code `orchestrator_capabilities` 实测可用列表与项目白名单制定。**严禁调用未列入白名单的 Provider 或模型**。

### 1. 可用模型与思考等级白名单（已通过 `orchestrator_capabilities` 验证）

派发子 Agent（`delegate_task`）时，需将思考等级写入 `target.options`；注意**三家 Provider 的参数键名与可选值各不相同**（尤其 `codex` 默认为 `low`，核心开发/审查必须显式拉高）：

| Provider (`providerInstanceId`) | 短名 | 实际调用 `model` ID | 思考等级参数键 (`target.options`) | 可选值与默认值 | 定位与特点 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `antigravity` | `neon` | `gemini-4-neon` | `thought_level` | `low / medium / high / xhigh`（默认 `high`） | 复杂架构决策、多模块统筹、疑难根因定位 |
| `antigravity` | `hydrogen` | `gemini-4-hydrogen` | `thought_level` | `low / medium / high / xhigh`（默认 `medium`） | 主力编排、需求/设计文档生成、跨端契约收敛 |
| `antigravity` | `helium` | `gemini-helium` | `thought_level` | `low / medium / high / xhigh`（默认 `high`） | 轻量信息检索、文档整理、简单文本修改 |
| `codex` | `6.3-astra` | `gpt-6.3-astra` | `reasoningEffort` | `low / medium / high / xhigh / max / ultra`（默认 `low`） | 高难度核心编码（CV/画笔引擎/并发存储）、深度安全与代码审查 |
| `codex` | `6.2-sol` | `gpt-6.2-sol` | `reasoningEffort` | `low / medium / high / xhigh / max / ultra`（默认 `low`） | 常规前后端/Android 功能实现、单测与脚本开发 |
| `codex` | `6.1-terra` | `gpt-6.1-terra` | `reasoningEffort` | `low / medium / high / xhigh / max / ultra`（默认 `low`） | 标准模块迭代、常规 Bug 修复、中等重构 |
| `codex` | `6-luna` | `gpt-6-luna` | `reasoningEffort` | `low / medium / high / xhigh / max`（默认 `medium`） | 轻量代码补丁、样板代码、简单 UI 调整 |
| `deepseek` | `deepseek-flash` | `["deepseek-official","deepseek-flash"]` | `reasoning_effort` | `off / low / high / max`（默认 `high`） | 快速契约/文档核查、轻量脚本与低成本辅助检查 |

### 2. Harness 阶段与固定模型映射表（按职责固定分配，不在运行时临时切换）

| Harness 阶段 / 任务类型 | 子 Agent 角色（Role） | 固定 Provider / 模型 | 固定思考等级 (`target.options`) | 职责边界 |
| :--- | :--- | :--- | :--- | :--- |
| **Stage 1：需求整理** | `Requirement Analyst` | `antigravity` / `gemini-4-hydrogen` | `thought_level: "medium"` | 口语需求结构化，生成 `requirement.md` 与初始化 `harness-state.md` |
| **Stage 2：技术设计与步骤拆解** | `Solution Architect` | `antigravity` / `gemini-4-neon` | `thought_level: "high"` | 统筹 Backend / TS / Android 架构设计，拆解 `Step 1..N` |
| **Stage 3：核心算法/引擎/并发存储** | `Core Engineer` | `codex` / `gpt-6.3-astra` | `reasoningEffort: "high"` | 仅负责 OpenCV 预处理、Canvas/PDF 引擎、并发存储底座等高难度核心模块 |
| **Stage 3：后端常规 API 与单测** | `Backend Feature Engineer` | `codex` / `gpt-6.2-sol` | `reasoningEffort: "medium"` | 负责后端常规 REST 路由、配置、集成测试与常规 Bug 修复 |
| **Stage 3：三端契约、文档与 Android UI** | `Client & Contract Engineer` | `antigravity` / `gemini-4-hydrogen` | `thought_level: "medium"` | 负责 Python/TS/Kotlin 契约同步、ADR 文档与 Android ViewModel / Compose UI |
| **Stage 3：轻量补丁/文案样式** | `Patch Engineer` | `codex` / `gpt-6-luna` | `reasoningEffort: "low"` | 负责小范围文案、参数微调、简单样式修改 |
| **Stage 4：离线门禁与日志汇总** | `Verification Runner` | 主 Agent 本地执行 或 `deepseek` / `["deepseek-official","deepseek-flash"]` | `reasoning_effort: "low"` | 执行 `./scripts/verify.sh`、`assembleDebug` 与门禁结果核查 |
| **Stage 5：独立代码与安全审查** | `Independent Reviewer` | `codex` / `gpt-6.3-astra` | `reasoningEffort: "high"` | 统一负责全量 `git diff` 的安全性、并发、边界与契约独立审查 |
| **Stage 6：部署与状态归档** | `Release Operator` | 主 Agent 执行 或 `antigravity` / `gemini-helium` | `thought_level: "low"` | 执行阿里云部署、真机安装与 `harness-state.md` 归档 |

---

## 五、常用命令速查

```bash
# 1. 初始化新需求目录（自动复制 _template）
./scripts/new_feature.sh 001-my-feature

# 2. 日常快速离线检查（Git 追踪/语法/护卫/ruff/mypy/tsc）
./scripts/verify.sh --fast

# 3. 全量离线门禁（含 138+ 后端单测）
./scripts/verify.sh

# 4. 全量离线门禁 + Android JVM 单测
./scripts/verify.sh --android

# 5. 仅构建并安装 Android Debug 包到真机
cd android && ./gradlew testDebugUnitTest installDebug

# 6. 部署更新阿里云后端
./scripts/deploy_aliyun.sh
```

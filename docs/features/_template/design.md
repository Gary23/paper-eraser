# 技术设计文档：<NNN-feature-slug>

- **需求文档**：[requirement.md](./requirement.md)
- **流程状态**：[harness-state.md](./harness-state.md)

## 1. 影响面分析

- **Backend (`backend/`)**：无 / 涉及模块说明
- **Contracts (`frontend/src/contracts/`)**：无 / 涉及 DTO 或枚举同步
- **Android (`android/`)**：无 / 涉及页面、ViewModel、网络或引擎
- **Deploy (`deploy/` / `scripts/`)**：无 / 涉及配置或环境变量

## 2. 关键技术方案与边界约束

- 核心数据流 / 状态流说明：
- 跨端契约对齐说明（若无跨端变更写“无”）：
- 安全、性能与异常兜底（如大体积、离线 Mock、Token 脱敏等）：

## 3. 实施步骤（编码阶段严格按此顺序执行）

- [ ] **Step 1：<步骤标题>**
  - 目标：
  - 涉及文件：
  - 验证方式：
- [ ] **Step 2：<步骤标题>**
  - 目标：
  - 涉及文件：
  - 验证方式：
- [ ] **Step 3：补充离线单元测试**
  - 目标：覆盖正向路径与关键异常边界（必须离线 Mock）
  - 涉及文件：
  - 验证方式：

## 4. 门禁与真机验证计划

- **离线门禁**：`./scripts/verify.sh`（如改 Android 加 `--android`；如改 CV 跑 `scripts/preview_preprocess.py --synthetic`）
- **真机安装与冒烟**：`cd android && ./gradlew installDebug` / `./scripts/deploy_aliyun.sh`

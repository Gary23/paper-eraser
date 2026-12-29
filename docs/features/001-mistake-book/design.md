# 技术设计文档：001-mistake-book（小学生错题本与 A4 画布 PDF 导出）

- **需求文档**：[requirement.md](./requirement.md)
- **流程状态**：[harness-state.md](./harness-state.md)
- **架构原则**：严格遵守 [AGENTS.md](../../../AGENTS.md) 与 [ADR-001](../../adr/001-phase1-erase-architecture.md) ~ [ADR-006](../../adr/006-invite-admin-auth-architecture.md)（禁止 Phase 2 双模式重构、禁止开放自助注册、禁止耦合宿主机 `/opt/app` 的 `app-postgres-1`、严禁 Android 客户端直连 TextIn 或内嵌密钥）。

---

## 1. 影响面分析

- **Backend (`backend/`)**：
  - **Domain (`domain/`)**：新增 `PdfLayoutMode` 枚举与错题本相关 `ErrorCode`；新增纯标准库错题领域模型 `domain/mistakes.py`（含小学生预置学科分类、预置标签、`MistakeRecord`、`MistakeQuery`、`MistakeMeta`、`PdfPagePlan` 等，零第三方依赖）。
  - **Ports (`ports/`)**：新增 `ports/mistake_store.py` 定义 `MistakeStore` 协议。
  - **Adapters (`adapters/mistakes/`)**：
    - `sqlite_store.py`：基于 Python 标准库 `sqlite3` + 本地磁盘目录的 `SqliteMistakeStore` 适配器，管理元数据、标签关系、用户自定义分类/标签、回收站软删除隔离与彻底删除物理文件清理。
    - `pdf_renderer.py`：基于现有 `Pillow` 的 A4 画布一栏/两栏多页流式 PDF 生成引擎（两阶段布局+逐页流式渲染，严格控制在容器 `768m` 内存限制内，含中文字体自动发现与无 CJK 字体时的 ASCII 优雅降级）。
  - **Config (`config/settings.py`)**：新增错题本存储路径与配额环境变量（均提供本地安全默认值，无密钥）。
  - **API (`api/`)**：新增 `api/mistakes.py`（错题本路由与控制器），扩展 `api/schemas.py`、`api/routes.py`、`api/app.py`（接入 `_GatewayGuardMiddleware` 鉴权、分类型请求体大小限制、PDF 导出并发限制、错误码映射与 lifespan 关闭钩子）。
  - **Tests (`backend/tests/`)**：新增 `test_mistake_store.py`、`test_mistake_pdf.py`、`test_mistake_api.py`，并扩展 `test_harness_guardrails.py` 覆盖错题本三端契约。
- **Contracts (`frontend/src/contracts/`)**：
  - 新增 `frontend/src/contracts/mistake-api.ts`（纯 ES2022，零 DOM 依赖），定义 `PdfLayoutMode` 与 6 个错题本 API DTO，并在 `frontend/src/contracts/erase-api.ts` 保持既有擦除契约零破坏。
- **Android (`android/`)**：
  - **Model (`core/model/`)**：新增 `MistakeModels.kt`，与 Python/TS 1:1 对齐。
  - **Network (`core/network/`)**：新增 `MistakeJsonCodec.kt`；扩展 `EraseGatewayApi` 与 `OkHttpEraseGatewayApi`（含 `PROTECTED_ROUTE` 正则放行 `/api/v1/mistakes*` 与 `MAX_PDF_BYTES` 限制）。
  - **Imaging/Export (`core/imaging/`)**：新增 `PdfExportPort.kt`，由 `AndroidPaperExportPort` 实现 `MediaStore.Downloads` 写入 `.pdf` 及 `FileProvider` 系统分享/打开；单图保存继续复用既有 `PaperExportPort`（`MEDIA_STORE_GALLERY`）。
  - **Workspace & Entry Integration (`MainActivity.kt`, `feature/workspace/`, `feature/crop/`, `feature/editor/`)**：顶层固定竖屏底部 Tab 切换（「试卷擦除」/「错题本」）；`CropScreen` 新增「直接存错题」次操作；`EditorScreen` 顶栏与导出面板新增「存入错题本」操作；`PortraitWorkspaceViewModel` 同步最新已鉴权 `EraseGatewayApi` 并承接未授权回调。
  - **Mistake Book Feature (`feature/mistakes/`)**：新增 `MistakeBookContract.kt`、`MistakeBookViewModel.kt` 及 6 个固定竖屏 Compose 页面/弹层（`SaveMistakeSheet`、`MistakeFilterSheet`、`MistakeListScreen`、`MistakeDetailScreen`、`MistakePdfExportSheet`、`MistakeTrashScreen`）。
  - **Tests (`android/app/src/test/`)**：新增 `MistakeGatewayApiTest.kt`、`MistakeBookViewModelTest.kt` 等 JVM 离线单测（零新增 Gradle 外部依赖）。
- **Deploy & Docs (`Dockerfile`, `.env.example`, `deploy/`, `docs/`, `AGENTS.md`)**：
  - `Dockerfile`：新增 `MISTAKE_DB_PATH` / `MISTAKE_MEDIA_DIR` 默认环境变量、预创建并授权 `/app/data/mistakes_media` 给 `appuser`、按精简方式安装 `fonts-wqy-microhei`（~5 MB）以支持生产容器中文 PDF 渲染。
  - `.env.example`、`deploy/.env.production.example`、`deploy/DEPLOY.md`：补齐错题本配置项与运维说明。
  - 新增 `docs/adr/007-mistake-book-and-a4-pdf-architecture.md` 并同步更新 `AGENTS.md` 批次范围说明。

---

## 2. 后端存储与数据模型设计

### 2.1 隔离存储与配置项

严格遵循 [ADR-006](../../adr/006-invite-admin-auth-architecture.md) 的零宿主机数据库耦合原则，复用容器独立命名卷 `paper_eraser_data:/app/data`，与认证库 `paper_eraser_auth.db` 独立分库：

| 环境变量 | 本地默认值 | 生产 / Docker 默认值 | 校验规则与用途 |
| :--- | :--- | :--- | :--- |
| `MISTAKE_DB_PATH` | `tmp/paper_eraser_mistakes.db` | `/app/data/paper_eraser_mistakes.db` | 非空；独立错题 SQLite 数据库文件路径 |
| `MISTAKE_MEDIA_DIR` | `tmp/mistakes_media` | `/app/data/mistakes_media` | 非空；错题原图/擦除图持久化存储根目录 |
| `MISTAKE_MAX_ITEMS_PER_USER` | `500` | `500` | 整数 `>= 10`；单账号错题总数上限（含回收站），防止个人服务器磁盘被刷爆 |
| `MISTAKE_MAX_MEDIA_TOTAL_MB` | `1024` | `1024` | 整数 `>= 32`；全库错题图片总大小软配额（MiB），基于 SQLite `SUM(file_size_bytes)` 校验 |
| `MISTAKE_PDF_MAX_ITEMS` | `50` | `50` | 整数 `1..100`；单次 A4 PDF 导出允许勾选的最大错题数 |
| `MISTAKE_PDF_FONT_PATH` | `""`（自动探测） | `""`（自动探测） | 可选；显式指定 TrueType/TTC 字体绝对路径，留空时按系统字体链自动探测 |

### 2.2 SQLite 表结构、约束与索引

连接参数与 `SqliteAuthStore` 保持一致（`isolation_level=None`、`check_same_thread=False`、`threading.RLock` + `BEGIN IMMEDIATE` 写事务、`PRAGMA busy_timeout = 5000`、`PRAGMA journal_mode = WAL`、`PRAGMA synchronous = NORMAL`、`PRAGMA foreign_keys = ON`）：

```sql
CREATE TABLE IF NOT EXISTS mistakes (
    id               TEXT PRIMARY KEY,          -- UUIDv4 hex (32位小写十六进制，严格匹配 ^[a-zA-Z0-9_-]{1,64}$)
    owner_user_id    TEXT NOT NULL,             -- 所属账号 ID（严禁跨账号读取/修改/删除）
    title            TEXT NOT NULL DEFAULT '',  -- 可选标题/备注，trim 后 <= 120 字符
    category         TEXT NOT NULL,             -- 必填学科分类，trim 后 1..32 字符
    practice_count   INTEGER NOT NULL DEFAULT 0,
    correct_count    INTEGER NOT NULL DEFAULT 0,
    image_rel_path   TEXT NOT NULL,             -- 相对 MISTAKE_MEDIA_DIR 的安全路径：<owner_hash24>/<id>.<jpg|png>
    image_format     TEXT NOT NULL CHECK (image_format IN ('jpeg', 'png')),
    width            INTEGER NOT NULL CHECK (width > 0),
    height           INTEGER NOT NULL CHECK (height > 0),
    file_size_bytes  INTEGER NOT NULL CHECK (file_size_bytes > 0),
    created_at       INTEGER NOT NULL,          -- Unix Epoch 秒
    updated_at       INTEGER NOT NULL,          -- Unix Epoch 秒
    deleted_at       INTEGER,                   -- NULL=正常错题；非 NULL=移入回收站的 Unix Epoch 秒
    CHECK (correct_count >= 0 AND practice_count >= correct_count)
);

CREATE TABLE IF NOT EXISTS mistake_tags (
    mistake_id TEXT NOT NULL REFERENCES mistakes(id) ON DELETE CASCADE,
    tag        TEXT NOT NULL,                   -- trim 后 1..24 字符
    PRIMARY KEY (mistake_id, tag)
);

CREATE TABLE IF NOT EXISTS user_categories (
    owner_user_id TEXT NOT NULL,
    name          TEXT NOT NULL,
    created_at    INTEGER NOT NULL,
    PRIMARY KEY (owner_user_id, name)
);

CREATE TABLE IF NOT EXISTS user_tags (
    owner_user_id TEXT NOT NULL,
    name          TEXT NOT NULL,
    created_at    INTEGER NOT NULL,
    PRIMARY KEY (owner_user_id, name)
);

CREATE INDEX IF NOT EXISTS idx_mistakes_owner_active
    ON mistakes(owner_user_id, deleted_at, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_mistakes_owner_category
    ON mistakes(owner_user_id, deleted_at, category);
CREATE INDEX IF NOT EXISTS idx_mistake_tags_tag
    ON mistake_tags(tag, mistake_id);
```

### 2.3 预置小学生学科分类、预置标签与自定义扩展

- **预置学科分类（`PRESET_MISTAKE_CATEGORIES`）**：
  `("数学", "语文", "英语", "科学", "道法", "其他")`
- **预置常用标签（`PRESET_MISTAKE_TAGS`）**：
  `("计算粗心", "审题不清", "概念模糊", "应用题", "几何图形", "易错题", "难题", "期中期末")`
- **按用户自定义扩展机制**：
  - 用户创建或编辑错题时，如果填写了不在预置列表中的新分类或新标签，服务端在同一 SQLite 写事务中执行 `INSERT OR IGNORE INTO user_categories` / `INSERT OR IGNORE INTO user_tags`。
  - `GET /api/v1/mistakes/meta` 返回合并去重后的有序列表：**预置项固定排在前面，随后追加当前用户的自定义项（按创建时间正序）**，做到零额外管理成本且按账号隔离。
  - 文本规整规则：分类/标签/标题均执行 `strip()` 并折叠首尾空白；单题最多允许 `10` 个标签（自动去重保序），单标签长度 `1..24`，分类长度 `1..32`，标题长度 `0..120`。

### 2.4 图片归一化落盘与防路径穿越安全

1. **上传图片归一化**：
   - `POST /api/v1/mistakes` 接受 `JPEG / PNG / WEBP / BMP / HEIC`（与 `ClientUploadConstraints` 对齐），复用魔数签名校验、像素上限校验（`<= 40,000,000 px`）与体积上限校验（`<= constraints.max_upload_bytes`）。
   - 使用 Pillow 解码并执行 `ImageOps.exif_transpose` 转正；若长边超过 `settings.preprocess.max_long_edge_px`（默认 `2400` px），等比缩放至长边 `2400` px；若格式为 `PNG` 且体积在限制内可保留 `PNG`（RGB 扁平化白底去除 alpha 通道异常），其余格式（含 `HEIC / WEBP / BMP`）统一转码为 `JPEG`（quality `90`）。
   - 落盘后的真实 `image_format` 必为 `jpeg` 或 `png`，`width / height / file_size_bytes` 以最终落盘字节为准写入 SQLite。
2. **目录结构与防路径穿越**：
   - 所属目录名不直接拼接裸 `owner_user_id`，而使用 `owner_dir = hashlib.sha256(owner_user_id.encode("utf-8")).hexdigest()[:24]`（纯 24 位小写十六进制），文件名固定为 `<uuid4_hex>.jpg` 或 `<uuid4_hex>.png`。
   - 任意磁盘读/写/删除前均调用统一辅助函数 `_resolve_safe_media_path(media_root, image_rel_path)`：解析绝对路径后强制断言 `resolved.is_relative_to(media_root.resolve())`，越界立即抛出 `ConfigurationError` / `InvalidMistakeRequestError` 并拒绝访问。
3. **写删一致性**：
   - **创建**：先写入同目录临时文件 `<id>.tmp` 并原子 `os.replace` 为目标文件名，再提交 SQLite 事务；若事务失败（含配额超限或约束失败），在 `except` 块内立即 `unlink(missing_ok=True)` 防止孤儿文件。
   - **彻底删除**：在 `BEGIN IMMEDIATE` 事务内查询确认记录归属 `owner_user_id` 且 `deleted_at IS NOT NULL`，取出 `image_rel_path` 后执行 `DELETE FROM mistakes`（级联删除 `mistake_tags`）并提交事务，随后再通过安全路径校验物理删除磁盘文件（`unlink(missing_ok=True)`），避免 DB 回滚导致活着的数据指向已删文件。

### 2.5 回收站严格隔离规则

| 操作 / 场景 | 隔离约束（强制执行） |
| :--- | :--- |
| 默认错题列表 `GET /api/v1/mistakes`（`trashed=false`） | SQL 强制附加 `m.owner_user_id = ? AND m.deleted_at IS NULL`，按 `created_at DESC, id DESC` 排序。**任何筛选组合绝不泄露回收站错题**。 |
| 回收站列表 `GET /api/v1/mistakes?trashed=true` | SQL 强制附加 `m.owner_user_id = ? AND m.deleted_at IS NOT NULL`，按 `deleted_at DESC, id DESC` 排序。支持与主列表完全一致的 **4 维度筛选**（分类、标签、做题次数 `min/max`、做对次数 `min/max`），且每条记录返回非空 `deleted_at_epoch_s`。 |
| 多标签筛选语义 | 查询参数支持重复传参 `?tag=计算粗心&tag=应用题`；采用 **AND 交集语义**（所选标签必须全部命中，通过 `EXISTS` 或 `mistake_tags` 分组计数匹配），单标签时自然退化为精确包含匹配。 |
| 移入回收站 `POST /api/v1/mistakes/{id}/trash` | 校验归属后置 `deleted_at = now, updated_at = now`（若已在回收站则幂等返回当前记录，保留原 `deleted_at`）。 |
| 从回收站恢复 `POST /api/v1/mistakes/{id}/restore` | 校验归属后置 `deleted_at = NULL, updated_at = now`（若已激活则幂等返回当前记录）。 |
| 更新错题 `PATCH /api/v1/mistakes/{id}` | 若目标处于回收站（`deleted_at IS NOT NULL`），拒绝修改并返回 `409 MISTAKE_CONFLICT`（需先恢复）。 |
| A4 PDF 导出 `POST /api/v1/mistakes/export-pdf` | 校验全部 `mistake_ids` 均属于当前用户且 `deleted_at IS NULL`；只要包含任一他人错题、不存在错题或回收站错题，整批拒绝（`404 MISTAKE_NOT_FOUND` 或 `409 MISTAKE_CONFLICT`）。 |
| 彻底删除 `DELETE /api/v1/mistakes/{id}` | **仅允许在回收站内彻底删除**：目标必须属于当前用户且 `deleted_at IS NOT NULL`；若尝试直接物理删除正常错题，返回 `409 MISTAKE_CONFLICT`，强制遵守「先移入回收站 → 回收站内二次确认彻底删除」安全流。 |
| 单图访问 `GET /api/v1/mistakes/{id}/image` | 校验归属后允许读取正常错题与回收站错题的图片（回收站列表需渲染缩略图），他人访问一律返回 `404 MISTAKE_NOT_FOUND`。 |

---

## 3. 后端 REST API 契约、鉴权与中间件集成

### 3.1 账号归属（`owner_user_id`）解析策略

统一由 `_resolve_mistake_owner(principal: AuthPrincipal | None) -> str` 决策：
1. **正常会话令牌（`Authorization: Bearer <HS256-JWT>`）**：使用 `principal.user.id`（UUIDv4）。
2. **运维令牌（`X-Paper-Eraser-Token` 或 Bearer 匹配 `GATEWAY_ACCESS_TOKEN`）**：`principal` 为 `_OPERATOR`，使用其专属 `owner_user_id = "operator"`。**注意**：与临时任务调试接口不同，错题本**严禁**赋予 operator 跨账号读写权限，保证不同账号错题彻底隔离。
3. **本地非生产 Mock 无认证模式**（`protect_business_routes == False`，即 `APP_ENV != "production"`、`ERASER_PROVIDER == "mock"` 且未配置 `GATEWAY_ACCESS_TOKEN` 与 `AUTH_JWT_SECRET`）：`principal` 为 `None`，使用确定性默认属主 `"local-dev"`。

### 3.2 完整 REST 端点清单（`ROUTE_MISTAKES = "/api/v1/mistakes"`）

> 路由注册顺序要求：`/api/v1/mistakes/meta` 与 `/api/v1/mistakes/export-pdf` 必须注册在 `/api/v1/mistakes/{mistake_id}` 之前，防止路径参数捕获固定子路径。

| 方法与路径 | 请求格式 | 成功响应 | 说明与关键校验 |
| :--- | :--- | :--- | :--- |
| `GET /api/v1/mistakes/meta` | Query 无 | `200 MistakeMetaDTO` | 返回当前用户的合并分类、标签、预置分类、预置标签与 `max_pdf_items` |
| `POST /api/v1/mistakes` | `multipart/form-data`：`file`（必填）, `category`（必填）, `tags`（可选 JSON 数组字符串，默认 `[]`）, `title`（可选）, `practice_count`（可选默认 `0`）, `correct_count`（可选默认 `0`） | `201 MistakeItemDTO` | 校验图片魔数/尺寸/体积、分类非空、标签数量/长度、`0 <= correct_count <= practice_count`、用户数与总空间配额 |
| `GET /api/v1/mistakes` | Query：`trashed`（bool 默认 `false`）, `category`, `tag`（可重复）, `min_practice_count`, `max_practice_count`, `min_correct_count`, `max_correct_count`, `limit`（1..200 默认 100）, `offset`（>=0 默认 0） | `200 MistakeListResponseDTO` | 严格隔离正常列表与回收站；校验 `min >= 0`、`min <= max`，非法参数返回 `400 INVALID_MISTAKE_REQUEST` |
| `GET /api/v1/mistakes/{mistake_id}` | Path：`mistake_id`（`^[A-Za-z0-9_-]{1,64}$`） | `200 MistakeItemDTO` | 仅返回当前用户的错题；不存在或属他人返回 `404 MISTAKE_NOT_FOUND` |
| `GET /api/v1/mistakes/{mistake_id}/image` | Path：`mistake_id` | `200 image/jpeg` 或 `image/png` | 携带 `X-Content-Type-Options: nosniff`、`Cache-Control: private, max-age=3600` |
| `PATCH /api/v1/mistakes/{mistake_id}` | JSON：`UpdateMistakeRequestDTO`（全字段可为 `null`/省略，表示不修改） | `200 MistakeItemDTO` | 合并现有值后校验 `0 <= correct_count <= practice_count`；回收站错题返回 `409 MISTAKE_CONFLICT` |
| `POST /api/v1/mistakes/{mistake_id}/trash` | 无请求体 | `200 MistakeItemDTO` | 软删除，写入 `deleted_at_epoch_s` |
| `POST /api/v1/mistakes/{mistake_id}/restore` | 无请求体 | `200 MistakeItemDTO` | 恢复正常列表，`deleted_at_epoch_s` 置 `null` |
| `DELETE /api/v1/mistakes/{mistake_id}` | 无请求体 | `200 MistakeDeleteResponseDTO` | 仅允许删除回收站内错题，事务删库 + 安全物理删图 |
| `POST /api/v1/mistakes/export-pdf` | JSON：`ExportMistakePdfRequestDTO` | `200 application/pdf` | 响应头含 `Content-Disposition: attachment; filename="mistakes-<layout>-<YYYYMMDD>.pdf"`、`X-Content-Type-Options: nosniff`、`X-Paper-Eraser-Page-Count`、`X-Paper-Eraser-Item-Count` |

### 3.3 `_GatewayGuardMiddleware` 与错误码集成

1. **鉴权覆盖**：在 `_GatewayGuardMiddleware._check_auth` 中将 `mistake_route = (path == ROUTE_MISTAKES or path.startswith(f"{ROUTE_MISTAKES}/"))` 纳入 `business_route`。未认证或凭证失效访问任何 `/api/v1/mistakes*` 路由时，在请求体解析前直接返回 `401 UNAUTHORIZED`（`WWW-Authenticate: Bearer`）。
2. **分层请求体大小限制**：
   - **大图上传类**：`POST /api/v1/erase` 与 `POST /api/v1/mistakes` → 上限 `constraints.max_upload_bytes + _MULTIPART_OVERHEAD_BYTES`（默认 `8 MiB + 256 KiB`），超限返回 `413 IMAGE_TOO_LARGE`。
   - **认证类**：`/api/v1/auth/*` → 保持 `_AUTH_MAX_BODY_BYTES = 16 KiB`，超限返回 `413 REQUEST_TOO_LARGE`。
   - **错题 JSON / 动作类**：其余 `POST / PATCH / DELETE /api/v1/mistakes/*` → 限制 `_MISTAKE_JSON_MAX_BODY_BYTES = 64 KiB`，超限返回 `413 REQUEST_TOO_LARGE`。
3. **PDF 导出并发保护**：
   - 为 `POST /api/v1/mistakes/export-pdf` 配置独立 `pdf_export_limiter = anyio.CapacityLimiter(1)`，通过 `anyio.to_thread.run_sync(..., limiter=pdf_export_limiter)` 串行化 PDF 渲染，防止并发导出叠加内存触发容器 OOM（`768m`），且不阻塞异步事件循环与健康检查。
4. **新增错误码与 HTTP 状态映射（`domain/enums.py` & `domain/errors.py` & `api/app.py`）**：
   - `MISTAKE_NOT_FOUND` → `404`（`MistakeNotFoundError`）
   - `INVALID_MISTAKE_REQUEST` → `400`（`InvalidMistakeRequestError`）
   - `MISTAKE_CONFLICT` → `409`（`MistakeConflictError`）
   - `MISTAKE_QUOTA_EXCEEDED` → `413`（`MistakeQuotaExceededError`）
   - 同时扩展 `RequestValidationError` 异常处理：当命中 `/api/v1/mistakes*` 路由且 FastAPI Pydantic/JSON 校验失败时，返回 `400 INVALID_MISTAKE_REQUEST` 而非 `INVALID_IMAGE`。
5. **URL 前缀构建**：
   - `MistakeItemDTO.image_url` 使用 `settings.build_artifact_url_prefix(route_prefix="/api/v1/mistakes")` 拼接 `f"{prefix}/{record.id}/image"`，确保在阿里云 `/paper-eraser` 反向代理子路径（`PUBLIC_BASE_URL=https://falimora.cn/paper-eraser`）及本地相对路径下均能被 Android `GatewayEndpointConfig.resolveArtifactUrl()` 正确解析。

---

## 4. A4 画布 PDF 导出引擎设计（零重型外部依赖 + 低内存流式）

### 4.1 方案选型：零重型依赖 + Pillow 两阶段流式 PDF

- **拒绝重型依赖**：不引入 `reportlab`、`weasyprint`、`cairo` 或 `pypdf`；完全复用仓库已有依赖 `Pillow>=10.4.0`（项目实测 `Pillow 13.0.0`）。
- **已验证能力**：Pillow 原生 `first_page.save(buf, format="PDF", resolution=150.0, save_all=True, append_images=rest_pages_generator)` 支持**懒加载生成器**输入，输出标准单 xref 表、单 `%%EOF` 的 `%PDF-1.4` 文件，且自动按 `150 DPI` 写入标准 ISO A4 `/MediaBox [ 0 0 595.2 841.92 ]`（对应 `210.0 mm × 297.0 mm`，误差 `< 0.03 mm`）。
- **内存安全设计（严格适配容器 `mem_limit: 768m`）**：
  - **Pass 1（纯几何排版）**：仅读取 SQLite 中已缓存的 `(width, height)` 与文本元信息，**零图片像素解码**，一次性计算出全部 `list[PdfPagePlan]` 与总页数 `total_pages`（从而在第 1 页就能准确绘制「第 1 页 / 共 N 页」）。
  - **Pass 2（逐页流式渲染）**：每次仅在内存中持有 **1 张 A4 RGB 画布**（`1240 × 1754 × 3 ≈ 6.52 MiB`）+ 当前粘贴的 **1 张源错题图**（`with Image.open(...)` 用完即关）。生成器每 yield 一页并由 Pillow 压缩写入 PDF 流后，该页位图立即释放。即便一次导出上限 `50` 题（约 15~25 页），峰值内存增量也稳定控制在 **15~25 MiB** 以内，绝不会击穿 `768m` 限额。

### 4.2 A4 150 DPI 画布尺寸与一栏/两栏排版算法

| 参数 | 像素值（150 DPI） | 物理/视觉说明 |
| :--- | :--- | :--- |
| `PAGE_WIDTH_PX × PAGE_HEIGHT_PX` | `1240 × 1754` | ISO A4 纵向（`595.2 × 841.92 pt`） |
| 左右边距 `MARGIN_X_PX` | `64`（约 `10.8 mm`） | 可排区域总宽 `1112 px` |
| 上下边距 `MARGIN_TOP_PX / MARGIN_BOTTOM_PX` | `60 / 56` | 打印安全出血区 |
| 首页标题区 `PAGE_HEADER_HEIGHT_PX` | `54` | 仅第 1 页绘制文档标题、题数与日期 |
| 页脚高度 `PAGE_FOOTER_HEIGHT_PX` | `36` | 每页底部居中绘制页码 |
| 可用内容高度 | 第 1 页 `1548 px`；后续页 `1602 px` | `CONTENT_BOTTOM = 1662 px` |
| 卡片内边距 `CARD_PADDING_PX` | `12` | 淡灰边框 `#CBD5E1` 内留白 |
| 题头栏高度 `CARD_HEADER_HEIGHT_PX` | `34` | 显示题号 `#1`、分类、标题摘要与 `做X/对Y` |
| 卡片垂直间距 `ITEM_GAP_Y_PX` | `20` | 题与题之间的空白分隔（方便剪裁或作答留白） |
| 两栏列间距 `COLUMN_GAP_PX` | `24` | 中间绘制 `1 px` 淡灰竖线 `#E2E8F0` |

**等比缩放规则（不裁剪、不拉伸变形）**：
- 单栏列宽：`col_w = 1112 px`（图最大宽 `1088 px`）。
- 两栏列宽：`col_w = (1112 - 24) // 2 = 544 px`（图最大宽 `520 px`）。
- 对于给定可用最大卡片高度 `max_card_h`（新页可用高），图最大高 `max_img_h = max_card_h - CARD_HEADER_HEIGHT_PX - 2 * CARD_PADDING_PX`。
- 等比缩放因子：`scale = min(inner_img_max_w / src_w, max_img_h / src_h, 2.0)`（上限 `2.0` 防止极小裁图过度放大发虚；对于超高细长图自动受 `max_img_h` 约束完整装入单页，永不截断）。
- `draw_w = max(1, round(src_w * scale))`，`draw_h = max(1, round(src_h * scale))`，`card_h = CARD_HEADER_HEIGHT_PX + 2 * CARD_PADDING_PX + draw_h`。图片在卡片内水平居中，使用 `Image.Resampling.LANCZOS` 高质量重采样。

**分栏与跨页分页算法**：
- **`single_column`（一栏）**：
  - 维护当前页垂直游标 `y`。若当前页已有题目且 `y + card_h > CONTENT_BOTTOM`，开启新页（`y = CONTENT_TOP_NEXT`）；若作为新页首题（尤其在第 1 页因标题区略矮）仍略超 `CONTENT_BOTTOM - y`，则按当前剩余可用高度重算一次 `scale`，保证永不越界。
- **`two_column`（两栏，试卷左栏优先流式排版）**：
  - 维护当前页列索引 `col in {0, 1}`（左列 `x = 64`，右列 `x = 632`）与当前列游标 `y`。
  - 优先填满左列（`#1, #2, ...`）；当下一题在左列放不下且左列已有题时，切换到右列顶部（`col = 1, y = content_top`）；当右列也放不下且右列已有题时，换新页回到左列顶部（`col = 0, y = CONTENT_TOP_NEXT`）。
  - 相比固定行高成对排版，左→右列流式排版在小学错题高矮不一（计算题矮、应用题/几何题高）的场景下空白浪费最小，且完全符合中文试卷阅读顺序。

### 4.3 中文字体渲染与跨平台优雅降级

为确保在 `python:3.12-slim` 生产容器、macOS 本机及极简 CI 环境下均 **100% 稳定生成合法清晰、绝不乱码（无 `□□□` 豆腐块）的 PDF**：
1. **Docker 生产镜像**：在 `Dockerfile` 中通过 `apt-get install -y --no-install-recommends fonts-wqy-microhei` 安装轻量开源中文字体（仅 ~5 MB），位于 `/usr/share/fonts/truetype/wqy/wqy-microhei.ttc`。
2. **字体探测链（`resolve_pdf_font(explicit_path)`）**：
   1. 环境变量 `MISTAKE_PDF_FONT_PATH`（若配置且文件可读）；
   2. Linux 常见 CJK 字体：`/usr/share/fonts/truetype/wqy/wqy-microhei.ttc`、`/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc`、`/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc`、`/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc`；
   3. macOS 常见 CJK 字体：`/System/Library/Fonts/PingFang.ttc`、`/System/Library/Fonts/Hiragino Sans GB.ttc`、`/System/Library/Fonts/STHeiti Light.ttc`；
   4. **无 CJK 字体优雅降级**：若上述路径均不存在，标记 `supports_cjk = False`，使用 Pillow 内置矢量位图缩放接口 `ImageFont.load_default(size=...)`，并将文本自动切换为干净的 ASCII 模板（如 `Mistake Sheet (5 items)`、`#1  [2/3]`、`Page 1 / 2`），绝不渲染乱码框或抛异常。
3. **离线单元测试要求**：`test_mistake_pdf.py` 必须同时覆盖有字体（正常路径）与强制降级（`font_path="__missing__"` 模拟无 CJK 字体环境）两种场景，验证 PDF 魔数 `%PDF-`、`/MediaBox [ 0 0 595.2 841.92 ]`、一栏/两栏多页分页页数差异、超高图不越界以及 `max_pdf_items` 上限校验。

---

## 5. 三端契约同步方案与护卫测试扩展

### 5.1 新增跨端枚举与 DTO 映射表

| 名称 | Python (`domain/enums.py` / `api/schemas.py`) | TypeScript (`frontend/src/contracts/mistake-api.ts`) | Kotlin (`core/model/MistakeModels.kt`) |
| :--- | :--- | :--- | :--- |
| `PdfLayoutMode` | `SINGLE_COLUMN = "single_column"`, `TWO_COLUMN = "two_column"` | `'single_column' \| 'two_column'` | `enum class PdfLayoutMode(val wireValue: String)` |
| `MistakeItem` | `MistakeItemDTO`：`id`, `title`, `category`, `tags: tuple[str, ...]`, `practice_count: int`, `correct_count: int`, `image_url: str`, `image_format: ImageFormat`, `width: int`, `height: int`, `file_size_bytes: int`, `created_at_epoch_s: int`, `updated_at_epoch_s: int`, `deleted_at_epoch_s: int \| None` | `MistakeItemDTO`（`deleted_at_epoch_s: number \| null`） | `MistakeItemDto`（时间戳与 `fileSizeBytes` 用 `Long`，`deletedAtEpochS: Long?`） |
| `MistakeListResponse` | `MistakeListResponseDTO`：`items: tuple[MistakeItemDTO, ...]`, `total: int`, `trashed: bool` | `MistakeListResponseDTO` | `MistakeListResponseDto` |
| `MistakeMeta` | `MistakeMetaDTO`：`categories`, `tags`, `preset_categories`, `preset_tags` (`tuple[str, ...]`), `max_pdf_items: int` | `MistakeMetaDTO` | `MistakeMetaDto` |
| `UpdateMistakeRequest` | `UpdateMistakeRequestDTO`：`title: str \| None`, `category: str \| None`, `tags: tuple[str, ...] \| None`, `practice_count: int \| None`, `correct_count: int \| None` | `UpdateMistakeRequestDTO`（全可选 `?: ... \| null`） | `UpdateMistakeRequestDto`（全可空默认 `null`） |
| `ExportMistakePdfRequest` | `ExportMistakePdfRequestDTO`：`mistake_ids: tuple[str, ...]`, `layout: PdfLayoutMode`, `sheet_title: str \| None` | `ExportMistakePdfRequestDTO`（`sheet_title?: string \| null`） | `ExportMistakePdfRequestDto`（`sheetTitle: String? = null`） |
| `MistakeDeleteResponse` | `MistakeDeleteResponseDTO`：`id: str`, `status: str` | `MistakeDeleteResponseDTO` | `MistakeDeleteResponseDto` |

### 5.2 `backend/tests/test_harness_guardrails.py` 扩展计划

- 将 `PdfLayoutMode` 纳入枚举跨端一致性检查（读取 `frontend/src/contracts/mistake-api.ts` 与 `core/model/MistakeModels.kt`）。
- 扩展 `canonicalize_python_type`、`canonicalize_ts_type`、`canonicalize_kotlin_type` 支持 `PdfLayoutMode`、`ImageFormat`、`list[str]`（`tuple[str, ...]` / `readonly string[]` / `List<String>`）与 `list[MistakeItemDTO]`。
- 将上述 6 个错题 DTO 加入三端字段名、类型、可空性与可选性一致性自动化测试，保证任何一端漏改字段都能在 `./scripts/verify.sh --fast` 立即拦截。

---

## 6. Android 原生固定竖屏 UI 与架构设计

> **约束遵守**：继续保持固定竖屏（`android:screenOrientation="portrait"`、`resizeableActivity="false"`），**零新增 Gradle 外部依赖**（不引入 Coil/Glide/Room，继续复用 OkHttp + `org.json` + Android `BitmapFactory` + Compose Material 3），所有网络请求仅经 `EraseGatewayApi` 访问 Paper Eraser 网关。

### 6.1 顶层导航与鉴权联动

- 新增 `enum class AppRootTab { ERASE, MISTAKES }`，由 `MainActivity` 中的根 `Workspace` 管理。
- **底部双 Tab 导航栏**：仅在已登录且处于顶层页面时显示（`ERASE` 的 `CAPTURE_GUIDE` 阶段，以及 `MISTAKES` 的主列表页），进入全屏 `CROP_ROTATE_REVIEW`、`FALLBACK_EDITING`、错题详情或回收站子页时自动隐藏，确保固定竖屏有效画布与阅读高度最大化。
- **网关与会话同步**：
  - `PortraitWorkspaceViewModel` 暴露只读 `activeGateway: StateFlow<EraseGatewayApi>`，在启动恢复会话、登录成功、退出登录、修改服务器设置时实时更新。
  - `MainActivity` 通过 `LaunchedEffect` 将最新 `EraseGatewayApi` 同步给 `MistakeBookViewModel.bindGateway(gateway, userId)`；当 `userId` 切换或登出时自动清空错题本内存状态与图片缓存，彻底防止多账号切换串数据。
  - 当 `MistakeBookViewModel` 收到任意 `401 UNAUTHORIZED` 时回调 `workspaceVm.handleExternalUnauthorized()`，统一退回 `LOGIN` 页并提示「登录已过期或已失效，请重新登录」。

### 6.2 两条录入链路与统一 `SaveMistakeSheet`

```text
路径 A（跳过擦除直存）：
  CaptureScreen ──▶ CropScreen（旋转 90° + 拖拽选框）
                        ├── [确认擦除] ──▶ 原有 Stage 0 → TextIn → EditorScreen 流程（无回归）
                        └── [直接存错题] ──▶ AndroidPreUploadImagePreparer（本地转正+裁剪+压缩 JPEG）
                                                └──▶ 弹出 SaveMistakeSheet ──▶ POST /api/v1/mistakes

路径 B（擦除微调后入库）：
  EditorScreen（画笔补擦/局部还原）
      ├── 顶栏 [存入错题本] 图标 / 导出弹层 [存入错题本]
      └──▶ AndroidFallbackLayerComposer.exportFlattenedComposite(...)
               └──▶ 弹出 SaveMistakeSheet ──▶ POST /api/v1/mistakes
```

- **`SaveMistakeSheet`（统一录入底部抽屉）**：
  - 顶部展示待入库图片缩略图与尺寸预览；
  - 学科分类选择区（展示 `meta.categories` 芯片，支持点「+ 自定义」现场输入新分类）；
  - 标签多选区（`FlowRow` 展示 `meta.tags` 芯片，支持点「+ 新标签」现场添加）；
  - 可选标题/备注输入框（如「第三单元分数除法应用题」）；
  - 初始「做题次数」「做对次数」步进器（默认 `0 / 0`，UI 实时约束 `0 <= correct <= practice`：`correct` 上调超过 `practice` 时自动同步递增 `practice`，`practice` 下调低于 `correct` 时自动收敛 `correct`）；
  - 提交按钮带加载态，成功后 Toast 提示「已存入错题本」并提供快捷入口切换至错题本。

### 6.3 `MistakeBookViewModel`（UDF）与页面拆分

- **核心模块（`feature/mistakes/`）**：
  1. `MistakeBookContract.kt`：定义 `MistakeFilterState`（`category: String?`, `selectedTags: Set<String>`, `minPracticeCount: Int?`, `maxPracticeCount: Int?`, `minCorrectCount: Int?`, `maxCorrectCount: Int?`）、`MistakeSubScreen`（`LIST`, `DETAIL`, `TRASH`）、`MistakeBookUiState`、`MistakeBookIntent`、`MistakeBookEffect`。
  2. `MistakeBookViewModel.kt`：
     - 独立维护 `activeItems + activeFilter` 与 `trashItems + trashFilter`，互不干扰；
     - 维护有界内存图片缓存（`LinkedHashMap` LRU，上限 40 张图片 / 24 MiB，经已鉴权 `gateway.downloadMistakeImage(url)` 加载并去重并发请求）；
     - 快捷次数更新：`QuickIncrementPractice(id, alsoCorrect)` 直接计算新值并调用 `PATCH /api/v1/mistakes/{id}`（`+1 做题` 只加 `practiceCount`；`+1 做对` 同时加 `practiceCount` 与 `correctCount`，一次点击安全满足不变量）；
     - 多选导出队列：`selectedIds: List<String>` 保序存储，支持上移/下移调序、移出及校验上限 `meta.maxPdfItems`；
     - `ExportSelectedToPdf(layout, sheetTitle)` 调用 `POST /api/v1/mistakes/export-pdf` 获取 PDF 字节后交由 `PdfExportPort.savePdfToDownloads(...)` 落盘，并通过 `MistakeBookEffect.PdfSaved` 通知 UI 展示打开/分享按钮；
     - `DownloadMistakeImage(item)` 下载原图后复用 `PaperExportPort.export(asset, ExportTarget.MEDIA_STORE_GALLERY)` 保存至系统相册。
  3. **Compose 页面与弹层**：
     - `MistakeListScreen.kt`：错题本主列表、已生效筛选条件条、多选导出模式顶栏、快捷 `+1做题 / +1做对`、单图下载、移入回收站、入口进回收站与「拍错题」FAB。
     - `MistakeFilterSheet.kt`：4 维度筛选底部抽屉（分类、多选标签、做题次数 min/max、做对次数 min/max），**主列表与回收站完全复用**，校验 `min <= max`。
     - `MistakeDetailScreen.kt`：高清看图 + 完整元数据与次数编辑 + 单图保存相册 + 移入回收站。
     - `MistakePdfExportSheet.kt`：A4 PDF 导出面板，支持切换「一栏布局」/「两栏布局」、填写卷头标题、调整勾选题目顺序、一键生成下载并支持「分享/打开 PDF」。
     - `MistakeTrashScreen.kt`：回收站专属页面，展示隔离提示、支持 4 维度筛选、每张卡片清晰展示「加入回收站日期」（格式化 `deletedAtEpochS`）、提供「恢复」与二次确认 `AlertDialog` 保护的「彻底删除」。

### 6.4 网络层与 PDF 下载/分享端口

1. **`OkHttpEraseGatewayApi` 更新**：
   - 更新 `PROTECTED_ROUTE` 正则放行全部错题路由：
     `erase|(?:tasks|artifacts)/[A-Za-z0-9_-]+|auth/(?:me|logout)|mistakes(?:/(?:meta|export-pdf|[A-Za-z0-9_-]+(?:/(?:image|trash|restore))?))?`
   - 新增下载上限常量 `MAX_PDF_BYTES = 48L * 1024 * 1024`（48 MiB）。
   - 补齐 `EraseGatewayApi` 10 个错题接口方法（带合理的默认/实现与 `MistakeJsonCodec` 编解码）。
2. **`PdfExportPort` 与 `AndroidPaperExportPort`**：
   - 新增 `ExportedPdfAsset(bytes, suggestedFilename, pageCount, itemCount)`、`PdfExportOutcome`（`SavedToDownloads(uri, displayName)`、`SharedViaSystemSheet`、`OpenedInViewer`、`Failed(reason)`）与接口 `PdfExportPort`。
   - `AndroidPaperExportPort` 同时实现 `PaperExportPort` 与 `PdfExportPort`：
     - **保存 PDF 到下载目录**：Android 10+（API 29+）使用 `MediaStore.Downloads.EXTERNAL_CONTENT_URI` + `RELATIVE_PATH = "${Environment.DIRECTORY_DOWNLOADS}/PaperEraser"` + `IS_PENDING = 1 -> 0`（无需存储权限）；Android 8–9（API 26–28）校验 `WRITE_EXTERNAL_STORAGE` 后写入公共下载目录 `Downloads/PaperEraser/`。
     - **分享 / 打开 PDF**：写入 `cacheDir/paper_exports/pdf-*/<filename>.pdf`（复用既有 `res/xml/file_paths.xml` 配置）并通过 `FileProvider.getUriForFile` 发起 `Intent.ACTION_SEND`（`application/pdf`）或 `Intent.ACTION_VIEW`（`application/pdf`）。

---

## 7. 实施步骤（Stage 3 严格按此顺序执行）

- [ ] **Step 1：后端领域模型、端口协议与独立 SQLite + 磁盘图片存储适配器及离线单测**
  - 目标：建立错题本纯领域模型、枚举、错误码、`MistakeStore` 端口与 `SqliteMistakeStore` 适配器（含预置分类/标签、用户自定义扩展、4 维筛选、回收站严格隔离、防路径穿越落盘与彻底删除同步清理物理文件），并补齐全面离线单元测试。
  - 涉及文件：
    - `backend/src/paper_eraser/domain/enums.py`
    - `backend/src/paper_eraser/domain/errors.py`
    - `backend/src/paper_eraser/domain/mistakes.py`（新增）
    - `backend/src/paper_eraser/ports/mistake_store.py`（新增）
    - `backend/src/paper_eraser/adapters/mistakes/__init__.py`（新增）
    - `backend/src/paper_eraser/adapters/mistakes/sqlite_store.py`（新增）
    - `backend/tests/test_mistake_store.py`（新增）
  - 验证方式：`.venv/bin/python -m unittest backend/tests/test_mistake_store.py -v && .venv/bin/ruff check backend/src backend/tests && .venv/bin/mypy backend/src backend/tests`

- [ ] **Step 2：A4 画布一栏/两栏多页流式 PDF 生成引擎及离线单测**
  - 目标：基于现有 `Pillow` 实现两阶段 A4（150 DPI `1240×1754`）一栏/两栏流式 PDF 生成器（等比缩放防裁剪变形、自动跨页分页、单页内存峰值控制、中文字体探测与无 CJK 字体时的 ASCII 优雅降级），并补齐离线单元测试。
  - 涉及文件：
    - `backend/src/paper_eraser/adapters/mistakes/pdf_renderer.py`（新增）
    - `backend/tests/test_mistake_pdf.py`（新增）
  - 验证方式：`.venv/bin/python -m unittest backend/tests/test_mistake_pdf.py -v && .venv/bin/ruff check backend/src backend/tests && .venv/bin/mypy backend/src backend/tests`

- [ ] **Step 3：FastAPI 错题 REST 路由、鉴权与限流中间件、配置项与容器部署模板及后端集成测试**
  - 目标：完成 `/api/v1/mistakes/*` 全部 10 个 HTTP 端点、`_GatewayGuardMiddleware` 鉴权与分层请求体体积限制、PDF 导出并发限制、环境变量配置、Dockerfile/部署模板更新，并通过离线 FastAPI ASGI 集成测试覆盖鉴权、多账号隔离、4 维筛选、回收站隔离、彻底删除与 A4 PDF 导出边界。
  - 涉及文件：
    - `backend/src/paper_eraser/config/settings.py`
    - `backend/src/paper_eraser/api/schemas.py`
    - `backend/src/paper_eraser/api/routes.py`
    - `backend/src/paper_eraser/api/mistakes.py`（新增）
    - `backend/src/paper_eraser/api/app.py`
    - `Dockerfile`
    - `.env.example`
    - `deploy/.env.production.example`
    - `deploy/DEPLOY.md`
    - `backend/tests/test_mistake_api.py`（新增）
  - 验证方式：`.venv/bin/python -m unittest discover -s backend/tests -v && .venv/bin/ruff check backend/src backend/tests && .venv/bin/mypy backend/src backend/tests`

- [ ] **Step 4：三端契约同步（Python ↔ TypeScript ↔ Kotlin）、护卫测试扩展与架构文档（ADR-007 & `AGENTS.md`）**
  - 目标：同步 TypeScript 与 Kotlin 错题本契约，扩展 `test_harness_guardrails.py` 自动校验三端枚举/DTO 一致性，沉淀 `ADR-007` 并更新 `AGENTS.md` 批次范围说明。
  - 涉及文件：
    - `frontend/src/contracts/mistake-api.ts`（新增）
    - `android/app/src/main/kotlin/com/papereraser/android/core/model/MistakeModels.kt`（新增）
    - `backend/tests/test_harness_guardrails.py`
    - `docs/adr/007-mistake-book-and-a4-pdf-architecture.md`（新增）
    - `AGENTS.md`
  - 验证方式：`./scripts/verify.sh --fast`

- [ ] **Step 5：Android 网络层错题 API、JSON 编解码与 PDF 下载/分享端口及 JVM 单测**
  - 目标：实现 `MistakeJsonCodec`、扩展 `EraseGatewayApi` 与 `OkHttpEraseGatewayApi`（更新 `PROTECTED_ROUTE` 正则与 `MAX_PDF_BYTES`）、新增 `PdfExportPort` 并在 `AndroidPaperExportPort` 实现 `MediaStore.Downloads` 与 `FileProvider` PDF 分享/打开，补齐 MockWebServer 离线 JVM 单测。
  - 涉及文件：
    - `android/app/src/main/kotlin/com/papereraser/android/core/network/MistakeJsonCodec.kt`（新增）
    - `android/app/src/main/kotlin/com/papereraser/android/core/network/EraseGatewayApi.kt`
    - `android/app/src/main/kotlin/com/papereraser/android/core/network/OkHttpEraseGatewayApi.kt`
    - `android/app/src/main/kotlin/com/papereraser/android/core/imaging/PdfExportPort.kt`（新增）
    - `android/app/src/main/kotlin/com/papereraser/android/core/imaging/AndroidPaperExportPort.kt`
    - `android/app/src/test/kotlin/com/papereraser/android/core/network/MistakeGatewayApiTest.kt`（新增）
  - 验证方式：`(cd android && ./gradlew testDebugUnitTest --tests "*MistakeGatewayApiTest*" --tests "*OkHttpEraseGatewayApi*")`

- [ ] **Step 6：Android `MistakeBookViewModel` 状态机、筛选/回收站/次数/PDF 导出逻辑及 JVM 单测**
  - 目标：实现固定竖屏错题本 UDF 状态机与 ViewModel（主列表/回收站状态与 4 维筛选独立隔离、快捷 `+1 做题/+1 做对`、次数不变量校验、单图相册下载、多选排序与 A4 PDF 导出、有界内存图片缓存、401 未授权联动），并补齐离线 JVM 单测。
  - 涉及文件：
    - `android/app/src/main/kotlin/com/papereraser/android/feature/mistakes/MistakeBookContract.kt`（新增）
    - `android/app/src/main/kotlin/com/papereraser/android/feature/mistakes/MistakeBookViewModel.kt`（新增）
    - `android/app/src/test/kotlin/com/papereraser/android/feature/mistakes/MistakeBookViewModelTest.kt`（新增）
  - 验证方式：`(cd android && ./gradlew testDebugUnitTest --tests "*MistakeBookViewModelTest*")`

- [ ] **Step 7：Android Compose UI 全链路集成与全量离线门禁**
  - 目标：完成固定竖屏顶层 Tab 切换（试卷擦除 / 错题本）、`CropScreen`「直接存错题」直存链路、`EditorScreen`「存入错题本」入库链路，以及错题本全套 Compose 界面（`SaveMistakeSheet`、`MistakeFilterSheet`、`MistakeListScreen`、`MistakeDetailScreen`、`MistakePdfExportSheet`、`MistakeTrashScreen`），验证既有擦除链路无回归并跑通全量门禁与 Debug APK 构建。
  - 涉及文件：
    - `android/app/src/main/kotlin/com/papereraser/android/MainActivity.kt`
    - `android/app/src/main/kotlin/com/papereraser/android/feature/workspace/PortraitWorkspaceContract.kt`
    - `android/app/src/main/kotlin/com/papereraser/android/feature/workspace/PortraitWorkspaceViewModel.kt`
    - `android/app/src/main/kotlin/com/papereraser/android/feature/crop/CropScreen.kt`
    - `android/app/src/main/kotlin/com/papereraser/android/feature/editor/EditorScreen.kt`
    - `android/app/src/main/kotlin/com/papereraser/android/feature/mistakes/SaveMistakeSheet.kt`（新增）
    - `android/app/src/main/kotlin/com/papereraser/android/feature/mistakes/MistakeFilterSheet.kt`（新增）
    - `android/app/src/main/kotlin/com/papereraser/android/feature/mistakes/MistakeListScreen.kt`（新增）
    - `android/app/src/main/kotlin/com/papereraser/android/feature/mistakes/MistakeDetailScreen.kt`（新增）
    - `android/app/src/main/kotlin/com/papereraser/android/feature/mistakes/MistakePdfExportSheet.kt`（新增）
    - `android/app/src/main/kotlin/com/papereraser/android/feature/mistakes/MistakeTrashScreen.kt`（新增）
    - `android/app/src/main/res/values/strings.xml`
    - `android/app/src/test/kotlin/com/papereraser/android/feature/workspace/PortraitWorkspaceViewModelTest.kt`（按需补齐直存/入库单测）
  - 验证方式：`./scripts/verify.sh --android && (cd android && ./gradlew assembleDebug)`

---

## 8. 门禁与真机验证计划

- **离线门禁（Stage 4）**：
  - `./scripts/verify.sh --android`（覆盖 Git 敏感文件检查、Bash/Python 语法、离线网络护卫、全量 Python 单元测试、三端契约护卫、TypeScript `tsc --noEmit`、`ruff`、`mypy`、Android JVM 单元测试）。
  - `(cd android && ./gradlew assembleDebug)` 确认 Debug APK 构建无误。
- **独立审查（Stage 5，必做）**：
  - 涉及认证中间件改造、文件系统写入/删除（路径穿越防护）、SQLite 持久化、跨端协议新增与 A4 PDF 内存控制，必须派发独立 Review 子 Agent 审查全量 `git diff` 与红线合规。
- **部署与真机冒烟（Stage 6）**：
  - 后端部署：`./scripts/deploy_aliyun.sh --host root@47.105.114.38`，核验 `/api/v1/health` 与 `/app/data/paper_eraser_mistakes.db`、`mistakes_media` 正常初始化。
  - 真机安装：`cd android && ./gradlew installDebug`，走通两条入库路径（擦除后存 + 裁剪直存）、分类/标签自定义、4 维筛选、手工改做题/做对次数、单图保存相册、多选生成一栏与两栏 A4 PDF 下载打开、移入回收站（主列表不可见）、回收站 4 维筛选与日期展示、二次确认彻底删除。

# TextIn 接口规范与安全配置约定

## 1. 接口契约（自动擦除手写文字）

* **Endpoint**: `POST https://api.textin.com/ai/service/v1/handwritten_erase`
* **认证请求头**:
  * `x-ti-app-id`: TextIn 应用 ID（来自控制台「工作台 → 账号设置 → 开发者信息」）
  * `x-ti-secret-code`: TextIn 应用密钥
* **请求体格式**:
  * `Content-Type: application/octet-stream`（推荐，直接传输图片二进制字节）
  * 或 `Content-Type: text/plain`（传输公网可访问的图片 URL）
* **返回 JSON 结构**:
  * `code`: `200` 表示成功；常见错误如 `40003` 表示余额不足
  * `message`: 状态/错误描述
  * `duration`: 服务端处理耗时（ms）
  * `x_request_id`: 请求追踪 ID（日志必须记录，便于排查）
  * `result.image`: 处理后图片的 Base64 编码（不含或可能含 data URI 前缀，解码时需兼容剥离）

## 2. 工程健壮性要求

* **超时与重试**：建议单次请求超时设为 `30s~60s`；仅对网络超时或 5xx 临时错误做有限次退避重试，对 `40003`（余额不足）或 `4xx` 鉴权错误立即快速失败并给出明确业务错误码。
* **图片预处理限制**：TextIn 支持常见 JPG/PNG/BMP/WEBP；移动端拍摄的 `HEIC` 格式必须先在端侧（Android `PreUploadImagePreparer`）或后端预处理阶段转码为 `JPEG`/`PNG`；上传前应检查文件大小与分辨率，建议在移动端先完成 EXIF 转正与长边压缩（默认 ≤ 2400 px）以降低移动弱网传输延迟。
* **密钥安全红线**：
  * 任何真实 `TEXTIN_APP_ID` 与 `TEXTIN_SECRET_CODE` **只能保存在本地 `.env` 或后端密钥管理服务中**；
  * `.env.example` 仅允许保留空占位符；
  * 禁止将密钥硬编码在源码中、禁止提交到 Git、禁止打印到日志或 API 响应体中；
  * **Android APK / 移动客户端严禁内嵌任何 TextIn 密钥**（包括源码、`BuildConfig`、`AndroidManifest.xml`、资源文件），**严禁 Android App 或任何客户端直连 TextIn API**，所有外部 API 调用必须经过后端代理网关（`/api/v1/*`）。

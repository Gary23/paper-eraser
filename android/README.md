# Paper Eraser Android Client (Phase 1 Architecture Skeleton)

原生 Android 客户端架构骨架（**Kotlin + Jetpack Compose + CameraX + Android Canvas/Skia + MVVM/UDF**），固定竖屏运行（Fixed Portrait）。

> **Phase 1 边界声明**：本目录当前仅包含分层包结构、固定竖屏约束、与后端 1:1 对齐的不可变数据契约、端口接口及单向数据流（UDF）状态机定义，**不含** Gradle wrapper 二进制、完整 Compose 页面 UI、CameraX 实机相机实现或本地业务数据库。

## 分层包结构（`com.papereraser.android`）

```text
core/
├── config/
│   ├── PortraitOrientationPolicy.kt   # 固定竖屏锁定策略与安全区契约
│   └── GatewayEndpointConfig.kt       # 后端代理网关配置（严禁直连 TextIn 或内嵌密钥）
├── model/
│   ├── EraseApiModels.kt              # 与后端 backend/api/schemas.py 1:1 对齐的 DTO
│   └── EditorModels.kt                # ViewportTransform、BrushStroke、三层文档与导出模型
├── network/
│   └── EraseGatewayApi.kt             # 唯一网络边界：仅访问后端 `/api/v1/*` 代理网关
└── imaging/
    ├── PreUploadImagePreparer.kt      # 端侧 EXIF 转正、HEIC->JPEG、长边压缩
    ├── PaperCapturePort.kt            # CameraX 实时纸张边缘引导与拍照端口占位
    └── PaperExportPort.kt             # MediaStore 相册 / PrintManager 打印 / 系统分享端口
feature/
├── editor/
│   ├── ManualFallbackCanvasEngine.kt  # 双指缩放平移 vs 单指画笔手势仲裁与坐标正逆变换
│   └── FallbackLayerComposer.kt       # Android Canvas/Skia 三层合成与长按对比契约
└── workspace/
    ├── PortraitWorkspaceUiState.kt    # 固定竖屏 UDF 不可变 UI 状态（含切后台恢复与底部拇指区）
    └── PortraitWorkspaceContract.kt   # UDF Intent / Effect 与 ViewModel 契约接口
```

## 安全与架构红线

1. **严禁在 APK / 资源 / BuildConfig / 源码中写入 `TEXTIN_APP_ID`、`TEXTIN_SECRET_CODE` 或直连 `api.textin.com`**。
2. **固定竖屏 != 免方向校正**：竖持手机拍横版试卷或相机传感器旋转仍会产生方向偏差，上传前必须经由 `PreUploadImagePreparer` 执行 EXIF 转正，并保留后端 Stage 1 方向校正与切边拉平。
3. **手势与窄屏适配**：采用 `hold_to_compare` / `toggle` 替代窄屏左右分屏；编辑态严格仲裁单指画笔与双指缩放平移。

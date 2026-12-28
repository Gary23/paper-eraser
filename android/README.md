# Paper Eraser Android

原生固定竖屏客户端使用 Kotlin、Jetpack Compose、CameraX 和 Android Canvas/Skia。工程支持 Android 8.0（API 26）及以上，使用 JDK 17、Gradle 8.11.1 和 Android SDK 35 构建。

## 使用流程

1. 用内测邀请码或管理员账号登录。会话有效时再次打开应用可直接拍照。登录页的「服务器设置」可切换环境，测试连接检查网关健康状态。运维令牌可在高级设置中填写。
2. 允许相机权限后对齐取景框拍照，或从相册选图。拍照或选图后会先进入「旋转与裁剪」确认页（可按需顺时针旋转 90°、拖动四角调整范围或拖动框内移动选区），点击「确认擦除」后再上传擦除。
3. 在编辑页单指补擦或还原，双指缩放和平移。对比页支持按住查看原图和点击切换。重新裁剪会离开当前编辑并清空手动笔迹。
4. 从「导出」保存到相册、分享或打印。上传或擦除期间切到后台，回到前台会按任务 ID 查询结果。任务和编辑状态仅保存在当前应用进程中。

## 构建与测试

从本目录运行以下命令。根据本机安装位置设置 `ANDROID_HOME`。

```bash
ANDROID_HOME="$HOME/Library/Android/sdk" ./gradlew testDebugUnitTest assembleDebug
```

JVM 测试使用本地 HTTP 模拟服务，覆盖网关 JSON 契约、鉴权、会话恢复与失效、部署子路径和重定向，以及上传前旋转裁剪、笔迹历史、坐标变换、工作区流程与后台恢复。调试 APK 位于 `app/build/outputs/apk/debug/app-debug.apk`。

## 客户端分层

| 包 | 职责 |
| --- | --- |
| `core/config` | 竖屏策略、网关地址校验、运行时配置和本地会话存储。 |
| `core/model` | 网关 DTO、坐标变换、画笔图层与导出模型。 |
| `core/network` | OkHttp 网关客户端、认证、表单上传、任务恢复、产物下载和 JSON 编解码。 |
| `core/imaging` | 相机捕获端口、端侧 EXIF 转正与 JPEG 压缩、系统相册/分享/A4 打印适配器。 |
| `feature/auth` | 内测邀请码登录与管理员登录。 |
| `feature/capture`、`feature/crop` | CameraX 预览与拍照、系统选图、旋转和裁剪。 |
| `feature/editor` | 画笔、缩放平移、原图对比和三层合成导出。 |
| `feature/settings` | 网关配置与匿名健康检查。 |
| `feature/workspace` | 竖屏工作区状态、任务恢复与导出调度。 |

`SharedPreferencesGatewaySettingsStore` 和 `SharedPreferencesAuthSessionStore` 将网关配置和登录会话保存在应用私有存储。默认网关为 `https://falimora.cn/paper-eraser`（会自动将历史预留测试地址 `http://47.105.114.38/paper-eraser` 迁移至 HTTPS 域名）。本地模拟器可通过「服务器设置」切换到 `http://10.0.2.2:8000`。健康检查保持匿名，受保护请求发往配置的网关同源 API 路径时优先使用 Bearer 会话。切换网关、退出登录或收到受保护请求的 401 响应时，应用会清除本地会话。

未手动调整的试卷先在端侧按 EXIF 转正、压缩，再交给网关自动转正和切边。手动调整过的试卷按顺时针旋转、裁剪、压缩的顺序处理，并关闭网关自动转正和切边。Android 8.0 至 9 保存到相册需要系统存储权限。Android 10 及以上使用 MediaStore 保存到 `Pictures/PaperEraser`。

## 安全与架构红线

1. 供应商凭据仅由后端保管。Android 客户端的擦除请求统一发往 Paper Eraser 网关。
2. 网络默认使用 HTTPS，明文 HTTP 仅开放给清单网络安全配置中的本地和临时联调地址。

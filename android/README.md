# Paper Eraser Android

原生固定竖屏客户端使用 Kotlin、Jetpack Compose、CameraX 和 Android Canvas/Skia。工程支持 Android 8.0（API 26）及以上，使用 JDK 17、Gradle 8.11.1 和 Android SDK 35 构建。

## 使用流程

1. 从右上角设置网关地址和访问令牌。测试连接只检查网关健康状态，不验证令牌。
2. 允许相机权限后对齐取景框拍照，或从相册选图。默认直接擦除。需要调整时先选中「裁剪/旋转」，再拍照或选图，拖动四角调整范围，拖动框内移动选区。
3. 在编辑页单指补擦或还原，双指缩放和平移。对比页支持按住查看原图和点击切换。重新裁剪会离开当前编辑并清空手动笔迹。
4. 从「导出」保存到相册、分享或打印。上传或擦除期间切到后台，回到前台会按任务 ID 查询结果。任务和编辑状态仅保存在当前应用进程中。

## 构建与测试

从本目录运行以下命令。根据本机安装位置设置 `ANDROID_HOME`。

```bash
ANDROID_HOME="$HOME/Library/Android/sdk" ./gradlew testDebugUnitTest assembleDebug
```

JVM 测试使用本地 HTTP 模拟服务，覆盖网关 JSON 契约、鉴权与错误、部署子路径，上传前旋转裁剪计算、笔迹历史、坐标变换、工作区流程与后台恢复。调试 APK 位于 `app/build/outputs/apk/debug/app-debug.apk`。

## 客户端分层

| 包 | 职责 |
| --- | --- |
| `core/config` | 竖屏策略、网关 URL 校验与运行时配置。 |
| `core/model` | 网关 DTO、坐标变换、画笔图层与导出模型。 |
| `core/network` | OkHttp 网关客户端、表单上传、任务恢复、产物下载和 JSON 编解码。 |
| `core/imaging` | 相机捕获端口、端侧 EXIF 转正与 JPEG 压缩、系统相册/分享/A4 打印适配器。 |
| `feature/capture`、`feature/crop` | CameraX 预览与拍照、系统选图、旋转和裁剪。 |
| `feature/editor` | 画笔、缩放平移、原图对比和三层合成导出。 |
| `feature/settings` | 网关配置与匿名健康检查。 |
| `feature/workspace` | 竖屏工作区状态、任务恢复与导出调度。 |

`SharedPreferencesGatewaySettingsStore` 将网关地址和可选访问令牌保存在应用私有存储。默认地址为模拟器上的 `http://10.0.2.2:8000`。网关地址支持部署子路径，健康检查保持匿名，受保护请求仅向配置的网关同源地址发送令牌。

未手动调整的试卷先在端侧按 EXIF 转正、压缩，再交给网关自动转正和切边。手动调整过的试卷按顺时针旋转、裁剪、压缩的顺序处理，并关闭网关自动转正和切边。Android 8.0 至 9 保存到相册需要系统存储权限。Android 10 及以上使用 MediaStore 保存到 `Pictures/PaperEraser`。

## 安全与架构红线

1. 供应商凭据仅由后端保管。Android 客户端的擦除请求统一发往 Paper Eraser 网关。
2. 网络默认使用 HTTPS，明文 HTTP 仅开放给清单网络安全配置中的本地和临时联调地址。

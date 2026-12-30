# DeepDive 发布与 GitHub Actions

## 工作流

| 文件 | 触发 | 产物 |
| --- | --- | --- |
| `.github/workflows/ci.yml` | 任意 push / PR | 离线全量测试、语法检查，不上传应用 |
| `.github/workflows/release.yml` | tag `v*` 或手动 `workflow_dispatch` | 自包含 `DeepDive.app` 的 DMG / ZIP / `SHA256SUMS.txt` |

Release 默认在 `macos-15`（Apple Silicon / arm64）构建。每次构建：

1. 安装 `requirements-build.txt`，恢复/下载端侧 ONNX 模型（GitHub Actions cache `models`）；
2. 用 `DeepDive.spec` 把 Python、PySide6、PyObjC、sherpa-onnx、PortAudio 与模型冻结成 `dist/DeepDive.app`；
3. 运行 `DeepDive --deepdive-selfcheck`，验证 Qt/PyObjC/sherpa-onnx 等原生模块、gateway 依赖（FastAPI/uvicorn 可导入）、图标和四份模型文件；冻结 gateway 已额外通过本地启动冒烟验证；
4. 配置签名 secrets 时：导入 Developer ID Application 证书 → 逐层签名所有 Mach-O → zip 提交公证并 staple 到 `.app` → 生成并签名 DMG → 公证并 staple DMG → 生成 checksum；
5. 上传 Artifact；只有 **签名/公证成功的 tag 构建** 才会创建 GitHub Release。

没有签名 secrets 时仍会构建并上传 **ad-hoc 未签名 DMG/ZIP**，用于内部验证，不应作为公开正式发布。

## GitHub Repository Secrets

必须配置（正式发布）：

| Secret | 说明 |
| --- | --- |
| `APPLE_CERTIFICATE_P12_BASE64` | Developer ID Application `.p12` 的 base64 |
| `APPLE_CERTIFICATE_PASSWORD` | `.p12` 密码 |
| `KEYCHAIN_PASSWORD` | runner 临时 keychain 密码（任意强随机串） |

公证凭据（二选一）：

| App Store Connect API Key | 说明 |
| --- | --- |
| `APPLE_API_KEY_P8_BASE64` | `.p8` 文件 base64 |
| `APPLE_API_KEY_ID` | Key ID |
| `APPLE_API_ISSUER_ID` | Issuer ID |

或 Apple ID：

| Secret | 说明 |
| --- | --- |
| `APPLE_TEAM_ID` | Developer Team ID |
| `APPLE_ID` | Apple ID |
| `APPLE_APP_PASSWORD` | App 专用密码 |

可选 Repository Variable：`DEEPDIVE_HF_MIRROR`（默认 `https://hf-mirror.com`）。

## 本地验证命令

```bash
.venv/bin/python -m pip install -r requirements-build.txt
./scripts/build_release.sh
./dist/DeepDive.app/Contents/MacOS/DeepDive --deepdive-selfcheck
bash scripts/sign_macos_app.sh dist/DeepDive.app -   # 本地 ad-hoc 签名验证
bash scripts/package_dmg.sh dist/DeepDive.app /tmp/DeepDive.dmg
```

## 注意事项

- 签名脚本从最深 Mach-O 到 `.app` 外层逐层签名，不使用 `--deep`；Developer ID 使用 Hardened Runtime、timestamp 与 `packaging/entitlements.plist`（包含 `com.apple.security.device.audio-input`，否则正式签名产物无法使用麦克风）。
- 正式签名/公证后必须在真机或测试机验证：首次启动、麦克风授权与实际输入采集、屏幕录制、辅助功能权限；`--deepdive-selfcheck` 只验证模块和资源，不替代 TCC/真机语音门禁。
- GitHub Actions 结束时会删除临时 `.p12` 与 signing keychain（包括失败路径）。
- Ad-hoc 构建不启用 Hardened Runtime（没有同 Team ID 会让 Python framework 被库校验拒绝）。
- 自包含产物不包含 `.env`、真实 API Key、用户数据或 Keychain 条目；模型凭据在用户机器上通过设置页写入 Keychain。
- `scripts/download_models.py` 固定并校验四份端侧模型的 SHA-256；不匹配会重新下载并最终拒绝构建。GitHub Actions 引用固定到完整 commit SHA（注释保留版本 tag）。
- 设置 → 状态提供两步确认的“清除全部本地数据”（记忆/缩略图/遥测/声纹），保留模型凭据与配置。
- 尚未自动生成 Sparkle appcast / 自动更新签名；需要时在 Release 工作流后续增加。

# 变更记录

本文件按「日期 / 对象 / 原因 / 证据 / 回滚」记录每次会影响运行行为的改动。
只改文档、注释、测试的提交可以只写一行说明；改接口、配置流程、实体、存储结构必须写全五段。

## 0.3.0 — 2026-12-05

- **对象**：`custom_components/zhongran_gas/`（`const.py`、`api.py`、`config_flow.py`、`coordinator.py`、`translations/zh-Hans.json`、`strings.json`、`manifest.json`），以及 `tests/test_api_login.py`、`scripts/sms_login_probe.py`、README、`docs/获取私有凭据.md`。
- **原因**：在线端（mp）增加「手机号 + 图形验证码 + 短信验证码」登录和户号自动发现，减少抓包；Token 导入保留给在线端抓包和已有配置（缴费端 pay 未适配）。token 失效时让 HA 走重新认证，而不是把所有实体打成 unavailable；Token 导入账号仍走 Token 表单重新认证，旧 entry 没有 `auth_method` 时默认按 Token 处理，避免被强行推去短信。
- **证据**：
  - `python -m py_compile`：`const.py`、`api.py`、`config_flow.py`、`coordinator.py` 全部通过。
  - `ruff check`：改动文件全部通过。
  - 离线单测：`python -m unittest discover -s tests`，13 项全部通过（发短信、登录解析、错误分类、户号列表、验证码图片、埋点初始化）。
  - 配置流桩测试：`invalid_mobile` / Token 表单 / 验证码保存 / 验证码表单 / 短信→选户号→建 entry / reauth 清理旧 options token / Token 账号 reauth 分支，全部通过。
  - 线上只读探针：`python scripts/sms_login_probe.py --mobile <占位号> --captcha-only` 成功取回真实图形验证码（485 字节 JPEG），未发送短信、未登录。
  - **真机验证（2026-12-05）**：用户使用真实手机号完成图形验证码 → 收到短信 → 登录成功；按约定未记录手机号、验证码、token 等凭据。
  - **未覆盖**：缴费端（pay）未适配；多户号场景未专门验证；实体数值以用户 HA 实际显示为准。
- **回滚**：
  - 代码：切回 `v0.2.4`（提交 `098931c`）；或合并后用 `git revert <0.3.0 合并提交>`。
  - 数据：本次没有改配置 entry 结构；`mobile` / `auth_method` 是新增可选字段，旧 entry 不需要迁移。
  - 运行：把 `custom_components/zhongran_gas` 换回 v0.2.4 目录并重启 HA。

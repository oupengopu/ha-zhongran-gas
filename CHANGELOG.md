# 变更记录

本文件按「日期 / 对象 / 原因 / 证据 / 回滚」记录每次会影响运行行为的改动。
只改文档、注释、测试的提交可以只写一行说明；改接口、配置流程、实体、存储结构必须写全五段。

## 0.3.0 — 2026-12-05

- **对象**：`custom_components/zhongran_gas/`（`const.py`、`api.py`、`config_flow.py`、`coordinator.py`、`translations/zh-Hans.json`、`strings.json`、`manifest.json`），以及 `tests/test_api_login.py`、`scripts/sms_login_probe.py`、README、`docs/获取私有凭据.md`。
- **原因**：在线端（mp）增加「手机号 + 图形验证码 + 短信验证码」登录和户号自动发现，减少抓包；Token 导入保留给缴费端（pay）和已有配置。token 失效时让 HA 走重新认证，而不是把所有实体打成 unavailable。
- **证据**：
  - `python -m py_compile`：`const.py`、`api.py`、`config_flow.py`、`coordinator.py` 全部通过。
  - `ruff check`：改动文件全部通过。
  - 离线单测：`python -m unittest discover -s tests`，12 项全部通过（发短信、登录解析、错误分类、户号列表、验证码图片）。
  - 配置流桩测试：`invalid_mobile` / Token 表单 / 验证码保存 / 验证码表单 / 短信→选户号→建 entry / reauth 清理旧 options token，全部通过。
  - 线上只读探针：`python scripts/sms_login_probe.py --mobile <占位号> --captcha-only` 成功取回真实图形验证码（485 字节 JPEG），未发送短信、未登录。
  - **未验证**：真实手机号收短信、真实登录、`getBindGasCustList` 真实返回，需要用户手机配合；在完成前不合并 `main`、不打正式 release。
- **回滚**：
  - 代码：`git revert <0.3.0 提交>`；或切回 `v0.2.4`（提交 `098931c`）。
  - 数据：本次没有改配置 entry 结构；`mobile` 是新增可选字段，旧 entry 不需要迁移。
  - 运行：把 `custom_components/zhongran_gas` 换回 v0.2.4 目录并重启 HA。

# 变更记录

本文件按「日期 / 对象 / 原因 / 证据 / 回滚」记录每次会影响运行行为的改动。
只改文档、注释、测试的提交可以只写一行说明；改接口、配置流程、实体、存储结构必须写全五段。

## 0.3.1 — 2026-12-05

- **对象**：`custom_components/zhongran_gas/api.py`（`get_monthly_usage` 拆分为按自然年查询）、`tests/test_api_login.py`、`manifest.json`。
- **原因**：用户升级 0.3.0 后 HA 显示「今年累计用气 0、当前阶梯 1、距下一档 361、当前气价 3.29」，但账户历史月度数据到 2026-10 已累计 386 方，按 0-360/361-600 阶梯应为第二档 3.95。定位到月度用气查询有两个兼容问题：① 原实现用 `now - 365 天` 生成 `startTime`，跨年时会请求 13 个月，服务端对超过 1 年的区间可能静默返回 `status=2`；② `recordMonth` 只接受 6 位数字，服务端若返回 `2026-10` 这类格式会被整行丢弃。两者都会让 `rows` 为空，coordinator 把 ytd 算成 0，从而错判第一档。
- **证据**：
  - 修复前用户 HA 截图：今年累计 `0 m³`、当前阶梯 `1`、距下一档 `361 m³`、当前气价 `3.29`；历史月度样本（`tools/zhongran/monthlyUsage.json`）2026 年至 10 月累计 386 方，应命中第二档。
  - 离线单测新增 3 项：当前年/上一年分别请求并校验 `startTime/endTime`；`2026-10` 与 `202610` 都能归一化；当前年查询失败会上抛，上一年失败只降级不拖累今年 ytd。共 16 项全部通过。
  - `py_compile` 通过；改动文件 `ruff check` 通过。
- **回滚**：
  - 代码：切回 `v0.3.0`（提交 `e0d831d`）；或 `git revert <0.3.1 合并提交>`。
  - 数据：无配置 entry 结构变更，不需要迁移。
  - 运行：把 `custom_components/zhongran_gas` 换回 v0.3.0 目录并重启 HA。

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

# 变更记录

本文件按「日期 / 对象 / 原因 / 证据 / 回滚」记录每次会影响运行行为的改动。
只改文档、注释、测试的提交可以只写一行说明；改接口、配置流程、实体、存储结构必须写全五段。

## 0.3.4 — 2026-12-06（正式版）

- **对象**：`custom_components/zhongran_gas/config_flow.py`、`strings.json`、`translations/zh-Hans.json`、`manifest.json`、`CHANGELOG.md`。
- **原因**：修复 `v0.3.3` 静态审查发现的 3 个配置流边界问题，并按用户明确通知发布 `0.3.4` 正式版。
- **行为**：
  1. 将短信登录独立 `ClientSession` 改为 `_login_session_ctx()` 按次创建并及时关闭（仅在内存 `_cookie_jar` 保留 Cookie），并由 `_cleanup_stale_captchas()` 清理超 15 分钟的遗留验证码图片，防止中途取消弹窗时泄漏会话与文件。
  2. 为首次短信登录（`async_step_real_name`）与重认证真名确认（`async_step_reauth_real_name`）补齐与选项页一致的 `get_monthly_usage(now=dt_util.now())` 校验，避免真名填错导致阶梯归零；统一 `config.error` 与 `options.error` 的 `monthly_name_mismatch` 文案。
  3. 重认证（Token 与短信）成功后若配置项不在 `LOADED` 状态（例如 HA 启动首次刷新即失败），显式调用 `async_reload` 立即恢复可用。
- **证据**：`python -m py_compile`、`strings.json` 与 `translations/zh-Hans.json` 一致性校验、隐私正则扫描均通过；本地无 `aiohttp`/`ruff`，未在本地跑单测及 HA 真机回归。
- **回滚**：删除 Release/tag `v0.3.4`，HACS 切回 `v0.3.3`（提交 `1060851`）；配置 entry 和存储结构未变，不需要数据迁移。

## 0.3.3 — 2026-12-06（正式版）

- **对象**：`custom_components/zhongran_gas/`（`api.py`、`config_flow.py`、`const.py`、`strings.json`、`translations/zh-Hans.json`、`manifest.json`）、`README.md`、`docs/`、`CHANGELOG.md`、`tests/test_api_login.py`。
- **原因**：用户明确通知发布 `0.3.3` 正式版，并删除 `v0.3.2-beta.4` 等测试版。发布前发现 `main` 的 `v0.3.1` 跨年阶梯修复未合并进短信分支，已先合并，避免正式版漏掉该修复。
- **行为**：正式版包含短信登录后补全真名、选项页改真名校验、Token 重认证只强制新 accessToken、验证码图片清理、HTTP 401/403 触发重新认证；同时包含 `v0.3.1` 的按自然年查询月度用气、兼容 `2026-10` 月份格式的跨年阶梯修复。文档改为假数据示例并新增致谢。
- **证据**：合并后 17 项 API 单测、实际文件 `py_compile`、改动文件 Ruff、翻译 JSON 一致性、配置流冒烟测试全部通过。HA 真机已安装 `0.3.2-beta.4`：17 个实体、燃气卡片显示第二阶梯 426.0/27%、当前气价 3.95、余额 105.02；选项页显示完整户主真名。`0.3.3` 合并后的 `v0.3.1` 部分由 17 项单测覆盖；真实 HA 未再安装 `0.3.3` 复测。
- **回滚**：删除 Release/tag `v0.3.3`，HACS 切回 `v0.2.4`（提交 `098931c`）；配置 entry 和存储结构未变，不需要数据迁移。

## 未发布 — 2026-12-06（README 致谢）

- **对象**：`README.md`。
- **原因**：用户要求感谢参考的原项目。
- **行为**：新增「致谢」一节，感谢 `yahooor/zr-gas-ha` 提供短信登录链路与接口思路（MIT License）、`chjspp520/electricity-info-card` 提供卡片方案，并说明与原项目作者无隶属关系。
- **证据**：README 中两个 GitHub 链接均指向对应仓库；只改文档，不改代码或版本。
- **回滚**：`git revert` 本提交。

## 未发布 — 2026-12-06（README 上手引导重排）

- **对象**：`README.md`。
- **原因**：原 README 开头先列 16 个实体，安装和登录步骤靠后；短信登录第 5 步写成“如果是打码值才补真名”，容易让用户误以为不强制确认。
- **行为**：改为“5 分钟上手 → 安装 → 登录 → 常见问题 → 实体清单 → 卡片 → 进阶规则”的顺序；明确短信登录选完户号后一定会进入“确认户主真名”；新增“今年累计 0 / 阶梯第一档”“重新认证”“月度用气是上个月”“卡片显示 0”四个常见问题；实体清单和进阶计算规则保留。
- **证据**：README 中链接 `docs/获取私有凭据.md`、`docs/发布检查清单.md` 均存在；示例仍为假数据；未改代码、版本号、实体 ID 或发布状态。
- **回滚**：`git revert` 本提交。

## 未发布 — 2026-12-06（隐私清理）

- **对象**：`README.md`、`CHANGELOG.md`、`config_flow.py`、`strings.json`、`translations/zh-Hans.json`、`const.py`，新增 `docs/发布检查清单.md`。
- **原因**：准备正式版，公开材料不能出现用户真实姓名或所在地信息。原文档和界面文案把真实打码名当作示例，`const.py` 注释提到具体地区。
- **行为**：统一改为假数据 `*三`；地区改为“示例地区”；新增正式版发布前隐私与验证清单。**不改实体 ID、登录逻辑、配置结构或版本号。**
- **证据**：仓库当前树对真实姓名和地区关键词的扫描 0 命中（原词不写入仓库，检查方法见 `docs/发布检查清单.md`）；假数据示例保留 `张三`、`13800138000`、`1234567890`、示例 token；单测、编译、Ruff、翻译 JSON 和配置流冒烟测试均通过。
- **回滚**：`git revert` 本提交。注意：Git 历史、旧 tag 和旧 Release 仍可能保留清理前的字符串；彻底删除需要单独重写历史/重建 tag，未在本次执行。

## 0.3.2-beta.4 — 2026-12-06（测试版）

- **对象**：`config_flow.py`、`strings.json`、`translations/zh-Hans.json`、`manifest.json`，并包含提交 `bb24ff0` 的 README 实体名修正。
- **原因**：用户审查 beta.3 后指定修复第 3、2、4 项，并明确通知发布测试版。
- **行为**：选项页改真名增加月度用气空列表拦截；Token 重认证只强制新 accessToken，userId/mas 留空继承有效旧值；短信发送后及流程结束清理验证码。文档统一为实际实体 `sensor.gas_gas_info`。不改实体 ID、日用量或阶梯算法。
- **证据**：14 项 API 单测、`py_compile`、改动文件 Ruff、翻译一致性、配置流冒烟测试全部通过；新增覆盖验证码清理、Token 单字段更新、错误真名拒绝保存。真实 HA 流程待用户测试。
- **回滚**：删除 Release/tag `v0.3.2-beta.4`，HACS 退回 `v0.3.2-beta.3`；正式 Latest 保持 `v0.2.4`。

## 未发布 — 2026-12-06（三项配置流修复）

- **对象**：`custom_components/zhongran_gas/config_flow.py`、`strings.json`、`translations/zh-Hans.json`；README 同步说明。不改版本号、实体 ID、日用量或阶梯算法。
- **原因**：用户讨论后指定修复第 3、2、4 项：选项页改真名只验账户接口，仍可能保存一个让月度列表为空的错误真名；Token 重新认证强制重填 userId/mas 不方便；图形验证码写入 `/local` 后没有清理。
- **行为**：
  1. 选项页修改真名时，在 `get_cust_info()` 成功后继续调用 `get_monthly_usage()`；近 12 个月列表为空则报 `monthly_name_mismatch`，不保存新姓名、不改标题。
  2. Token 重新认证只强制填写新 `accessToken`；userId/mas 留空时从 data + options 合并后的有效旧配置继承，成功后清理 options 里的旧凭据。
  3. 短信发送成功后立即删除本手机号的 PNG/JPEG 验证码；重新获取和配置流结束时也清理，关闭独立登录会话。
- **证据**：14 项 API 离线单测通过；`py_compile` 通过；改动文件 `ruff check` 通过；两份翻译 JSON 解析且内容一致；配置流冒烟测试通过，新增覆盖「短信后验证码文件删除」「只填 accessToken 并继承 options 的 userId/mas」「月度列表为空时拒绝改真名」。全仓 Ruff 另有 `__init__.py` 未使用导入和 `sensor.py` 导入路径两个原有问题，本次未改。真实 HA 流程仍待用户测试。
- **回滚**：`git revert` 本提交；配置 entry 和存储结构均未改变，不需要数据迁移。

## 未发布 — 2026-12-06（文档修正）

- **对象**：`README.md`。
- **原因**：文档写 `sensor.gas_info`，但 `sensor.py` 里实体 ID 是 `sensor.gas_{description.key}`，`gas_info` 的 key 会生成 `sensor.gas_gas_info`；实际实体比文档多一个 `gas_`。
- **行为**：只改 README 的实体表、属性说明和卡片 YAML，统一为 `sensor.gas_gas_info`；**不改 `sensor.py`，不改实体 ID**。
- **证据**：`sensor.py` 的 `key="gas_info"` 与 `self.entity_id = f"sensor.gas_{description.key}"`；README 旧值 `sensor.gas_info` 已 0 命中。
- **回滚**：`git revert` 本提交。

## 0.3.2-beta.3 — 2026-12-06（测试版）

- **对象**：`custom_components/zhongran_gas/api.py`、`config_flow.py`、`manifest.json`、`strings.json`、`translations/zh-Hans.json`、`tests/test_api_login.py`。
- **原因**：重认证短信登录成功后仍沿用旧 `cust_name`；如果旧值是 `*三` 这种打码名，重新登录后月度用气/阶梯仍然错。另 `_post_form` / `_post_json` 把 HTTP 401/403 当成普通 `GasApiError`，coordinator 不会触发 HA 的“重新认证”，只会把实体打成不可用。
- **行为**：短信重认证成功后新增 `reauth_real_name` 步骤，必须填完整真名；`_finish_reauth` 写入 data、清掉 options 里的旧 `cust_name`、同步 entry 标题。HTTP 401/403 改为抛 `GasAuthError`，由 coordinator 触发 `ConfigEntryAuthFailed`，HA 会显示重新认证。
- **证据**：14 项离线单测（新增 HTTP 401 → `GasAuthError`）、`py_compile`、`ruff`、配置流桩测试（含重认证 → 真名表单、打码名拒绝、真名写入、标题同步）全部通过；真机待验证。
- **回滚**：删除 Release/tag `v0.3.2-beta.3`；正式版 Latest 保持 `v0.2.4`，或回退到 `v0.3.2-beta.2`。

## 0.3.2-beta.2 — 2026-12-06（测试版）

- **对象**：`custom_components/zhongran_gas/config_flow.py`、`manifest.json`、`strings.json`、`translations/zh-Hans.json`。
- **原因**：用户要求重新发布 0.3.2 测试版；`0.3.2-beta.1` 已于 2026-12-06 撤回。本版代码与 beta.1 相同，仅版本号和发布记录变化。
- **行为**：短信登录选择户号后必须补全户主真名（拒绝 `*` / `＊` 打码名）；用真名调用 `getCustInfo` 校验后建 entry；选项页可改已有 entry 的真名并同步标题；Token 导入同样拒绝打码名。
- **证据**：13 项离线单测、`py_compile`、`ruff`、配置流桩测试全部通过（短信→真名→建 entry、打码名拒绝、真名传入 `getCustInfo`、选项页改真名、Token 导入拒绝打码名）。真机短信登录后的月度用气/阶梯仍待验证。
- **回滚**：删除 Release/tag `v0.3.2-beta.2`；正式版 Latest 保持 `v0.2.4`。

## 0.3.2-beta.1 — 2026-12-05（测试版，2026-12-06 已撤回）

- **对象**：`custom_components/zhongran_gas/config_flow.py`、`manifest.json`、`strings.json`、`translations/zh-Hans.json`。
- **原因**：0.3.0 短信登录从 `getBindGasCustList` 取到的户主姓名可能是 `*三` 这种打码值，而月度用气接口的 `idNo` 需要完整真名；结果是月度列表为空、今年累计 0、阶梯错判第一档。0.3.1 的跨年查询修复已合并进 0.3.3，本版同时保留真名修复。
- **行为**：短信登录并选择户号后，新增「补全户主姓名」步骤；用户必须填完整真名（拒绝 `*` / `＊` 打码值），用真名调用 `getCustInfo` 校验后再建 entry。选项页也增加「户主真名」，已有 entry 可直接改；Token 导入同样拒绝打码名。
- **证据**：配置流桩测试覆盖「短信→真名→建 entry」「发现打码名→要求补全」「`*三` 被拒绝」「真名传入 getCustInfo」「选项页打码名被拒绝」「选项页改真名后标题同步」「Token 导入拒绝打码名」；13 项离线单测、`py_compile`、改动文件 `ruff` 全部通过。真机短信登录后的月度用气/阶梯待验证。
- **回滚/撤回**：2026-12-06 按用户要求删除 GitHub Release 与 tag；正式版 Latest 为 `v0.2.4`（提交 `098931c`）。代码提交 `d0815d8` 仍保留在分支 `fix/sms-full-name`，需要恢复时可用该提交重建标签。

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

# 中国燃气（中燃在线）Home Assistant 集成

把「中燃在线」小程序的燃气数据接进 Home Assistant —— 余额、阶梯气价、用气量、停气通知、缴费记录，全部是 HA 原生实体。

> 移植自一套已经稳定运行很久的 Node-RED 流程，三套不同签名全部实测跑通。

## 提供的实体

| 实体 | 说明 |
|---|---|
| `sensor.gas_balance` | 账户余额（云端实时，含当月缴费与用气） |
| `sensor.gas_arrears` | 欠费 |
| `sensor.gas_remaining` | 剩余气量（余额 ÷ 当前阶梯气价） |
| `sensor.gas_price` | 当前阶梯气价（按今年累计自动匹配档位） |
| `sensor.gas_tier_progress` | 距下一档还有多少方 |
| `sensor.gas_month_usage` | 最近一期抄表用气（**注意：是上个月，不是本月**） |
| `sensor.gas_ytd` | 今年累计用气 |
| `sensor.gas_usage_12m` | 近 12 个月用气 |
| `sensor.gas_meter_reading` | 燃气表读数（`device_class: gas`，可用于能源面板） |
| `sensor.gas_reading_age` | 读数滞后天数 |
| `sensor.gas_daily_usage` | 最近结算日用量（余额差值推算，**不需要硬件**；属性含归属日期和来源） |
| `sensor.gas_yesterday_usage` | 昨日用气量（严格值：仅单日真实余额差，08:00 前为未知） |
| `sensor.gas_payment` | 缴费（最近一笔 + 本月合计 + 明细） |
| `sensor.gas_stop_notice` | 停气通知 |
| `sensor.gas_gas_info` | 结构化实体，给 [`electricity-info-card`](https://github.com/chjspp520/electricity-info-card) 画燃气卡片用 |
| `binary_sensor.gas_sync_ok` | 同步状态 |

## 安装

### 方式一：HACS（推荐）

1. HACS → 集成 → 右上角 `⋮` → **自定义存储库**
2. 仓库地址：`https://github.com/oupengopu/ha-zhongran-gas`
3. 类别选 **Integration**
4. 搜索「中国燃气」→ 下载 → 重启 HA

### 方式二：手动

把 `custom_components/zhongran_gas` 整个目录拷到 HA 的 `/config/custom_components/` 下，重启 HA。

## 配置

**设置 → 设备与服务 → 添加集成 → 搜索「中国燃气」**

### 方式一：手机号 + 短信验证码（推荐）

1. 登录方式选「手机号 + 短信验证码」，填 11 位手机号
2. 点「点击查看图形验证码」，把图片里的字符填进输入框并提交
3. 手机收到短信后，填入短信验证码
4. 集成会自动列出这个账号已绑定的户号，选择要接入 HA 的那个
5. 如果返回的姓名是 `*三` 这种打码值，按提示补填户主完整真名；月度用气和阶梯档位要用真名才能取到

不需要抓包。登录成功后如果 accessToken 过期，HA 会弹出「重新认证」，按提示再收一次短信即可。图形验证码在短信发送成功后立即删除，登录流程结束时也会再清理，不会长期留在 `/local`。

> 短信登录只支持「中燃在线」在线端（mp）。缴费端（pay）的请求头/字段映射本集成没有适配；缴费端请用参考项目 [yahooor/zr-gas-ha](https://github.com/yahooor/zr-gas-ha)。

### 方式二：Token 导入（在线端抓包 / 旧配置）

需要填 5 个值，都用抓包工具从「中燃在线」在线端微信小程序里抄：

| 字段 | 从哪来 |
|---|---|
| `accessToken` | 请求头 `accessToken` |
| `userId` | 请求头 `userId` |
| `custCode` | 燃气户号（10 位数字） |
| `custName` | 户主姓名（全名） |
| `x-mas-app-info` | 请求头 `x-mas-app-info` 的**完整值** |

📖 **详细步骤见 [docs/获取私有凭据.md](docs/获取私有凭据.md)** —— 包含抓包工具选型、证书安装、5 个值分别从哪抄、常见问题。

> **抓包方法**：手机装 Surge / Loon / Quantumult X / Reqable / HttpCanary，打开「中燃在线」小程序，点进「燃气缴费」看到余额，然后在抓包历史里找 `findCustInfoByCustCodeAndCustName` 这条请求，看它的请求头。

## 调试短信登录

如果 HA 里的短信登录失败，可以先用独立探针确认是账号/接口问题还是 HA 配置问题：

```bash
python -m pip install aiohttp   # 本机第一次跑探针需要
python scripts/sms_login_probe.py --mobile 13800138000
```

探针会先下载图形验证码，再真实发送短信、登录并列出绑定户号；不会写任何配置文件。只想验证图形验证码下载、不发送短信时加 `--captcha-only`。

## 刷新频率

默认 **30 分钟**一次，可在集成选项里改（10 ~ 1440 分钟）。选项里修改户主真名时，会同时验证账户信息和近 12 个月月度用气；如果账户能查到但月度列表为空，会拒绝保存并提示核对真名，避免保存后阶梯归零。

- **余额**：云端是日更的，30 分钟够用
- **用气量**：云端只在**抄表日**（约每月 23 号）出，所以 `gas_month_usage` 平时一直是上个月的值 —— 这是服务端的限制，不是集成的问题
- **日用量**：云端每天约 08:00 结算前一天余额，集成据此反推。`gas_daily_usage` 是最近一次成功结算值（可能来自更早日期），`gas_yesterday_usage` 只在昨日有单日真实余额差时出值；08:00 前、云端未出账、停机跨天均摊或缴费冲正时，“昨日”保持未知，不用估算值充数
- **零用量**：08:00 到 12:00 余额一直没变，判定前一天为真实零用量（这时“昨日”显示 0，不会卡死，也不会把两天的量摊到一天）；12:00 后云端才补扣的，会回头修正当天的 0 值。跨多个账期余额都没变时不自动补零，继续等待
- **零用量是可修正的**：判定零用量后余额基准会前进到当前采样点，前一天的 0 不会被后续账期改写。云端当天更晚才补扣的，走「同账期补扣」回头修正当天的 0；如果迟一天才出账，那笔扣费会整体记到下一个账期，并标成 `estimated`（可能含上一账期延迟出账），「昨日」仍保持未知，不会把两天的量当成单日真值
- **同账期补扣**：08:05 结算完、09:00 又扣一笔（二次扣费或补扣）时，用“结算前余额 − 当前余额”重算整个账期，只累加差额会把一天的用量拆成两天
- **缴费冲正**：余额上升时按归属月/上一月/结算月匹配缴费，优先取“够用且金额最小”的一笔，都不够才按金额从小到大累加。用过的缴费单号会落盘，同一笔钱只冲正一次 —— 否则后续账期会拿往期大额缴费去冲小额上升，把用量放大多倍。若窗口里唯一的一笔缴费超过缺口的 3 倍（多半是在别的账期已经花掉了），直接判为不匹配、不写假用量，状态里会说明原因。缴费接口失败时保留基准，不会把“查不到”当成“没缴费”
- **数据降级**：气价、停气、月度用气、缴费任一接口失败都不再让整个集成 unavailable；月度用气会沿用上次缓存，失败原因见 `sensor.gas_gas_info` 的「数据状态」属性。气价缺失（接口返回 0 或没拿到）时不做除法，日用量留空并提示「气价未知」
- **脏数据容错**：存储里的月度用气和逐日用量会逐条校验（月份格式、日期、数值是否有限），不合法的单条丢弃或归一化，不会因为一条脏记录让整次刷新抛异常、整屏变 unavailable
- **历史记录**：升级前的旧日用量不整体平移日期，只标记为 `legacy`（日期口径可能偏移）；新记录从升级后开始按归属日期和来源区分

## 配合 electricity-info-card

把卡片配置成：

```yaml
type: custom:electricity-info-card
name: 我的燃气
multiclass:
  "1":
    utility_type: gas
    info: My
    entity: sensor.gas_gas_info
```

`sensor.gas_gas_info` 的属性就是那张卡片要的格式（`计费标准` / `monthlist` / `daylist` / `yearlist` / `日均消费` / `剩余天数` / `预付费` / `数据源` / `最后同步日期` / `本月用电` / `本年用电` / `当前档位`）。

⚠️ **不要在卡片里写 `tier1_max` / `tier1_price` / `period_*`** —— 一旦写了，卡片就不再读实体的「计费标准」，反而会显示成 `0-0m³` / `--元/m³`。

## 告警建议（用 HA 自动化）

```yaml
# 余额不足 5 元
alias: 燃气余额不足
trigger:
  - platform: numeric_state
    entity_id: sensor.gas_balance
    below: 5
action:
  - service: notify.xxx
    data:
      message: "⚠️ 燃气余额只剩 {{ states('sensor.gas_balance') }} 元"

# 有停气通知
alias: 燃气停气通知
trigger:
  - platform: state
    entity_id: sensor.gas_stop_notice
    from: "无"
action:
  - service: notify.xxx
    data:
      message: "🔥 燃气停气通知\n{{ state_attr('sensor.gas_stop_notice','详情') }}"
```

## 注意事项

- 这是**非官方**集成，用的是「中燃在线」小程序的私有接口，接口变了就要跟着改
- `accessToken` 会过期。短信登录的账号，HA 会在 token 失效时弹出「重新认证」，按提示收短信即可；Token 导入的账号可在「重新认证」中只填新的 accessToken，userId 和 x-mas-app-info 留空沿用原值，也可以到集成选项里更新（选项里留空的凭据保持不变，保存后自动重载）
- **不要高频请求** —— 服务端有防护，30 分钟一次已经很够了

## 发布与维护

正式版发布前的隐私、版本、验证和回滚检查见 [`docs/发布检查清单.md`](docs/发布检查清单.md)。发布权在用户：没有用户当次明确通知，不发布正式版，也不把测试版自动转为正式版。

## License

MIT

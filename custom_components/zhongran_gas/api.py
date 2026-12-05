"""中国燃气（中燃在线）接口客户端 —— 只依赖 aiohttp。

移植自 Node-RED 流程（已实测跑通），三套不同签名：
  ① 简单签名:  md5(custCode + SALT + timeStamp)
  ② 参数签名:  md5(按key排序拼接 + "&key=" + SIGN_KEY).upper()
  ③ params 加密其实就是 Base64（不是 AES）
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import random
import time
from datetime import datetime, timedelta
from typing import Any

import aiohttp

from .const import (
    APP_KEY,
    ENVIR,
    LOGIN_REFERER,
    LOGIN_UA,
    SALT,
    SIGN_KEY,
    UA,
    URL_BIND_CUSTOMERS,
    URL_CAPTCHA,
    URL_CHECK_TOKEN,
    URL_CUST_INFO,
    URL_INIT,
    URL_LOGIN_SMS,
    URL_METHOD_ENCRYPT,
    URL_PAYMENT_LOG,
    URL_PRICE_INFO,
    URL_SEND_SMS,
    URL_STOP_GAS,
    X_MAS_SID_PREFIX,
)

_LOGGER = logging.getLogger(__name__)


class GasApiError(Exception):
    """接口异常。"""


class GasAuthError(GasApiError):
    """凭据失效（token 过期、未登录、HTTP 401/403）。"""


class GasSmsError(GasApiError):
    """图形验证码或短信验证码流程异常。"""


def _is_empty_payload(data: Any) -> bool:
    """判断“没有记录”的各种空外壳。

    停气接口用 {"list": []} / {"total": 0} / [{}] 表示无记录时，
    单纯用真值判断会把它当成“有停气”，进而误触发告警自动化。
    """
    if not data:
        return True
    if isinstance(data, list):
        return all(_is_empty_payload(x) for x in data)
    if isinstance(data, dict):
        if not any(v for v in data.values()):
            return True
        # “列表 + 计数”的空外壳：列表存在且为空、计数也没有正值
        for key in ("list", "rows", "records", "data"):
            value = data.get(key)
            if isinstance(value, list) and not value:
                if not any(data.get(k) for k in ("total", "count")):
                    return True
            elif isinstance(value, dict) and _is_empty_payload(value):
                return True
    return False


def _normalize_month(value: Any) -> str | None:
    """把 202610 / 2026-10 / 2026/10/24 统一成 YYYYMM。

    服务端不同入口/版本对 recordMonth 的格式不完全一致；只认前 6 位数字
    会把 2026-10 这类值整行丢掉，导致今年累计和阶梯档位归零。
    """
    text = str(value or "").strip()
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) < 6:
        return None
    month = digits[:6]
    year = int(month[:4])
    month_num = int(month[4:6])
    if not 2000 <= year <= 2100 or not 1 <= month_num <= 12:
        return None
    return month


class ZhongranGasApi:
    """一个用户的接口封装。"""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        access_token: str = "",
        user_id: str = "",
        cust_code: str = "",
        cust_name: str = "",
        mas: str = "",
    ) -> None:
        self._session = session
        self.access_token = access_token
        self.user_id = user_id
        self.cust_code = cust_code
        self.cust_name = cust_name
        self.mas = mas
        # 登录三步（验证码 → 发短信 → 登录）需要真实的 CookieJar；
        # HA 的共享 session 用 DummyCookieJar，会丢 cookie，所以单独开一个。
        self._login_session: aiohttp.ClientSession | None = None

    # ── 登录会话 ────────────────────────────────────────────
    def set_login_session(self, session: aiohttp.ClientSession) -> None:
        """注入独立登录会话（由调用方负责关闭）。"""
        self._login_session = session

    def _get_login_session(self) -> aiohttp.ClientSession:
        if self._login_session is not None and not self._login_session.closed:
            return self._login_session
        return self._session

    async def close_login_session(self) -> None:
        """关闭独立登录会话；共享 session 不会被关闭。"""
        if self._login_session is not None and not self._login_session.closed:
            await self._login_session.close()
        self._login_session = None

    # ── 内部工具 ────────────────────────────────────────────
    def _headers(self, form: bool = True) -> dict[str, str]:
        h = {
            "Accept": "*/*",
            "Origin": "https://zrds.95007.com",
            "Referer": "https://zrds.95007.com/controller/phone/uni/index.html",
            "User-Agent": UA,
            "accessFrom": "h5",
        }
        if self.access_token:
            h["accessToken"] = self.access_token
        if self.user_id:
            h["userId"] = self.user_id
        if self.mas:
            h["x-mas-app-info"] = self.mas
        if form:
            h["Content-Type"] = "application/x-www-form-urlencoded"
        return h

    @staticmethod
    def _ts() -> str:
        return str(int(time.time() * 1000))

    def _simple_sign(self, seed: str, ts: str) -> str:
        return hashlib.md5(f"{seed}{SALT}{ts}".encode()).hexdigest()

    async def _post_form(
        self,
        url: str,
        data: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        request_headers = self._headers()
        if headers:
            request_headers.update(headers)
        try:
            async with self._session.post(
                url,
                data=data,
                headers=request_headers,
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                status = resp.status
                text = await resp.text()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise GasApiError(f"网络错误: {err}") from err

        if status in (401, 403):
            # 明确是凭据失效/未登录，交给 coordinator 触发 HA 重新认证
            raise GasAuthError(f"HTTP {status}: {text[:200]}")
        if status >= 400:
            # 网关错误页通常是 HTML，直接解析只会得到“返回不是 JSON”，
            # 真正的状态码信息就丢了，排查时看不出是 502 还是 401
            raise GasApiError(f"HTTP {status}: {text[:200]}")

        try:
            j = json.loads(text)
        except (ValueError, TypeError) as err:
            raise GasApiError(f"返回不是 JSON: {text[:200]}") from err

        # 统一把“认证失败/token 失效”翻译成 GasAuthError，让协调器能触发
        # HA 的重新认证，而不是简单地把所有实体打成 unavailable。
        message = str(j.get("message") or j.get("msg") or "")
        if str(j.get("status")) == "255":
            raise GasAuthError(f"认证失败: {message or 'token 失效'}")
        if message and "token" in message.lower() and "有效" not in message:
            raise GasAuthError(f"认证失败: {message}")
        if "登录" in message and "成功" not in message:
            raise GasAuthError(f"认证失败: {message}")
        return j

    async def _post_login_form(
        self, url: str, data: dict[str, Any]
    ) -> dict[str, Any]:
        """登录接口专用：微信小程序 Referer + 独立 CookieJar。"""
        session = self._get_login_session()
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "User-Agent": LOGIN_UA,
            "Referer": LOGIN_REFERER,
            "platform": "mp-weixin",
        }
        try:
            async with session.post(
                url,
                data=data,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                status = resp.status
                text = await resp.text()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise GasApiError(f"网络错误: {err}") from err
        if status >= 400:
            raise GasApiError(f"HTTP {status}: {text[:200]}")
        try:
            return json.loads(text)
        except (ValueError, TypeError) as err:
            raise GasApiError(f"返回不是 JSON: {text[:200]}") from err

    async def _post_json(
        self, url: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        headers = self._headers(form=False)
        headers["Content-Type"] = "application/json"
        try:
            async with self._session.post(
                url,
                json=payload,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                status = resp.status
                text = await resp.text()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise GasApiError(f"网络错误: {err}") from err
        if status in (401, 403):
            raise GasAuthError(f"HTTP {status}: {text[:200]}")
        if status >= 400:
            raise GasApiError(f"HTTP {status}: {text[:200]}")
        try:
            return json.loads(text)
        except (ValueError, TypeError) as err:
            raise GasApiError(f"返回不是 JSON: {text[:200]}") from err

    # ── 手机号 + 短信登录 ────────────────────────────────────
    def get_captcha_url(self, mobile: str) -> str:
        """图形验证码地址；同一登录会话内必须保持一致。"""
        return f"{URL_CAPTCHA}?flag={mobile}&tn={self._ts()}"

    async def fetch_captcha_image(self, mobile: str) -> bytes:
        """下载图形验证码图片（PNG/JPEG 都可能）。"""
        url = self.get_captcha_url(mobile)
        headers = {
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "User-Agent": LOGIN_UA,
            "Referer": LOGIN_REFERER,
            "platform": "mp-weixin",
        }
        session = self._get_login_session()
        try:
            async with session.get(
                url,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                status = resp.status
                content_type = resp.headers.get("Content-Type", "")
                body = await resp.read()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise GasSmsError(f"获取图形验证码失败: {err}") from err
        if status >= 400:
            raise GasSmsError(f"获取图形验证码失败: HTTP {status}")
        if not body or "image" not in content_type.lower():
            raise GasSmsError("获取图形验证码失败: 返回不是图片")
        return body

    async def send_sms_code(self, mobile: str, captcha: str) -> dict[str, Any]:
        """提交图形验证码，触发短信发送。"""
        j = await self._post_login_form(
            URL_SEND_SMS,
            {
                "codeKey": mobile,
                "codeKeyValue": captcha,
                "mobile": mobile,
            },
        )
        status = str(j.get("status"))
        message = str(j.get("message") or j.get("msg") or "")
        if status == "2":
            raise GasSmsError("图形验证码已过期，请重新获取")
        if status not in ("0", "1") and "成功" not in message:
            raise GasSmsError(message or "短信发送失败")
        return j

    async def login_with_sms(self, mobile: str, sms_code: str) -> dict[str, Any]:
        """短信验证码登录，成功后写入 access_token / userId / mas。"""
        j = await self._post_login_form(
            URL_LOGIN_SMS,
            {
                "mobile": mobile,
                "code": sms_code,
                "channelType": "6",
                "openId": "",
                "unionId": "",
            },
        )
        status = str(j.get("status"))
        message = str(j.get("message") or j.get("msg") or "")
        if status == "2":
            raise GasAuthError("短信验证码已过期，请重新获取")
        if status == "-1":
            raise GasAuthError(message or "短信验证码不正确")
        if status not in ("0", "1") and "成功" not in message:
            raise GasAuthError(message or "登录失败")

        data = j.get("data") if isinstance(j.get("data"), dict) else {}
        user_info = data.get("data") if isinstance(data.get("data"), dict) else data
        mas_token = (
            data.get("masToken")
            or user_info.get("masToken")
            or j.get("masToken")
        )
        sid = data.get("sid") or user_info.get("sid") or j.get("sid")
        user_id = (
            user_info.get("id")
            or data.get("id")
            or j.get("id")
        )
        if not mas_token:
            raise GasAuthError(message or "登录失败：没有返回 masToken")
        if not user_id:
            raise GasAuthError("登录成功但缺少 userId，无法查询户号")

        self.access_token = str(mas_token)
        self.user_id = str(user_id)
        if sid:
            sid_text = str(sid)
            self.mas = (
                sid_text
                if sid_text.startswith(X_MAS_SID_PREFIX)
                else f"{X_MAS_SID_PREFIX}{sid_text}"
            )
        else:
            self.mas = ""
        return j

    async def get_bind_customers(self) -> list[dict[str, str]]:
        """查询当前账号已绑定的燃气户号。"""
        if not self.user_id:
            raise GasAuthError("缺少 userId，请先登录")
        ts = self._ts()
        j = await self._post_form(
            URL_BIND_CUSTOMERS,
            {
                "userId": self.user_id,
                "state": "1",
                "timeStamp": ts,
                "signature": self._simple_sign(self.user_id, ts),
            },
            headers={"userId": self.user_id},
        )
        raw = j.get("data")
        if raw is None:
            if str(j.get("status")) not in ("0", "1", "200"):
                raise GasApiError(f"户号查询失败: {j.get('message')}")
            return []
        if isinstance(raw, dict):
            raw = [raw]
        if not isinstance(raw, list):
            raise GasApiError(f"户号查询失败: {j.get('message')}")
        customers: list[dict[str, str]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            code = item.get("custCode") or item.get("custCodeNew")
            name = item.get("custName") or ""
            if code:
                customers.append(
                    {"cust_code": str(code), "cust_name": str(name)}
                )
        return customers

    async def init_request(self, user_id: str | None = None) -> bool:
        """发一次小程序埋点初始化请求（对齐参考实现，失败可忽略）。"""
        data = {
            "appUseType": "0",
            "clickType": "10",
            "eventType": "1",
            "channelType": "6",
            "userId": user_id or self.user_id,
        }
        try:
            result = await self._post_form(URL_INIT, data)
        except GasApiError as err:
            _LOGGER.debug("初始化埋点失败（忽略）: %s", err)
            return False
        return str(result.get("status")) in ("0", "1")

    async def check_token(self) -> dict[str, Any]:
        """校验当前 mas token 是否仍然有效。"""
        j = await self._post_json(URL_CHECK_TOKEN, {})
        message = str(j.get("message") or j.get("msg") or "")
        if str(j.get("status")) == "255":
            raise GasAuthError(message or "token 已失效")
        if "无效" in message or "失效" in message:
            raise GasAuthError(message)
        if "有效" in message:
            return j
        if str(j.get("status")) in ("0", "1", "200"):
            return j
        raise GasAuthError(message or "token 已失效")

    # ── ① 账户信息 ───────────────────────────────────────────
    async def get_cust_info(self) -> dict[str, Any]:
        ts = self._ts()
        data = {
            "custCode": self.cust_code,
            "custName": self.cust_name,
            "timeStamp": ts,
            "signature": self._simple_sign(self.cust_code, ts),
        }
        j = await self._post_form(URL_CUST_INFO, data)
        if str(j.get("status")) != "1" or not isinstance(j.get("data"), dict):
            raise GasApiError(f"账户查询失败: {j.get('message')}")
        d = j["data"]
        balance = d.get("newCountMoney")
        if balance in (None, ""):
            balance = d.get("countMoney") or d.get("balance")
        return {
            "balance": balance,
            "owe": d.get("oweMoney") or "0",
            "reading": d.get("lastRecord"),
            "reading_time": d.get("lastRecordTime"),
            "meter_no": d.get("meterNo"),
            "cust_code": d.get("custCode", self.cust_code),
        }

    # ── ② 阶梯气价 ───────────────────────────────────────────
    async def get_price_info(self) -> dict[str, Any]:
        ts = self._ts()
        data = {
            "custCode": self.cust_code,
            "timeStamp": ts,
            "signature": self._simple_sign(self.cust_code, ts),
        }
        try:
            j = await self._post_form(URL_PRICE_INFO, data)
        except GasApiError as err:
            _LOGGER.warning("阶梯气价查询失败，用默认值: %s", err)
            return {"price": None, "tiers": []}

        tiers: list[dict[str, Any]] = []
        price = None
        if str(j.get("status")) == "1" and isinstance(j.get("data"), list) and j["data"]:
            for x in j["data"]:
                try:
                    tiers.append(
                        {
                            "from": int(float(x.get("fromCal", 0))),
                            "to": int(float(x.get("endCal", 999999))),
                            "price": float(x.get("gasPrice", 0)),
                        }
                    )
                except (TypeError, ValueError):
                    continue
            # 不依赖服务端顺序：统一按起始气量升序，下游按顺序匹配档位
            tiers.sort(key=lambda t: t["from"])
            if tiers:
                price = tiers[0]["price"]
        return {"price": price, "tiers": tiers}

    # ── ③ 月度用气（methodEncrypt.do）────────────────────────
    async def _query_monthly_range(
        self, start_m: str, end_m: str
    ) -> list[dict[str, Any]]:
        """查询一个不超过 12 个月的区间。

        服务端对跨年超过 1 年的整段查询会静默返回 status=2；拆成自然年
        分别查询可以避开这个限制。
        """
        params = {
            "appKey": APP_KEY,
            "custCode": self.cust_code,
            "endTime": end_m,
            "envir": ENVIR,
            "idNo": self.cust_name,
            "nonce": str(random.random()).split(".")[-1] or "123456",
            "startTime": start_m,
            "timeStamp": int(time.time() * 1000),
        }

        # 按 key 排序拼 query 算签名
        keys = sorted(params)
        query = "&".join(f"{k}={params[k]}" for k in keys)
        sign = hashlib.md5(f"{query}&key={SIGN_KEY}".encode()).hexdigest().upper()

        signed = {k: params[k] for k in keys}
        signed["sign"] = sign

        payload = base64.b64encode(
            json.dumps(signed, ensure_ascii=False).encode("utf-8")
        ).decode()

        body = {
            "method": "getcustomerMoneyListForMpOl",
            "params": payload,
        }

        j = await self._post_form(URL_METHOD_ENCRYPT, body)
        if str(j.get("status")) != "1":
            raise GasApiError(f"月度用气查询失败: {j.get('message')}")

        data = j.get("data") or {}
        lst = data.get("payGasCheckList") or []
        rows: list[dict[str, Any]] = []
        for x in lst:
            if not isinstance(x, dict):
                continue
            month = _normalize_month(x.get("recordMonth"))
            if month is None:
                _LOGGER.warning("忽略非法抄表月份: %r", x.get("recordMonth"))
                continue
            try:
                rows.append(
                    {
                        "month": month,
                        "prev": float(x.get("lastRecord", 0)),
                        "cur": float(x.get("curRecord", 0)),
                        "qty": float(x.get("curQty", 0)),
                        "read_date": str(x.get("timeCurRecord") or ""),
                    }
                )
            except (TypeError, ValueError):
                continue
        return rows

    async def get_monthly_usage(
        self, months: int = 12, now: datetime | None = None
    ) -> list[dict[str, Any]]:
        # 用调用方传入的时间（HA 配置时区），避免容器是 UTC 时
        # 月初/跨日的查询窗口整体偏移
        now = now or datetime.now()
        current_year = now.year
        current_end = now.strftime("%Y%m")
        collected: list[dict[str, Any]] = []
        current_error: GasApiError | None = None

        # 当前年 + 上一年分别查询；不再发 13 个月以上的整段请求。
        for year in (current_year, current_year - 1):
            start_m = f"{year}01"
            end_m = current_end if year == current_year else f"{year}12"
            try:
                year_rows = await self._query_monthly_range(start_m, end_m)
            except GasApiError as err:
                if year == current_year:
                    current_error = err
                else:
                    # 上一年失败只影响“近 12 个月”，不能拖累今年的 ytd/档位
                    _LOGGER.warning("上一年度月度用气查询失败: %s", err)
                continue
            collected.extend(year_rows)

        # 当前年查询失败且没有拿到任何今年记录时，必须上抛：
        # 否则 coordinator 会把 ytd 当成 0，错误地显示第一档 3.29。
        if current_error is not None and not any(
            r["month"].startswith(str(current_year)) for r in collected
        ):
            raise current_error

        # 同一月份若被两个年度区间重复返回，只保留一条
        by_month: dict[str, dict[str, Any]] = {}
        for row in collected:
            by_month.setdefault(row["month"], row)

        rows = sorted(by_month.values(), key=lambda r: r["month"], reverse=True)
        # 只保留最近 N 个月，避免“近 12 个月”把上一年整年也算进去
        limit = max(1, int(months))
        return rows[:limit]

    # ── ④ 停气通知 ───────────────────────────────────────────
    async def get_stop_gas(self) -> dict[str, Any]:
        ts = self._ts()
        data = {
            "custCode": self.cust_code,
            "timeStamp": ts,
            "signature": self._simple_sign(self.cust_code, ts),
        }
        try:
            j = await self._post_form(URL_STOP_GAS, data)
        except GasApiError as err:
            _LOGGER.warning("停气查询失败: %s", err)
            return {"has_stop": False, "detail": "查询失败"}

        if str(j.get("status")) != "1":
            return {"has_stop": False, "detail": j.get("message") or "无"}
        data = j.get("data")
        if _is_empty_payload(data):
            # {"list": []} / {"total": 0} / [{}] 这类“空外壳”代表没有停气，
            # 按真值判断会误报，进而误触发用户告警自动化
            return {"has_stop": False, "detail": j.get("message") or "无"}
        return {
            "has_stop": True,
            "detail": json.dumps(data, ensure_ascii=False)[:900],
        }

    # ── ⑤ 缴费明细 ───────────────────────────────────────────
    async def get_payments(
        self, days: int = 181, now: datetime | None = None
    ) -> list[dict[str, Any]]:
        now = now or datetime.now()
        end = now.strftime("%Y%m%d")
        start = (now - timedelta(days=days)).strftime("%Y%m%d")
        ts = self._ts()
        data = {
            "custCode": self.cust_code,
            "startTime": start,
            "endTime": end,
            "timeStamp": ts,
            "signature": self._simple_sign(self.cust_code, ts),
        }
        # 缴费失败必须让调用方知道：否则会被当成“没有缴费”，
        # 进而把余额上升误判为异常并重置余额基准，永久丢掉当天用量
        j = await self._post_form(URL_PAYMENT_LOG, data)
        if str(j.get("status")) != "1":
            raise GasApiError(f"缴费记录查询失败: {j.get('message')}")

        rows: list[dict[str, Any]] = []
        if isinstance(j.get("data"), list):
            for x in j["data"]:
                try:
                    month_raw = str(x.get("recordmonth") or "")
                    # 归一化成 YYYYMM（兼容 2026-11 之类格式），
                    # 供 coordinator 与当月比较做缴费冲正
                    digits = "".join(c for c in month_raw if c.isdigit())
                    month = digits[:6] if len(digits) >= 6 else month_raw
                    rows.append(
                        {
                            "month": month,
                            "amount": float(x.get("amount") or 0),
                            "paymentno": str(x.get("paymentno") or ""),
                        }
                    )
                except (TypeError, ValueError):
                    continue
        # 稳定排序：保证最近月份在前；同月内保持服务端原顺序
        # （接口没有缴费日字段，同月多笔无法进一步区分先后）
        rows.sort(key=lambda r: r["month"], reverse=True)
        return rows

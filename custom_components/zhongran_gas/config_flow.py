"""配置流程：手机号 + 短信验证码登录，或 Token 导入。

短信登录链路（在线端小程序）：
  图形验证码 → sendsms3.do 发短信 → xcxMobileUserLogin 登录
  → getBindGasCustList 发现户号 → 用户号做一次 getCustInfo 校验 → 建 entry

Token 导入保留给在线端抓包和旧配置：缴费端（pay）的请求头/字段映射
本集成没有适配，缴费端请用参考项目 yahooor/zr-gas-ha。
"""
from __future__ import annotations

from contextlib import asynccontextmanager
import hashlib
import logging
import re
import time
from pathlib import Path
from typing import Any, AsyncIterator

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .api import GasApiError, GasAuthError, GasSmsError, ZhongranGasApi
from .const import (
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

_MOBILE_RE = re.compile(r"^1[3-9]\d{9}$")
_CAPTCHA_DIR = "zhongran_gas_captcha"


def _normalize_mobile(value: Any) -> str:
    return re.sub(r"[\s-]", "", str(value or ""))


def _valid_mobile(value: str) -> bool:
    return bool(_MOBILE_RE.fullmatch(value))


def _valid_full_name(value: str) -> bool:
    """户主真名至少 2 个字，且不能是 *三 这种打码值。"""
    return len(value) >= 2 and "*" not in value and "＊" not in value


def _cleanup_stale_captchas(directory: Path, max_age_seconds: int = 900) -> None:
    """清理超过一定时间的遗留验证码图，避免中途取消流程后长期残留。"""
    if not directory.is_dir():
        return
    cutoff = time.time() - max_age_seconds
    for entry in directory.iterdir():
        if entry.suffix not in (".png", ".jpg"):
            continue
        try:
            if entry.stat().st_mtime < cutoff:
                entry.unlink(missing_ok=True)
        except OSError:
            continue


async def _validate_cust_info_and_monthly(
    api: ZhongranGasApi, *, check_monthly: bool
) -> str | None:
    """校验账户信息；需要时同步校验月度用气（避免真名错误导致阶梯归零）。"""
    try:
        await api.get_cust_info()
        if check_monthly:
            rows = await api.get_monthly_usage(now=dt_util.now())
            if not rows:
                _LOGGER.warning("户主姓名未查到近 12 个月月度用气，拒绝保存")
                return "monthly_name_mismatch"
    except GasAuthError as err:
        _LOGGER.warning("凭据校验失败（凭据）: %s", err)
        return "invalid_auth"
    except GasApiError as err:
        _LOGGER.warning("凭据校验失败（连接）: %s", err)
        return "cannot_connect"
    return None


STEP_TOKEN_SCHEMA = vol.Schema(
    {
        vol.Required("access_token"): str,
        vol.Required("user_id"): str,
        vol.Required("cust_code"): str,
        vol.Required("cust_name"): str,
        vol.Required("mas"): str,
        vol.Optional("scan_interval", default=DEFAULT_SCAN_INTERVAL): vol.All(
            int, vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL)
        ),
    }
)

STEP_CAPTCHA_SCHEMA = vol.Schema({vol.Required("captcha"): str})
STEP_SMS_SCHEMA = vol.Schema({vol.Required("sms_code"): str})


class ZhongranGasConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """首次添加：短信登录 / Token 导入。"""

    VERSION = 1

    def __init__(self) -> None:
        self._api: ZhongranGasApi | None = None
        self._cookie_jar: aiohttp.CookieJar | None = None
        self._mobile = ""
        self._customers: list[dict[str, str]] = []
        self._chosen_customer: dict[str, str] | None = None
        self._reauth_entry: config_entries.ConfigEntry | None = None

    # ── 首次添加 ────────────────────────────────────────────
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            method = str(user_input.get("auth_method") or "sms")
            if method == "token":
                await self._close_login_api()
                return await self.async_step_token()

            mobile = _normalize_mobile(user_input.get("mobile"))
            if not _valid_mobile(mobile):
                errors["base"] = "invalid_mobile"
            else:
                self._mobile = mobile
                await self._ensure_login_api()
                return await self.async_step_captcha()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        "auth_method", default="sms"
                    ): vol.In(
                        {
                            "sms": "手机号 + 短信验证码",
                            "token": "Token 导入",
                        }
                    ),
                    vol.Optional("mobile", default=self._mobile): str,
                }
            ),
            errors=errors,
            description_placeholders={
                "howto": (
                    "推荐用手机号 + 短信验证码（在线端）。"
                    "Token 导入用于在线端抓包或旧配置；缴费端（pay）本集成未适配。"
                )
            },
        )

    async def async_step_token(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            name = str(user_input["cust_name"] or "").strip()
            if not _valid_full_name(name):
                errors["base"] = "invalid_cust_name"
            else:
                await self.async_set_unique_id(user_input["cust_code"])
                self._abort_if_unique_id_configured()

                api = ZhongranGasApi(
                    async_get_clientsession(self.hass),
                    access_token=user_input["access_token"],
                    user_id=user_input["user_id"],
                    cust_code=user_input["cust_code"],
                    cust_name=name,
                    mas=user_input["mas"],
                )
                try:
                    await api.get_cust_info()
                except GasAuthError as err:
                    _LOGGER.warning("Token 验证失败（凭据）: %s", err)
                    errors["base"] = "invalid_auth"
                except GasApiError as err:
                    _LOGGER.warning("Token 验证失败（连接）: %s", err)
                    errors["base"] = "cannot_connect"
                else:
                    title = f"燃气 {name}"
                    data = {**user_input, "cust_name": name, "auth_method": "token"}
                    return self.async_create_entry(title=title, data=data)

        return self.async_show_form(
            step_id="token",
            data_schema=STEP_TOKEN_SCHEMA,
            errors=errors,
            description_placeholders={
                "howto": "用抓包工具从「中燃在线」小程序抄这几个值"
            },
        )

    # ── 短信登录：图形验证码 ────────────────────────────────
    async def async_step_captcha(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        if self._api is None or not self._mobile:
            return await self.async_step_user()

        errors: dict[str, str] = {}
        if user_input is not None:
            captcha = str(user_input.get("captcha") or "").strip()
            if len(captcha) < 4 or not captcha.isalnum():
                errors["base"] = "invalid_captcha"
            else:
                try:
                    async with self._login_session_ctx():
                        await self._api.send_sms_code(self._mobile, captcha)
                except GasSmsError as err:
                    _LOGGER.warning("发送短信验证码失败: %s", err)
                    errors["base"] = "sms_send_failed"
                except GasApiError as err:
                    _LOGGER.warning("发送短信验证码异常: %s", err)
                    errors["base"] = "cannot_connect"
                else:
                    # 图形验证码已被短信发送接口消费，不再需要公开访问。
                    await self._cleanup_captcha()
                    return await self.async_step_sms_code()

        placeholders = await self._captcha_placeholders()
        return self.async_show_form(
            step_id="captcha",
            data_schema=STEP_CAPTCHA_SCHEMA,
            errors=errors,
            description_placeholders=placeholders,
        )

    async def _captcha_placeholders(self) -> dict[str, str]:
        """把验证码图片落到 /local，避免用户浏览器和 HA 容器拿不到同一 cookie。"""
        assert self._api is not None
        # 重试前删掉上一张图，避免失败后留下长期可访问的 /local 文件。
        await self._cleanup_captcha()
        try:
            async with self._login_session_ctx():
                image = await self._api.fetch_captcha_image(self._mobile)
        except GasSmsError as err:
            _LOGGER.warning("图形验证码下载失败: %s", err)
            # 不能把 authCode.do 直接给浏览器：那会新建一个会话，
            # 图片看到的是新验证码，提交时用的却是 HA 会话里的旧验证码。
            return {
                "link_left": "",
                "link_right": "",
                "mobile": self._mobile,
                "captcha_note": "图片获取失败，请直接点“提交”重试；如果一直失败，检查 HA 到 zrds.95007.com 的网络。",
            }

        directory = Path(self.hass.config.path("www", _CAPTCHA_DIR))
        try:
            await self.hass.async_add_executor_job(
                lambda: directory.mkdir(parents=True, exist_ok=True)
            )
            # 文件名只用手机号的哈希，不在 URL 里暴露明文号码
            # 服务端有时返回 PNG、有时 JPEG，按文件头选扩展名，避免 /local 的 MIME 错
            suffix = ".png" if image.startswith(b"\x89PNG") else ".jpg"
            name = hashlib.sha256(self._mobile.encode()).hexdigest()[:16] + suffix
            path = directory / name
            await self.hass.async_add_executor_job(path.write_bytes, image)
        except OSError as err:
            _LOGGER.warning("图形验证码保存失败: %s", err)
            return {
                "link_left": "",
                "link_right": "",
                "mobile": self._mobile,
                "captcha_note": "验证码图片保存失败，请检查 HA 的 www 目录权限；也可以直接提交一次重新获取。",
            }
        url = f"/local/{_CAPTCHA_DIR}/{name}?v={int(time.time())}"
        return {
            "link_left": f'<a href="{url}" target="_blank">',
            "link_right": "</a>",
            "mobile": self._mobile,
            "captcha_note": "看不清可以提交一次，系统会换一张新图",
        }

    async def _cleanup_captcha(self) -> None:
        """删除本手机号在 /local 下的验证码图，避免图片永久公开残留。"""
        if not self._mobile:
            return
        directory = Path(self.hass.config.path("www", _CAPTCHA_DIR))
        stem = hashlib.sha256(self._mobile.encode()).hexdigest()[:16]
        for suffix in (".png", ".jpg"):
            path = directory / f"{stem}{suffix}"
            try:
                await self.hass.async_add_executor_job(
                    lambda path=path: path.unlink(missing_ok=True)
                )
            except OSError as err:
                # 清理失败不应阻断登录；记录路径但不记录手机号或验证码。
                _LOGGER.warning("图形验证码清理失败 %s: %s", path, err)
        # 顺手清理超过 15 分钟的遗留验证码图（如用户中途关闭弹窗取消流程）
        await self.hass.async_add_executor_job(
            _cleanup_stale_captchas, directory
        )

    # ── 短信登录：短信验证码 ────────────────────────────────
    async def async_step_sms_code(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        if self._api is None or not self._mobile:
            return await self.async_step_user()

        errors: dict[str, str] = {}
        if user_input is not None:
            code = str(user_input.get("sms_code") or "").strip()
            if not (4 <= len(code) <= 8 and code.isdigit()):
                errors["base"] = "invalid_sms_code"
            else:
                try:
                    async with self._login_session_ctx():
                        await self._api.login_with_sms(self._mobile, code)
                except GasAuthError as err:
                    _LOGGER.warning("短信登录失败: %s", err)
                    errors["base"] = "invalid_sms_code"
                except GasApiError as err:
                    _LOGGER.warning("短信登录异常: %s", err)
                    errors["base"] = "cannot_connect"
                else:
                    if self._reauth_entry is not None:
                        if not await self._reauth_account_ok():
                            errors["base"] = "account_mismatch"
                        else:
                            # 重新登录后也补一次真名：旧 entry 可能存的是 *三
                            return await self.async_step_reauth_real_name()
                    else:
                        return await self.async_step_select_customer()

        return self.async_show_form(
            step_id="sms_code",
            data_schema=STEP_SMS_SCHEMA,
            errors=errors,
            description_placeholders={"mobile": self._mobile},
        )

    # ── 短信登录：选择户号 ──────────────────────────────────
    async def async_step_select_customer(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        if self._api is None:
            return await self.async_step_user()

        errors: dict[str, str] = {}
        if not self._customers:
            # 对齐小程序真实行为：先发一次埋点初始化，失败不影响户号查询
            await self._api.init_request()
            try:
                self._customers = await self._api.get_bind_customers()
            except GasAuthError as err:
                _LOGGER.warning("查询绑定户号失败（凭据）: %s", err)
                errors["base"] = "invalid_auth"
            except GasApiError as err:
                _LOGGER.warning("查询绑定户号失败（连接）: %s", err)
                errors["base"] = "cannot_connect"
            if not errors and not self._customers:
                errors["base"] = "no_accounts"

        chosen: dict[str, str] | None = None
        if self._customers and len(self._customers) == 1:
            chosen = self._customers[0]
        elif self._customers and user_input is not None:
            code = str(user_input.get("customer") or "")
            chosen = next(
                (
                    item
                    for item in self._customers
                    if item["cust_code"] == code
                ),
                None,
            )
            if chosen is None:
                errors["base"] = "invalid_customer"

        if chosen is not None:
            await self.async_set_unique_id(chosen["cust_code"])
            self._abort_if_unique_id_configured()
            self._chosen_customer = dict(chosen)
            self._api.cust_code = chosen["cust_code"]
            # 先不要用发现到的姓名去建 entry：它可能是 *三 这种打码值。
            # 下一步让用户填完整真名，再用完整姓名校验并落库。
            return await self.async_step_real_name()

        if len(self._customers) > 1:
            schema = vol.Schema(
                {
                    vol.Required("customer"): vol.In(
                        {
                            item["cust_code"]: (
                                f"{item['cust_name']}（{item['cust_code']}）"
                            )
                            for item in self._customers
                        }
                    )
                }
            )
        else:
            # 单户号自动选中；只有校验失败才回到这里，给一个“重试”提交键
            schema = vol.Schema({})

        return self.async_show_form(
            step_id="select_customer",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "count": str(len(self._customers)),
            },
        )

    async def async_step_real_name(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """选择户号后补全户主真名。

        中燃的 getBindGasCustList 可能返回 *三 这种打码姓名；月度用气
        接口的 idNo 需要完整真名，否则列表为空，今年累计和阶梯都会变成 0。
        """
        if self._api is None or self._chosen_customer is None:
            return await self.async_step_user()

        errors: dict[str, str] = {}
        discovered = self._chosen_customer.get("cust_name", "")
        default_name = "" if "*" in discovered or "＊" in discovered else discovered

        if user_input is not None:
            name = str(user_input.get("cust_name") or "").strip()
            if not _valid_full_name(name):
                errors["base"] = "invalid_cust_name"
            else:
                self._api.cust_name = name
                err_key = await _validate_cust_info_and_monthly(
                    self._api, check_monthly=True
                )
                if err_key:
                    errors["base"] = err_key
                else:
                    self._chosen_customer["cust_name"] = name
                    return await self._create_entry(self._chosen_customer)

        return self.async_show_form(
            step_id="real_name",
            data_schema=vol.Schema(
                {vol.Required("cust_name", default=default_name): str}
            ),
            errors=errors,
            description_placeholders={
                "cust_code": self._chosen_customer["cust_code"],
                "discovered_name": discovered or "未返回",
            },
        )

    async def _create_entry(self, customer: dict[str, str]) -> FlowResult:
        assert self._api is not None
        data = {
            "access_token": self._api.access_token,
            "user_id": self._api.user_id,
            "cust_code": customer["cust_code"],
            "cust_name": customer["cust_name"],
            "mas": self._api.mas,
            "mobile": self._mobile,
            "auth_method": "sms",
        }
        title = f"燃气 {customer['cust_name']}"
        await self._close_login_api()
        return self.async_create_entry(
            title=title,
            data=data,
            options={"scan_interval": DEFAULT_SCAN_INTERVAL},
        )

    # ── 重新认证 ────────────────────────────────────────────
    async def async_step_reauth(self, entry_data: dict[str, Any]) -> FlowResult:
        entry_id = self.context.get("entry_id")
        entry = (
            self.hass.config_entries.async_get_entry(entry_id)
            if entry_id
            else None
        )
        if entry is None:
            return self.async_abort(reason="reauth_entry_missing")

        self._reauth_entry = entry
        self._mobile = _normalize_mobile(entry_data.get("mobile"))
        # 旧版本没有 auth_method；没有手机号的旧 entry 默认按 Token 导入处理，
        # 避免把缴费端/老用户强行推去走短信。
        method = str(entry_data.get("auth_method") or "token")
        if method == "token":
            return await self.async_step_reauth_token()

        await self._ensure_login_api(entry_data)
        if not self._mobile:
            return await self.async_step_reauth_mobile()
        return await self.async_step_captcha()

    async def async_step_reauth_token(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Token 导入账号重新认证：不强制手机号，也不碰短信接口。"""
        assert self._reauth_entry is not None
        errors: dict[str, str] = {}

        if user_input is not None:
            # options 可能盖过 data；留空沿用旧值时必须读同一份有效配置，
            # 否则会把 coordinator 实际使用的 userId/mas 意外换掉。
            old = {
                **self._reauth_entry.data,
                **self._reauth_entry.options,
            }
            access_token = str(user_input.get("access_token") or "").strip()
            user_id = str(user_input.get("user_id") or "").strip() or str(
                old.get("user_id") or ""
            )
            mas = str(user_input.get("mas") or "").strip() or str(
                old.get("mas") or ""
            )
            if not access_token or not user_id:
                errors["base"] = "token_required"
            else:
                api = ZhongranGasApi(
                    async_get_clientsession(self.hass),
                    access_token=access_token,
                    user_id=user_id,
                    cust_code=str(old.get("cust_code") or ""),
                    cust_name=str(old.get("cust_name") or ""),
                    mas=mas,
                )
                try:
                    await api.get_cust_info()
                except GasAuthError as err:
                    _LOGGER.warning("Token 重新认证失败（凭据）: %s", err)
                    errors["base"] = "invalid_auth"
                except GasApiError as err:
                    _LOGGER.warning("Token 重新认证失败（连接）: %s", err)
                    errors["base"] = "cannot_connect"
                else:
                    data = {
                        **self._reauth_entry.data,
                        "access_token": access_token,
                        "user_id": user_id,
                        "mas": mas,
                        "auth_method": "token",
                    }
                    options = {
                        key: value
                        for key, value in self._reauth_entry.options.items()
                        if key not in ("access_token", "user_id", "mas", "mobile")
                    }
                    self.hass.config_entries.async_update_entry(
                        self._reauth_entry, data=data, options=options
                    )
                    if (
                        self._reauth_entry.state
                        is not config_entries.ConfigEntryState.LOADED
                    ):
                        await self.hass.config_entries.async_reload(
                            self._reauth_entry.entry_id
                        )
                    return self.async_abort(reason="reauth_successful")

        return self.async_show_form(
            step_id="reauth_token",
            data_schema=vol.Schema(
                {
                    vol.Required("access_token"): str,
                    vol.Optional("user_id", default=""): str,
                    vol.Optional("mas", default=""): str,
                }
            ),
            errors=errors,
            description_placeholders={
                "cust_code": str(
                    self._reauth_entry.data.get("cust_code") or ""
                ),
            },
        )

    async def async_step_reauth_mobile(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            mobile = _normalize_mobile(user_input.get("mobile"))
            if not _valid_mobile(mobile):
                errors["base"] = "invalid_mobile"
            else:
                self._mobile = mobile
                return await self.async_step_captcha()

        return self.async_show_form(
            step_id="reauth_mobile",
            data_schema=vol.Schema(
                {vol.Required("mobile", default=self._mobile): str}
            ),
            errors=errors,
            description_placeholders={},
        )

    async def _reauth_account_ok(self) -> bool:
        """重新认证后确认新账号仍绑定了原户号，防止换错手机号。"""
        assert self._api is not None
        assert self._reauth_entry is not None
        cust_code = str(self._reauth_entry.data.get("cust_code") or "")
        if not cust_code:
            return True
        try:
            customers = await self._api.get_bind_customers()
        except GasApiError as err:
            _LOGGER.warning("重新认证后查询绑定户号失败: %s", err)
            return False
        return any(item["cust_code"] == cust_code for item in customers)

    async def async_step_reauth_real_name(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """重新认证短信登录成功后，补全/确认户主真名。"""
        assert self._api is not None
        assert self._reauth_entry is not None

        errors: dict[str, str] = {}
        current = str(self._reauth_entry.data.get("cust_name") or "")
        default_name = current if _valid_full_name(current) else ""

        if user_input is not None:
            name = str(user_input.get("cust_name") or "").strip()
            if not _valid_full_name(name):
                errors["base"] = "invalid_cust_name"
            else:
                self._api.cust_name = name
                err_key = await _validate_cust_info_and_monthly(
                    self._api, check_monthly=True
                )
                if err_key:
                    errors["base"] = err_key
                else:
                    return await self._finish_reauth(name)

        return self.async_show_form(
            step_id="reauth_real_name",
            data_schema=vol.Schema(
                {vol.Required("cust_name", default=default_name): str}
            ),
            errors=errors,
            description_placeholders={
                "cust_code": str(self._reauth_entry.data.get("cust_code") or ""),
                "discovered_name": current or "未返回",
            },
        )

    async def _finish_reauth(self, cust_name: str | None = None) -> FlowResult:
        assert self._api is not None
        assert self._reauth_entry is not None
        data = dict(self._reauth_entry.data)
        data.update(
            {
                "access_token": self._api.access_token,
                "user_id": self._api.user_id,
                "mas": self._api.mas,
                "mobile": self._mobile,
                "auth_method": "sms",
            }
        )
        if cust_name:
            data["cust_name"] = cust_name
        # 旧版本的选项页可能把 token 写进了 options；coordinator 里 options
        # 优先于 data，不清理就会出现“重新认证成功但仍在用旧 token”。
        # cust_name 同理：options 里的旧打码名会盖住刚补全的真名。
        options = {
            key: value
            for key, value in self._reauth_entry.options.items()
            if key not in ("access_token", "user_id", "mas", "mobile", "cust_name")
        }
        update_kwargs: dict[str, Any] = {"data": data, "options": options}
        if cust_name:
            update_kwargs["title"] = f"燃气 {cust_name}"
        self.hass.config_entries.async_update_entry(
            self._reauth_entry, **update_kwargs
        )
        if (
            self._reauth_entry.state
            is not config_entries.ConfigEntryState.LOADED
        ):
            await self.hass.config_entries.async_reload(
                self._reauth_entry.entry_id
            )
        await self._close_login_api()
        return self.async_abort(reason="reauth_successful")

    # ── 登录会话生命周期 ────────────────────────────────────
    @asynccontextmanager
    async def _login_session_ctx(self) -> AsyncIterator[None]:
        """按次创建并及时关闭登录会话，避免用户中途取消弹窗时泄漏 ClientSession。"""
        assert self._api is not None
        if self._cookie_jar is None:
            self._cookie_jar = aiohttp.CookieJar(unsafe=True)
        session = aiohttp.ClientSession(cookie_jar=self._cookie_jar)
        self._api.set_login_session(session)
        try:
            yield
        finally:
            await self._api.close_login_session()

    async def _ensure_login_api(
        self, entry_data: dict[str, Any] | None = None
    ) -> None:
        if self._api is not None:
            return
        data = entry_data or {}
        self._api = ZhongranGasApi(
            async_get_clientsession(self.hass),
            access_token=str(data.get("access_token") or ""),
            user_id=str(data.get("user_id") or ""),
            cust_code=str(data.get("cust_code") or ""),
            cust_name=str(data.get("cust_name") or ""),
            mas=str(data.get("mas") or ""),
        )
        if self._cookie_jar is None:
            self._cookie_jar = aiohttp.CookieJar(unsafe=True)

    async def _close_login_api(self) -> None:
        await self._cleanup_captcha()
        if self._api is not None:
            await self._api.close_login_session()
            self._api = None
        self._cookie_jar = None

    async def async_finish_flow(self, flow: Any, result: FlowResult) -> FlowResult:
        # 创建、中止、失败都统一清理独立会话和验证码临时文件。
        await self._close_login_api()
        return result

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return OptionsFlowHandler()


class OptionsFlowHandler(config_entries.OptionsFlow):
    """修改刷新间隔 / 更新过期凭据。"""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            data: dict[str, Any] = {
                "scan_interval": user_input.get(
                    "scan_interval", DEFAULT_SCAN_INTERVAL
                )
            }
            # 凭据留空 = 不修改；非空则覆盖（coordinator 里 options 优先于 data）
            changed = False
            for key in ("access_token", "user_id", "mas"):
                new_value = (user_input.get(key) or "").strip()
                old_value = self._current(key)
                if new_value:
                    data[key] = new_value
                    changed = changed or new_value != old_value
                elif old_value:
                    data[key] = old_value

            # 户主真名单独处理：它是月度用气接口的 idNo，打码名会让阶梯归零
            old_name = self._current("cust_name")
            new_name = (user_input.get("cust_name") or "").strip()
            name_invalid = bool(new_name) and not _valid_full_name(new_name)
            name_changed = bool(
                new_name and (new_name != old_name or name_invalid)
            )
            if name_invalid:
                errors["base"] = "invalid_cust_name"

            # 新凭据/新姓名先验证再落库：粘错 token 会让 entry 进入 SETUP_RETRY，
            # 所有实体一起 unavailable，只能再进选项页改回来
            if (changed or name_changed) and not name_invalid:
                api = ZhongranGasApi(
                    async_get_clientsession(self.hass),
                    access_token=data.get("access_token", ""),
                    user_id=data.get("user_id", ""),
                    cust_code=self._current("cust_code"),
                    cust_name=new_name if name_changed else old_name,
                    mas=data.get("mas", ""),
                )
                err_key = await _validate_cust_info_and_monthly(
                    api, check_monthly=name_changed
                )
                if err_key:
                    errors["base"] = err_key

            if not errors:
                if name_changed:
                    data["cust_name"] = new_name
                    # 配置项标题跟着改，避免界面上一直显示 *三
                    self.hass.config_entries.async_update_entry(
                        self.config_entry, title=f"燃气 {new_name}"
                    )
                elif old_name:
                    # 选项页保存会整体替换 options；不带上旧姓名会退回 data 里的打码值
                    data["cust_name"] = old_name
                return self.async_create_entry(title="", data=data)

        cur = self.config_entry.options.get(
            "scan_interval", DEFAULT_SCAN_INTERVAL
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional("scan_interval", default=cur): vol.All(
                        int, vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL)
                    ),
                    vol.Optional(
                        "cust_name", default=self._current("cust_name")
                    ): str,
                    vol.Optional("access_token", default=""): str,
                    vol.Optional("user_id", default=""): str,
                    vol.Optional("mas", default=""): str,
                }
            ),
            errors=errors,
            description_placeholders={
                "note": (
                    "凭据留空表示保持不变；accessToken 过期时只需粘贴新值，"
                    "保存前会先验证。户主姓名如果是 *三 这种打码值，"
                    "请改成完整真名，否则月度用气和阶梯档位会取不到。"
                )
            },
        )

    def _current(self, key: str) -> str:
        """选项优先，其次原始配置。"""
        return str(
            self.config_entry.options.get(key)
            or self.config_entry.data.get(key)
            or ""
        )

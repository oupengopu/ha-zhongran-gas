"""短信登录 API 的离线单元测试。

不依赖 Home Assistant，也不发真实短信：
用 FakeSession 模拟 aiohttp 的响应，专门验证登录三步的解析和错误分类。
"""
from __future__ import annotations

import base64
import importlib.util
import json
import sys
import types
import unittest
from datetime import datetime
from pathlib import Path

COMPONENT_DIR = (
    Path(__file__).resolve().parents[1] / "custom_components" / "zhongran_gas"
)
PACKAGE = "zhongran_gas_test"


def _load_component() -> None:
    if PACKAGE in sys.modules:
        return
    pkg = types.ModuleType(PACKAGE)
    pkg.__path__ = [str(COMPONENT_DIR)]
    sys.modules[PACKAGE] = pkg
    for name in ("const", "api"):
        spec = importlib.util.spec_from_file_location(
            f"{PACKAGE}.{name}", COMPONENT_DIR / f"{name}.py"
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)


_load_component()
api_module = sys.modules[f"{PACKAGE}.api"]
ZhongranGasApi = api_module.ZhongranGasApi
GasAuthError = api_module.GasAuthError
GasApiError = api_module.GasApiError
GasSmsError = api_module.GasSmsError


class FakeResponse:
    def __init__(
        self,
        status: int = 200,
        text: str = "{}",
        body: bytes = b"",
        content_type: str = "application/json",
    ) -> None:
        self.status = status
        self._text = text
        self._body = body
        self.headers = {"Content-Type": content_type}

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def text(self) -> str:
        return self._text

    async def read(self) -> bytes:
        return self._body


class FakeSession:
    def __init__(self, responses: list[FakeResponse]) -> None:
        self._responses = list(responses)
        self.requests: list[tuple[str, str, dict]] = []
        self.closed = False

    def _request(self, method: str, url: str, **kwargs) -> FakeResponse:
        self.requests.append((method, url, kwargs))
        if not self._responses:
            raise AssertionError(f"没有为 {method} {url} 准备响应")
        return self._responses.pop(0)

    def post(self, url: str, **kwargs) -> FakeResponse:
        return self._request("POST", url, **kwargs)

    def get(self, url: str, **kwargs) -> FakeResponse:
        return self._request("GET", url, **kwargs)

    async def close(self) -> None:
        self.closed = True


class SmsLoginApiTest(unittest.IsolatedAsyncioTestCase):
    def make_api(self, responses: list[FakeResponse]) -> tuple:
        session = FakeSession(responses)
        api = ZhongranGasApi(session)
        api.set_login_session(session)
        return api, session

    async def test_send_sms_success_and_form(self) -> None:
        api, session = self.make_api(
            [FakeResponse(text='{"status":0,"message":"成功"}')]
        )
        result = await api.send_sms_code("13800138000", "abcd")
        self.assertEqual(result["status"], 0)
        _method, url, kwargs = session.requests[0]
        self.assertEqual(_method, "POST")
        self.assertIn("/user/sendsms3.do", url)
        self.assertEqual(kwargs["data"]["codeKey"], "13800138000")
        self.assertEqual(kwargs["data"]["codeKeyValue"], "abcd")

    async def test_send_sms_wrong_captcha(self) -> None:
        api, _ = self.make_api(
            [
                FakeResponse(
                    text='{"status":-1,"message":"输入的图形验证码不正确，请重新输入！"}'
                )
            ]
        )
        with self.assertRaises(GasSmsError) as ctx:
            await api.send_sms_code("13800138000", "0000")
        self.assertIn("图形验证码", str(ctx.exception))

    async def test_http_401_is_auth_error(self) -> None:
        """HTTP 401/403 必须走重新认证，不能被当成普通连接失败。"""
        api, _ = self.make_api([FakeResponse(status=401, text="unauthorized")])
        with self.assertRaises(GasAuthError):
            await api.get_cust_info()

    async def test_send_sms_expired_captcha(self) -> None:
        api, _ = self.make_api(
            [FakeResponse(text='{"status":2,"message":"过期"}')]
        )
        with self.assertRaises(GasSmsError) as ctx:
            await api.send_sms_code("13800138000", "abcd")
        self.assertIn("过期", str(ctx.exception))

    async def test_login_success_mapping(self) -> None:
        api, session = self.make_api(
            [
                FakeResponse(
                    text=(
                        '{"status":0,"message":"登录成功","data":'
                        '{"masToken":"TOKEN-1","sid":"SID-1",'
                        '"data":{"id":123456}}}'
                    )
                )
            ]
        )
        await api.login_with_sms("13800138000", "123456")
        self.assertEqual(api.access_token, "TOKEN-1")
        self.assertEqual(api.user_id, "123456")
        self.assertEqual(api.mas, "aaahg10001/SID-1")
        _method, url, kwargs = session.requests[0]
        self.assertIn("/user/xcxMobileUserLogin", url)
        self.assertEqual(kwargs["data"]["channelType"], "6")

    async def test_login_wrong_code(self) -> None:
        api, _ = self.make_api(
            [FakeResponse(text='{"status":-1,"message":"短信验证码不正确"}')]
        )
        with self.assertRaises(GasAuthError):
            await api.login_with_sms("13800138000", "000000")

    async def test_login_expired_code(self) -> None:
        api, _ = self.make_api(
            [FakeResponse(text='{"status":2,"message":"验证码已过期"}')]
        )
        with self.assertRaises(GasAuthError) as ctx:
            await api.login_with_sms("13800138000", "000000")
        self.assertIn("过期", str(ctx.exception))

    async def test_login_missing_token_is_auth_error(self) -> None:
        api, _ = self.make_api(
            [FakeResponse(text='{"status":0,"data":{"sid":"S"}}')]
        )
        with self.assertRaises(GasAuthError):
            await api.login_with_sms("13800138000", "123456")

    async def test_login_unknown_status_is_auth_error(self) -> None:
        api, _ = self.make_api(
            [FakeResponse(text='{"status":500,"message":"系统繁忙"}')]
        )
        with self.assertRaises(GasAuthError) as ctx:
            await api.login_with_sms("13800138000", "123456")
        self.assertIn("系统繁忙", str(ctx.exception))

    async def test_bind_customers_empty(self) -> None:
        api, _ = self.make_api(
            [FakeResponse(text='{"status":1,"data":null}')]
        )
        api.user_id = "123456"
        self.assertEqual(await api.get_bind_customers(), [])

    async def test_init_request(self) -> None:
        api, session = self.make_api(
            [FakeResponse(text='{"status":1,"message":"成功"}')]
        )
        api.user_id = "123456"
        self.assertTrue(await api.init_request())
        _method, url, kwargs = session.requests[0]
        self.assertIn("/tracking/buriedPointEvent/add", url)
        self.assertEqual(kwargs["data"]["userId"], "123456")
        self.assertEqual(kwargs["data"]["clickType"], "10")

    async def test_bind_customers(self) -> None:
        api, session = self.make_api(
            [
                FakeResponse(
                    text=(
                        '{"status":1,"data":['
                        '{"custCode":"1800000001","custName":"张三"},'
                        '{"custCode":"1800000002","custName":"李四"}]}'
                    )
                )
            ]
        )
        api.user_id = "123456"
        customers = await api.get_bind_customers()
        self.assertEqual(
            customers,
            [
                {"cust_code": "1800000001", "cust_name": "张三"},
                {"cust_code": "1800000002", "cust_name": "李四"},
            ],
        )
        _method, url, kwargs = session.requests[0]
        self.assertIn("/getBindGasCustList", url)
        self.assertEqual(kwargs["data"]["userId"], "123456")
        self.assertEqual(kwargs["data"]["state"], "1")
        self.assertIn("signature", kwargs["data"])

    async def test_status_255_is_auth_error(self) -> None:
        api, _ = self.make_api(
            [FakeResponse(text='{"status":255,"message":"token失效"}')]
        )
        with self.assertRaises(GasAuthError):
            await api.get_cust_info()

    async def test_captcha_image(self) -> None:
        api, session = self.make_api(
            [
                FakeResponse(
                    status=200,
                    body=b"\xff\xd8jpeg",
                    content_type="image/jpeg",
                )
            ]
        )
        image = await api.fetch_captcha_image("13800138000")
        self.assertEqual(image, b"\xff\xd8jpeg")
        _method, url, kwargs = session.requests[0]
        self.assertEqual(_method, "GET")
        self.assertIn("authCode.do", url)
        self.assertIn("flag=13800138000", url)
        self.assertEqual(kwargs["headers"]["platform"], "mp-weixin")

    async def test_monthly_usage_splits_years_and_normalizes_months(self) -> None:
        api, session = self.make_api(
            [
                FakeResponse(
                    text=(
                        '{"status":"1","data":{"payGasCheckList":['
                        '{"recordMonth":"202611","curQty":"40"},'
                        '{"recordMonth":"2026-10","curQty":"26"}]}}'
                    )
                ),
                FakeResponse(
                    text=(
                        '{"status":"1","data":{"payGasCheckList":['
                        '{"recordMonth":"202512","curQty":"50"},'
                        '{"recordMonth":"2025-11","curQty":"46"}]}}'
                    )
                ),
            ]
        )
        api.cust_name = "张三"
        rows = await api.get_monthly_usage(now=datetime(2026, 12, 5))
        self.assertEqual(
            [r["month"] for r in rows],
            ["202611", "202610", "202512", "202511"],
        )
        self.assertEqual([r["qty"] for r in rows], [40.0, 26.0, 50.0, 46.0])
        self.assertEqual(len(session.requests), 2)

        def sent_params(index: int) -> dict:
            body = session.requests[index][2]["data"]["params"]
            return json.loads(base64.b64decode(body))

        current = sent_params(0)
        self.assertEqual(current["startTime"], "202601")
        self.assertEqual(current["endTime"], "202612")
        previous = sent_params(1)
        self.assertEqual(previous["startTime"], "202501")
        self.assertEqual(previous["endTime"], "202512")

    async def test_monthly_usage_current_year_failure_raises(self) -> None:
        api, _ = self.make_api(
            [
                FakeResponse(text='{"status":"2","message":""}'),
                FakeResponse(
                    text=(
                        '{"status":"1","data":{"payGasCheckList":['
                        '{"recordMonth":"202512","curQty":"50"}]}}'
                    )
                ),
            ]
        )
        api.cust_name = "张三"
        with self.assertRaises(GasApiError):
            await api.get_monthly_usage(now=datetime(2026, 12, 5))

    async def test_monthly_usage_previous_year_failure_keeps_current(self) -> None:
        api, _ = self.make_api(
            [
                FakeResponse(
                    text=(
                        '{"status":"1","data":{"payGasCheckList":['
                        '{"recordMonth":"202611","curQty":"40"}]}}'
                    )
                ),
                FakeResponse(text='{"status":"2","message":""}'),
            ]
        )
        api.cust_name = "张三"
        rows = await api.get_monthly_usage(now=datetime(2026, 12, 5))
        self.assertEqual([r["month"] for r in rows], ["202611"])
        self.assertEqual(rows[0]["qty"], 40.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

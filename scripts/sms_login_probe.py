"""独立短信登录探针：不经过 Home Assistant，直接验证中燃在线登录链路。

用法（在仓库根目录）：
    python scripts/sms_login_probe.py --mobile 13800138000

流程：
  1. 下载图形验证码到系统临时目录，并打印路径
  2. 输入图形验证码 → 调 sendsms3.do（真实发短信）
  3. 输入手机收到的短信码 → 调 xcxMobileUserLogin
  4. 查询并打印已绑定户号，不写入任何配置文件

注意：第 2 步会真实发送短信，只有确认手机号是自己的才继续。
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import sys
import tempfile
import types
from pathlib import Path

try:
    import aiohttp
except ModuleNotFoundError as err:  # pragma: no cover - 只影响本地探针
    raise SystemExit(
        "探针需要 aiohttp：先运行 python -m pip install aiohttp"
    ) from err

COMPONENT_DIR = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "zhongran_gas"
)
PACKAGE = "zhongran_gas_probe"


def load_component() -> None:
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


load_component()
api_module = sys.modules[f"{PACKAGE}.api"]
ZhongranGasApi = api_module.ZhongranGasApi
GasApiError = api_module.GasApiError


def mask_mobile(mobile: str) -> str:
    return f"{mobile[:3]}****{mobile[-4:]}" if len(mobile) >= 7 else "***"


async def run(
    mobile: str,
    captcha_arg: str | None,
    sms_arg: str | None,
    captcha_only: bool = False,
) -> int:
    timeout = aiohttp.ClientTimeout(total=30)
    session = aiohttp.ClientSession(
        cookie_jar=aiohttp.CookieJar(unsafe=True), timeout=timeout
    )
    api = ZhongranGasApi(session)
    api.set_login_session(session)
    try:
        image = await api.fetch_captcha_image(mobile)
        path = Path(tempfile.gettempdir()) / "zhongran_sms_captcha.jpg"
        path.write_bytes(image)
        print(f"图形验证码已保存: {path}")
        if captcha_only:
            print("只取验证码模式：没有发送短信，也没有登录。")
            return 0
        print("请打开图片，识别其中的字符。")

        captcha = captcha_arg or input("图形验证码: ").strip()
        await api.send_sms_code(mobile, captcha)
        print(f"短信已发送到 {mask_mobile(mobile)}（如果图形码正确）")

        sms_code = sms_arg or input("短信验证码: ").strip()
        await api.login_with_sms(mobile, sms_code)
        print("登录成功")
        print(f"  userId: {api.user_id}")
        print(f"  mas: {api.mas or '(空)'}")

        await api.init_request()
        customers = await api.get_bind_customers()
        if not customers:
            print("没有查到已绑定户号")
            return 2
        print(f"已绑定户号（{len(customers)} 个）：")
        for item in customers:
            print(f"  {item['cust_name']}  {item['cust_code']}")
        return 0
    except (GasApiError, aiohttp.ClientError) as err:
        print(f"失败: {err}", file=sys.stderr)
        return 1
    finally:
        await session.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="中燃在线短信登录探针")
    parser.add_argument("--mobile", help="11 位手机号；不填则交互输入")
    parser.add_argument("--captcha", help="图形验证码；不填则交互输入")
    parser.add_argument("--sms-code", help="短信验证码；不填则交互输入")
    parser.add_argument(
        "--captcha-only",
        action="store_true",
        help="只下载图形验证码，不发送短信、不登录",
    )
    args = parser.parse_args()

    mobile = (args.mobile or input("手机号: ")).strip()
    if not (mobile.isdigit() and len(mobile) == 11):
        print("手机号格式不对，需要 11 位数字", file=sys.stderr)
        return 1
    return asyncio.run(
        run(mobile, args.captcha, args.sms_code, args.captcha_only)
    )


if __name__ == "__main__":
    raise SystemExit(main())

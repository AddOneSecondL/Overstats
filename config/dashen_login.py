"""Interactive Dashen login. Session state is discarded after one authorization."""
import asyncio
from contextlib import contextmanager
from datetime import datetime
import io
import json
import re
import shutil
import struct
import sys
import time
import tempfile
import unicodedata
from pathlib import Path
import uuid

import httpx


class AccountError(RuntimeError):
    pass


_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
_DEFAULT_NAVIGATOR = {
    "vendorsub": "",
    "productsub": "20030107",
    "vendor": "Google Inc.",
    "appcodename": "Mozilla",
    "appname": "Netscape",
    "appversion": (
        "5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "platform": "Win32",
    "product": "Gecko",
    "useragent": _USER_AGENT,
    "language": "zh-CN",
    "online": True,
    "cookieenabled": True,
    "pdfviewerenabled": True,
}
_BOOTSTRAP_URL = "https://g.166.net/opd/latest/sig/bootstrap.js"
_QR_PRODUCT = "godlike_web"
_DASHEN_ORIGIN = "https://ds.163.com"
_DASHEN_API_PREFIX = "https://inf.ds.163.com/v1/web/"


def _timezone_offset_minutes() -> float:
    offset = datetime.now().astimezone().utcoffset()
    if offset is None:
        return -480.0
    return float(-int(offset.total_seconds() // 60))


class _WasmSigner:
    """Pure-Python runner for Dashen's official wasm-bindgen signer via wasmtime."""

    def __init__(self, wasm_bytes: bytes, local_storage: dict[str, str]) -> None:
        import wasmtime

        self.local_storage = local_storage
        self.navigator = dict(_DEFAULT_NAVIGATOR)
        self._engine = wasmtime.Engine()
        self._store = wasmtime.Store(self._engine)
        self._module = wasmtime.Module(self._engine, wasm_bytes)
        self._heap: list[object] = [None] * 32 + [None, None, True, False]
        self._heap_next = len(self._heap)
        self._stack_pointer = 32
        self._mem = None
        self._malloc = None

        linker = wasmtime.Linker(self._engine)
        for imp in self._module.imports:
            fn = self._resolve_import(imp.name)
            linker.define(self._store, imp.module, imp.name, wasmtime.Func(self._store, imp.type, fn))

        instance = linker.instantiate(self._store, self._module)
        self._exports = instance.exports(self._store)
        self._mem = self._exports["g"]
        self._malloc = self._exports["c"]
        start = self._exports.get("h")
        if start is not None:
            start(self._store)

    def _add_heap_object(self, obj: object) -> int:
        if self._heap_next == len(self._heap):
            self._heap.append(len(self._heap) + 1)
        idx = self._heap_next
        self._heap_next = int(self._heap[idx])  # type: ignore[arg-type]
        self._heap[idx] = obj
        return idx

    def _drop_object(self, idx: int) -> None:
        if idx < 36:
            return
        self._heap[idx] = self._heap_next
        self._heap_next = idx

    def _take_object(self, idx: int) -> object:
        val = self._heap[idx]
        self._drop_object(idx)
        return val

    def _read_str(self, ptr: int, length: int) -> str:
        return bytes(self._mem.read(self._store, ptr, ptr + length)).decode("utf-8")

    def _write_str(self, text: str) -> tuple[int, int]:
        raw = text.encode("utf-8")
        ptr = self._malloc(self._store, len(raw))
        self._mem.write(self._store, raw, ptr)
        return ptr, len(raw)

    def _write_ret_str(self, retptr: int, text: str) -> None:
        ptr, length = self._write_str(text)
        self._mem.write(self._store, struct.pack("<ii", ptr, length), retptr)

    def _resolve_import(self, name: str):
        if name == "__wbindgen_string_new":
            return lambda ptr, length: self._add_heap_object(self._read_str(ptr, length))
        if name.startswith("__wbg_getlocal_"):
            return lambda retptr: self._write_ret_str(
                retptr, json.dumps(self.local_storage, separators=(",", ":"), ensure_ascii=False)
            )
        if name.startswith("__wbg_getbrowserlocal_"):
            return lambda retptr: self._write_ret_str(
                retptr, json.dumps(self.navigator, separators=(",", ":"), ensure_ascii=False)
            )
        if name == "__wbindgen_string_get":
            def _string_get(retptr: int, idx: int) -> None:
                val = self._heap[idx]
                if isinstance(val, str):
                    self._write_ret_str(retptr, val)
                else:
                    self._mem.write(self._store, struct.pack("<ii", 0, 0), retptr)
            return _string_get
        if name == "__wbindgen_object_drop_ref":
            return lambda idx: self._drop_object(idx)
        if name.startswith("__wbg_getTime_"):
            return lambda idx: float(self._heap[idx])  # type: ignore[arg-type]
        if name.startswith("__wbg_getTimezoneOffset_"):
            return lambda _idx: _timezone_offset_minutes()
        if name.startswith("__wbg_new0_"):
            return lambda: self._add_heap_object(int(time.time() * 1000))
        if name == "__wbindgen_throw":
            def _throw(ptr: int, length: int) -> None:
                raise RuntimeError(self._read_str(ptr, length))
            return _throw
        raise AccountError(f"大神签名模块包含未识别的 WASM 导入：{name}，请改用 --browser。")

    def get_version(self) -> str:
        sp = self._exports["a"](self._store, -16)
        self._exports["f"](self._store, sp)
        ptr, length = struct.unpack("<ii", bytes(self._mem.read(self._store, sp, sp + 8)))
        try:
            return self._read_str(ptr, length)
        finally:
            self._exports["a"](self._store, 16)
            self._exports["b"](self._store, ptr, length)

    def gen_sign(self, body: str) -> dict:
        if self._stack_pointer <= 1:
            raise RuntimeError("WASM signer stack exhausted")
        self._stack_pointer -= 1
        slot = self._stack_pointer
        self._heap[slot] = body
        try:
            res_idx = self._exports["e"](self._store, slot)
            raw = self._take_object(res_idx)
        finally:
            self._heap[slot] = None
            self._stack_pointer += 1
        parsed = json.loads(str(raw))
        if not isinstance(parsed, dict) or not parsed.get("sign") or parsed.get("timestamp") is None:
            raise AccountError("WASM 签名输出无效，请改用 --browser。")
        return parsed


def _parse_jsonp(text: str) -> dict:
    match = re.search(r"\((\{.*\})\)\s*;?\s*$", str(text or "").strip(), re.S)
    if not match:
        raise AccountError("大神扫码接口返回了无法解析的响应。")
    data = json.loads(match.group(1))
    if not isinstance(data, dict):
        raise AccountError("大神扫码接口返回格式异常。")
    return data


class _DashenHttpSession:
    """Browserless HTTP + WASM login session for Dashen."""

    def __init__(self, client: httpx.AsyncClient | None = None, signer: _WasmSigner | None = None) -> None:
        self._owns_client = client is None
        self.client = client or httpx.AsyncClient(
            headers={"User-Agent": _USER_AGENT},
            timeout=httpx.Timeout(20.0),
            follow_redirects=True,
        )
        self.local_storage: dict[str, str] = {"ns-client-id": str(uuid.uuid4())}
        self.signer = signer

    async def __aenter__(self) -> "_DashenHttpSession":
        return self

    async def __aexit__(self, *_exc) -> None:
        if self._owns_client:
            await self.client.aclose()

    def _cookie(self, name: str) -> str:
        for cookie in self.client.cookies.jar:
            if cookie.name == name and cookie.value:
                return str(cookie.value)
        return ""

    async def _ensure_signer(self) -> _WasmSigner:
        if self.signer is not None:
            return self.signer
        boot_resp = await self.client.get(_BOOTSTRAP_URL, headers={"Referer": _DASHEN_ORIGIN + "/"})
        boot_resp.raise_for_status()
        match = re.search(r'3:"([0-9a-f]+)"', boot_resp.text)
        if not match:
            raise AccountError("无法从大神签名引导脚本定位 WASM 模块，请改用 --browser。")
        wasm_url = f"https://g.166.net/opd/latest/sig/{match.group(1)}.module.wasm"
        wasm_resp = await self.client.get(wasm_url, headers={"Referer": _DASHEN_ORIGIN + "/"})
        wasm_resp.raise_for_status()
        self.signer = _WasmSigner(wasm_resp.content, self.local_storage)
        return self.signer

    async def _jsonp(self, url: str, params: dict) -> dict:
        query = dict(params, callback=f"_jp{int(time.time() * 1000)}")
        resp = await self.client.get(url, params=query, headers={"Referer": _DASHEN_ORIGIN + "/"})
        resp.raise_for_status()
        return _parse_jsonp(resp.text)

    async def create_qr(self) -> tuple[str, bytes]:
        data = await self._jsonp(
            "https://q.reg.163.com/qrcode/getqrcodeid/",
            {"product": _QR_PRODUCT},
        )
        if str(data.get("retCode")) != "200" or not data.get("content"):
            raise AccountError("获取大神登录二维码失败，请稍后重试。")
        content = json.loads(data["content"])
        qr_uuid = str(((content.get("l") or {}).get("i")) or "").strip()
        if not qr_uuid:
            raise AccountError("获取大神登录二维码失败（缺少 uuid）。")
        img_resp = await self.client.get(
            "https://q.reg.163.com/qrcode/getGeneralUrlQrcode",
            params={
                "uuid": qr_uuid,
                "size": "200",
                "url": _DASHEN_ORIGIN,
                "url2": _DASHEN_ORIGIN,
                "product": _QR_PRODUCT,
            },
            headers={"Referer": _DASHEN_ORIGIN + "/"},
        )
        img_resp.raise_for_status()
        return qr_uuid, img_resp.content

    async def poll_qr_status(self, qr_uuid: str) -> dict:
        return await self._jsonp(
            "https://q.reg.163.com/qrcode/qrcodeauthstatus",
            {"product": _QR_PRODUCT, "uuid": qr_uuid},
        )

    async def poll_qr_auth(self, qr_uuid: str) -> dict:
        return await self._jsonp(
            "https://q.reg.163.com/qrcode/qrcodeauth",
            {"product": _QR_PRODUCT, "uuid": qr_uuid, "newQrCode": "1"},
        )

    async def set_qr_cookie(self, qr_uuid: str) -> dict:
        return await self._jsonp(
            "https://q.reg.163.com/qrcode/qrcodeSetCookie",
            {
                "product": _QR_PRODUCT,
                "uuid": qr_uuid,
                "url": _DASHEN_ORIGIN + "/",
                "url2": _DASHEN_ORIGIN + "/",
            },
        )

    def _base_headers(self) -> dict[str, str]:
        xsrf = self._cookie("GL-XSRF-TOKEN") or self.local_storage.get("csrf", "")
        return {
            "Origin": _DASHEN_ORIGIN,
            "Referer": _DASHEN_ORIGIN + "/",
            "GL-ClientType": "61",
            "GL-DeviceId": self.local_storage.get("ns-client-id", ""),
            "GL-Uid": self._cookie("GOD_UUID"),
            "GL-X-XSRF-TOKEN": xsrf,
        }

    async def establish_dashen_session(self) -> None:
        # 1. Seed GL-XSRF-TOKEN cookie from inf.ds.163.com (or ds.163.com).
        first_resp = await self.client.get(
            _DASHEN_API_PREFIX + "base/mine/userInfo",
            headers=self._base_headers(),
        )
        xsrf = self._cookie("GL-XSRF-TOKEN")
        if xsrf:
            self.local_storage["csrf"] = xsrf

        # 2. Exchange URS (.163.com) cookies for Dashen session (JSESSIONID/GOD_UUID/cst).
        await self.renew_signing_session()

        # 3. Verify login state via userInfo.
        user_data: dict = {}
        for _ in range(2):
            resp = await self.client.get(
                _DASHEN_API_PREFIX + "base/mine/userInfo",
                headers=self._base_headers(),
            )
            xsrf = self._cookie("GL-XSRF-TOKEN")
            if xsrf:
                self.local_storage["csrf"] = xsrf
            if resp.is_success:
                user_data = resp.json()
                if str(user_data.get("code")) == "200":
                    break
        if str(user_data.get("code")) != "200":
            cookie_names = sorted({c.name for c in self.client.cookies.jar})
            raise AccountError(
                "扫码已完成，但未能建立大神会话"
                f"（code={user_data.get('code')}, msg={user_data.get('errmsg') or user_data.get('message') or ''}, "
                f"cookies={','.join(cookie_names)}），请重试。"
            )
        result = user_data.get("result")
        if isinstance(result, dict):
            uid = str(result.get("uid") or result.get("userId") or "").strip()
            if uid and not self._cookie("GOD_UUID"):
                self.client.cookies.set("GOD_UUID", uid, domain=".ds.163.com", path="/")

    async def renew_signing_session(self) -> None:
        signer = await self._ensure_signer()
        csv = signer.get_version()
        signed = signer.gen_sign("null")
        headers = {
            **self._base_headers(),
            "Content-Type": "application/json;charset=UTF-8",
            "GL-CheckSum": str(signed["sign"]),
            "GL-Nonce": str(signed["timestamp"]),
        }
        resp = await self.client.post(
            _DASHEN_API_PREFIX + "base/login",
            params={"csv": csv},
            content=b"",
            headers=headers,
        )
        if not resp.is_success:
            raise AccountError(f"初始化大神签名会话失败（HTTP {resp.status_code}）。")
        data = resp.json()
        if str(data.get("code")) != "200":
            cookie_names = sorted({c.name for c in self.client.cookies.jar})
            raise AccountError(
                f"初始化大神签名会话失败（code={data.get('code')}, "
                f"msg={data.get('errmsg') or data.get('message') or ''}, "
                f"cookies={','.join(cookie_names)}）。"
            )
        result = data.get("result") if isinstance(data.get("result"), dict) else {}
        cst = str(result.get("cst") or "")
        server_ts = int(result.get("timestamp") or int(time.time() * 1000))
        time_diff = str(int(time.time() * 1000) - server_ts)
        self.local_storage["cst"] = cst
        self.local_storage["time_diff"] = time_diff
        self.client.cookies.set("cst", cst, domain=".ds.163.com", path="/")
        self.client.cookies.set("time_diff", time_diff, domain=".ds.163.com", path="/")

    async def post(self, path: str, payload: dict) -> dict:
        signer = await self._ensure_signer()
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        for attempt in range(2):
            signed = signer.gen_sign(body)
            headers = {
                **self._base_headers(),
                "Content-Type": "application/json;charset=UTF-8",
                "GL-CheckSum": str(signed["sign"]),
                "GL-Nonce": str(signed["timestamp"]),
            }
            resp = await self.client.post(
                _DASHEN_API_PREFIX + path,
                content=body.encode("utf-8"),
                headers=headers,
            )
            if not resp.is_success:
                return {"code": resp.status_code}
            data = resp.json()
            if str(data.get("code")) in ("825", "873") and attempt == 0:
                await self.renew_signing_session()
                continue
            return data
        return {"code": 500}


def _qr_grid_pillow(image_bytes: bytes) -> list[list[int]]:
    from PIL import Image

    with Image.open(io.BytesIO(image_bytes)) as raw:
        image = raw.convert("L")
        width, height = image.size
        px = image.load()
        xs = [x for y in range(height) for x in range(width) if px[x, y] < 128]
        ys = [y for y in range(height) for x in range(width) if px[x, y] < 128]
        if not xs or not ys:
            return []
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        span_x = x1 - x0 + 1
        span_y = y1 - y0 + 1
        if span_x < 21 or span_y < 21:
            return []

        # Measure top bar of the top-left 7-module finder pattern.
        y_scan = y0
        run = 0
        for x in range(x0, x1 + 1):
            if px[x, y_scan] < 128:
                run += 1
            else:
                break
        if run < 7:
            return []
        modules = 21 + 4 * round((span_x * 7 / run - 21) / 4)
        if not (21 <= modules <= 177):
            return []

        quiet = 4
        total = modules + 2 * quiet
        grid = [[0] * total for _ in range(total)]
        for gy in range(modules):
            sy = min(y1, max(y0, int(y0 + (gy + 0.5) * span_y / modules)))
            for gx in range(modules):
                sx = min(x1, max(x0, int(x0 + (gx + 0.5) * span_x / modules)))
                grid[gy + quiet][gx + quiet] = 1 if px[sx, sy] < 128 else 0
        return grid


def _qr_grid(png: bytes) -> list[list[int]]:
    grid = _qr_grid_pillow(png)
    if grid:
        return grid
    try:
        from PIL import Image
        import zxingcpp

        with Image.open(io.BytesIO(png)) as image:
            code = zxingcpp.read_barcode(image.convert("L"), formats=zxingcpp.BarcodeFormat.QRCode)
        if not code:
            return []
        matrix = memoryview(code.to_image())
        height, width = matrix.shape
        return [[1 if matrix[y, x] == 0 else 0 for x in range(width)] for y in range(height)]
    except ImportError:
        return []


def _render_grid_compact(grid: list[list[int]]) -> list[str]:
    # Pin columns on Windows because some CJK fonts advance blocks by two cells.
    lines = []
    colors = ("107m ", "30;107m▀", "97;40m▀", "40m ")
    for y in range(0, len(grid), 2):
        bottom = grid[y + 1] if y + 1 < len(grid) else [0] * len(grid[y])
        parts = []
        for x, (a, b) in enumerate(zip(grid[y], bottom), 1):
            if sys.platform == "win32":
                parts.append(f"\033[{x}G")
            parts.append("\033[" + colors[a + 2 * b])
        lines.append("".join(parts) + "\033[0m")
    return lines


def _render_grid_full(grid: list[list[int]]) -> list[str]:
    """Full-cell background-only renderer (completely seamless on every Windows/Linux font)."""
    rendered: list[str] = []
    for row in grid:
        parts = ["\033[40m  " if cell else "\033[107m  " for cell in row]
        parts.append("\033[0m")
        rendered.append("".join(parts))
    return rendered


@contextmanager
def _terminal():
    if not sys.stdout.isatty() or not sys.stdin.isatty():
        raise AccountError("请在交互终端运行 python add_account.py，或使用 --browser。")
    if sys.platform == "win32":
        import os
        os.system("")  # Enable virtual terminal sequences in the Windows console.
    try:
        sys.stdout.write("\033[?1049h\033[2J\033[H正在加载大神登录二维码…")
        sys.stdout.flush()
        yield
    finally:
        sys.stdout.write("\033[0m\033[2J\033[H\033[?1049l")
        sys.stdout.flush()


def _render_terminal_qr(grid: list[list[int]], status_text: str, path: Path) -> None:
    size = shutil.get_terminal_size()
    footer = f"二维码路径：{path}"
    width = max(1, size.columns - 1)  # Avoid wrapping at the last column.

    def rows(text: str) -> int:
        cells = sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)
        return (cells + width - 1) // width

    height = size.lines - rows(status_text) - rows(footer)
    total = len(grid)
    if total and width >= total * 2 and height >= total:
        lines = _render_grid_full(grid)
    elif total and width >= total and height >= (total + 1) // 2:
        lines = _render_grid_compact(grid)
    else:
        lines = ["请打开下方图片扫码。"]
    message = "\n".join([status_text, *lines, footer])
    sys.stdout.write("\033[0m\033[2J\033[H" + message)
    sys.stdout.flush()


def _extract_roles(data: dict, server: int) -> list[str]:
    if str(data.get("code")) not in ("0", "200") or not isinstance(data.get("result"), list):
        raise AccountError("读取角色失败，请确认已登录，或用 --role-id 指定角色。")
    roles = []
    for row in data["result"]:
        role = row.get("appRoleDto") or {}
        value = str(role.get("roleId", ""))
        if (
            str(role.get("server", 1)) == str(server)
            and re.fullmatch(r"[1-9][0-9]{5,19}", value)
            and value not in roles
        ):
            roles.append(value)
    if not roles:
        raise AccountError("未找到当前服务器的守望先锋角色，请确认已在大神绑定战网。")
    return roles


def _choose_role_terminal(roles: list[str]) -> str:
    if len(roles) == 1:
        return roles[0]
    for index, value in enumerate(roles, 1):
        print(f"{index}. 角色尾号 {value[-4:]}")
    choice = input("请输入角色序号：").strip()
    if choice not in {str(i) for i in range(1, len(roles) + 1)}:
        raise AccountError("角色序号无效，已取消。")
    return roles[int(choice) - 1]


def _validate_report_token(data: dict, role: str, server: int) -> str:
    result = data.get("result") or {}
    if str(data.get("code")) not in ("0", "200") or not isinstance(result, dict):
        raise AccountError("未取得报告凭据，请确认扫码账号和角色绑定后重试。")
    token = result.get("token")
    if (
        str(result.get("roleId", role)) != role
        or str(result.get("server", server)) != str(server)
        or not isinstance(token, str)
        or not re.fullmatch(r"[A-Za-z0-9._~-]{16,512}", token)
    ):
        raise AccountError("报告凭据无效或角色不匹配，未保存。")
    return token


async def _wait_for_qr_login(session: _DashenHttpSession) -> None:
    with tempfile.TemporaryDirectory(prefix="overstats-") as directory:
        await _poll_login(session, Path(directory).resolve() / "login.png")


async def _poll_login(session: _DashenHttpSession, path: Path) -> None:
    from PIL import Image

    grid = []

    def display(image_bytes, message):
        nonlocal grid
        if image_bytes is None:
            _render_terminal_qr(grid, message, path)
            return
        try:
            with Image.open(io.BytesIO(image_bytes)) as image:
                image.save(path, format="PNG")
        except OSError as exc:
            raise AccountError(f"无法保存登录二维码：{exc}") from exc
        grid = _qr_grid(image_bytes)

        _render_terminal_qr(grid, message, path)

    await scan_qr(session, display)


async def scan_qr(session, display):
    while True:
        qr_uuid, image_bytes = await session.create_qr()
        display(image_bytes, "请用网易大神 APP 扫码确认登录（Ctrl+C 取消）")
        scanned = False
        while True:
            status = await session.poll_qr_status(qr_uuid)
            code = str(status.get("retCode") or "")
            if code == "408":
                await asyncio.sleep(2)
                continue
            if code in ("409", "200"):
                scanned = True
                break
            # Expired or cancelled -> request a fresh QR code.
            display(None, "二维码已过期，正在刷新…")
            await asyncio.sleep(1)
            break

        if not scanned:
            continue

        display(None, "已扫码，请在网易大神 APP 点击确认登录…")
        confirmed = False
        while True:
            auth = await session.poll_qr_auth(qr_uuid)
            code = str(auth.get("retCode") or "")
            if code == "409":
                await asyncio.sleep(2)
                continue
            if code == "200":
                confirmed = True
                break
            display(None, "扫码已取消或过期，正在刷新二维码…")
            await asyncio.sleep(1)
            break

        if not confirmed:
            continue

        cookie_resp = await session.set_qr_cookie(qr_uuid)
        if str(cookie_resp.get("retCode") or "") != "200":
            raise AccountError("写入登录态失败，请重试。")
        return


async def report_token(session, role, server):
    data = await session.post("game/report/getReportToken", {
        "appKey": "bn", "roleId": role, "server": str(server), "source": 1, "type": "yearly",
    })
    return _validate_report_token(data, role, server)


async def _login_http(role, server, on_verified):
    try:
        import wasmtime  # noqa: F401
    except ImportError:
        raise AccountError(
            "纯 Python 扫码需要 wasmtime 组件，请运行：python -m pip install wasmtime"
            "（或使用 --browser 改用浏览器扫码）。"
        ) from None
    if not sys.stdout.isatty() or not sys.stdin.isatty():
        raise AccountError("请在交互终端运行 python add_account.py 完成首次登录。")

    async with _DashenHttpSession() as session:
        try:
            with _terminal():
                await asyncio.wait_for(_wait_for_qr_login(session), timeout=300)
            await session.establish_dashen_session()
            if role is None:
                role_data = await session.post("role-web/list/getRoleBindingListByAppKey", {"appKey": "bn"})
                role = _choose_role_terminal(_extract_roles(role_data, server))
            token = await report_token(session, role, server)
            on_verified(role, token)
        except asyncio.TimeoutError:
            raise AccountError("等待扫码超时，请重试。") from None
        except httpx.HTTPError as exc:
            raise AccountError(f"网络请求失败，请检查网络连接后重试：{exc}") from None


# --- Optional browser fallback (--browser) ---


async def _browser_post(page, path, payload):
    return await page.evaluate("""
        async ({path, payload}) => {
            if (location.origin !== 'https://ds.163.com') throw Error('Unexpected origin');
            const cookie = key => document.cookie.split('; ')
                .find(v => v.startsWith(key + '='))?.slice(key.length + 1) || '';
            const body = JSON.stringify(payload);
            const signer = window.__overstatsSigner || (window.__overstatsSigner = await window.sig.default());
            const signed = JSON.parse(signer.gen_sign(body));
            const response = await fetch(
                'https://inf.ds.163.com/v1/web/' + path, {
                method: 'POST', credentials: 'include', body,
                signal: AbortSignal.timeout(20000),
                headers: {
                    'Content-Type': 'application/json;charset=UTF-8',
                    'GL-ClientType': '61',
                    'GL-DeviceId': localStorage.getItem('ns-client-id') ||
                        localStorage.getItem('ds-website-uuid') || '',
                    'GL-Uid': cookie('GOD_UUID'),
                    'GL-X-XSRF-TOKEN': cookie('GL-XSRF-TOKEN') || localStorage.getItem('csrf'),
                    'GL-CheckSum': signed.sign,
                    'GL-Nonce': String(signed.timestamp),
                }
            });
            if (!response.ok) return {code: response.status};
            return response.json();
        }
    """, {"path": path, "payload": payload})


async def _browser_bound_role(page, server):
    data = await _browser_post(page, "role-web/list/getRoleBindingListByAppKey", {"appKey": "bn"})
    roles = _extract_roles(data, server)
    if len(roles) == 1:
        return roles[0]
    selection = await page.evaluate("""roles => new Promise(resolve => {
        const box = document.createElement('dialog');
        box.textContent = '请选择本次使用的战网角色';
        for (const id of roles) {
            const button = document.createElement('button');
            button.style.cssText = 'display:block;margin:12px;padding:10px';
            button.textContent = id;
            button.onclick = () => { box.close(); box.remove(); resolve(id); };
            box.append(button);
        }
        box.oncancel = () => resolve(null);
        document.body.append(box);
        box.showModal();
    })""", roles)
    if selection not in roles:
        raise AccountError("已取消角色选择。")
    return selection


async def _browser_wait_for_login(page):
    from playwright.async_api import Error

    while not page.is_closed():
        try:
            authenticated = await page.evaluate("""
                async () => {
                    if (location.origin !== 'https://ds.163.com') return false;
                    const cookie = key => document.cookie.split('; ')
                        .find(v => v.startsWith(key + '='))?.slice(key.length + 1) || '';
                    const csrf = cookie('GL-XSRF-TOKEN') || localStorage.getItem('csrf');
                    if (!csrf) return false;
                    const response = await fetch('https://inf.ds.163.com/v1/web/base/mine/userInfo', {
                        credentials: 'include', cache: 'no-store', signal: AbortSignal.timeout(8000),
                        headers: {
                            'GL-ClientType': '61',
                            'GL-DeviceId': localStorage.getItem('ns-client-id') ||
                                localStorage.getItem('ds-website-uuid') || '',
                            'GL-Uid': cookie('GOD_UUID'),
                            'GL-X-XSRF-TOKEN': csrf,
                        }
                    });
                    return response.ok && Number((await response.json()).code) === 200;
                }
            """)
            if authenticated:
                return
        except Error:
            if page.is_closed():
                break
        await asyncio.sleep(3)
    raise AccountError("登录窗口已关闭，已取消。")


async def _launch_browser(playwright):
    from playwright.async_api import Error

    for channel in ("chrome", "msedge", None):
        try:
            return await playwright.chromium.launch(channel=channel, headless=False)
        except Error:
            continue
    raise AccountError("浏览器启动失败，请运行 python -m playwright install chromium 后重试。")


async def _login_browser(role, server, on_verified):
    try:
        from playwright.async_api import async_playwright, Error, TimeoutError as BrowserTimeout
    except ImportError:
        raise AccountError(
            "使用 --browser 需要安装 Playwright。直接运行 python add_account.py 即可使用无浏览器终端扫码。"
        ) from None
    home = "https://ds.163.com/"
    async with async_playwright() as pw:
        instance = await _launch_browser(pw)
        try:
            page = await instance.new_page(locale="zh-CN")
            await page.goto(home, wait_until="domcontentloaded")
            try:
                await page.get_by_text("登录", exact=True).first.click(timeout=12000)
            except BrowserTimeout:
                pass
            print("请在大神官网扫码确认登录。", flush=True)
            await asyncio.wait_for(_browser_wait_for_login(page), timeout=300)
            await page.goto(home, wait_until="domcontentloaded")
            await page.wait_for_function("() => window.sig && typeof window.sig.default === 'function'")
            if role is None:
                role = await asyncio.wait_for(_browser_bound_role(page, server), timeout=180)
            token_data = await _browser_post(
                page,
                "game/report/getReportToken",
                {
                    "appKey": "bn",
                    "roleId": role,
                    "server": str(server),
                    "source": 1,
                    "type": "yearly",
                },
            )
            token = _validate_report_token(token_data, role, server)
            on_verified(role, token)
        except asyncio.TimeoutError:
            raise AccountError("等待扫码或选择角色超时，请重试。") from None
        except Error:
            raise AccountError("登录窗口已关闭或网页请求失败，请重试。") from None
        finally:
            await instance.close()


async def login(role, server, on_verified, *, browser=False):
    if browser:
        await _login_browser(role, server, on_verified)
        return
    await _login_http(role, server, on_verified)

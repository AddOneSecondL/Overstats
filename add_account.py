"""Add an authorized Dashen account through the official web login window."""
import argparse
import asyncio
from dataclasses import replace
import os
import re
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from config import config
from config.local_accounts import check_new_account, save_account


class AccountError(RuntimeError):
    pass


async def bound_role(page, server):
    # Only return the account owner's bound role IDs for the configured server.
    result = await page.evaluate("""
        async server => {
            if (location.origin !== 'https://ds.163.com') throw Error('Unexpected origin');
            const cookie = key => document.cookie.split('; ')
                .find(v => v.startsWith(key + '='))?.slice(key.length + 1) || '';
            const body = JSON.stringify({appKey: 'bn'});
            const signer = window.__otsSigMod || (window.__otsSigMod = await window.sig.default());
            const signed = JSON.parse(signer.gen_sign(body));
            const response = await fetch(
                'https://inf.ds.163.com/v1/web/role-web/list/getRoleBindingListByAppKey', {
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
            const data = await response.json();
            if (!response.ok || ![0, 200].includes(Number(data.code)) ||
                !Array.isArray(data.result)) return {code: Number(data.code)};
            const roles = data.result.map(row => row?.appRoleDto)
                .filter(r => r?.roleId && Number(r.server ?? 1) === server)
                .map(r => String(r.roleId));
            return {roles: [...new Set(roles)]};
        }
    """, server)
    if "roles" not in result:
        raise AccountError(f"读取角色失败（业务码 {result.get('code')}），请确认已登录，或用 --role-id 指定角色。")
    roles = [r for r in result["roles"] if re.fullmatch(r"[1-9][0-9]{5,19}", r)]
    if not roles:
        raise AccountError("未找到当前服务器的守望先锋角色，请确认已在大神绑定战网。")
    if len(roles) == 1:
        return roles[0]
    # The selection stays in the temporary browser, never in terminal logs.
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


async def wait_for_login(page):
    print("请在大神官网扫码并确认登录，成功后将自动继续。", flush=True)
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
        except Exception:
            # A successful login can replace the document during this check.
            if page.is_closed():
                break
        await asyncio.sleep(3)
    raise AccountError("登录窗口已关闭，已取消。")


async def login(role, server, service, on_verified):
    if not (service / "token_service" / "browser.py").is_file():
        raise RuntimeError("找不到 OverstatsTokenService，请用 --service-dir 指定其目录。")
    sys.path.insert(0, str(service.resolve()))
    try:
        import playwright.async_api
        from token_service.browser import BrowserTokenIssuer
        from token_service.config import Settings
        from token_service.core import LoginRequiredError
    except ImportError:
        raise RuntimeError("登录组件不可用，请检查 OverstatsTokenService 并安装其 requirements.txt。") from None

    with TemporaryDirectory(prefix="overstats-login-") as tmp:
        settings = replace(
            Settings.from_env(), browser_profile_dir=Path(tmp) / "profile",
            auth_state_path=Path(tmp) / "state.json", headless=False, token_app_key="bn",
            dashen_home_url="https://ds.163.com/",
            token_endpoint="https://inf.ds.163.com/v1/web/game/report/getReportToken",
        )
        try:
            issuer = BrowserTokenIssuer(settings)
            try:
                await issuer._start()
                page = issuer._page
                await page.goto(settings.dashen_home_url, wait_until="domcontentloaded")
                try:
                    await page.get_by_text("登录", exact=True).first.click(timeout=5000)
                except playwright.async_api.TimeoutError:
                    pass
                try:
                    await asyncio.wait_for(wait_for_login(page), timeout=300)
                except asyncio.TimeoutError:
                    raise AccountError("等待扫码登录超时，请重新运行。") from None
                await page.goto(settings.dashen_home_url, wait_until="domcontentloaded")
                page = await issuer._ensure_signing_page()
                if role is None:
                    role = await asyncio.wait_for(bound_role(page, server), timeout=180)
                    print("已自动获取绑定角色，正在验证报告凭据。", flush=True)
                result = await issuer.issue(role, server)
                if result.bnet_id != role or result.server != server or not result.token.strip():
                    raise ValueError
                try:
                    on_verified(role, result.token)
                except (ValueError, OSError) as exc:
                    raise AccountError("保存失败，请检查账号是否重复及本地目录权限。") from exc
            finally:
                await issuer.close()
        except (AccountError, EOFError):
            raise
        except LoginRequiredError:
            raise RuntimeError("登录未生效或角色未授权，请确认扫码账号与 role_id 对应。") from None
        except Exception:
            raise RuntimeError("登录或签发失败，请检查 Chrome、网络及角色绑定后重试。") from None


def main():
    parser = argparse.ArgumentParser(description="使用大神 APP 扫码添加 Overstats 本地账号")
    parser.add_argument("--dry-run", action="store_true", help="只验证，不保存账号或输出凭据")
    parser.add_argument("--role-id", help="可选，指定数字战网 ID，跳过自动识别")
    parser.add_argument("--name", help="本地账号别名")
    parser.add_argument("--service-dir", type=Path, default=Path(__file__).resolve().parents[1] / "OverstatsTokenService")
    args = parser.parse_args()
    if not args.dry_run and any(os.getenv(key) is not None for key in ("OVERSTATS_DASHEN_ROLE_ID", "OVERSTATS_DASHEN_TOKEN")):
        raise RuntimeError("检测到环境变量账号，请先取消环境变量覆盖再添加本地账号。")
    role = args.role_id.strip() if args.role_id is not None else None
    if role is not None and not re.fullmatch(r"[1-9][0-9]{5,19}", role):
        raise ValueError("role_id 应为 6 到 20 位正整数，不能以 0 开头。")
    accounts = getattr(config, "DASHEN_ACCOUNTS", [])
    if args.dry_run:
        print("演示模式，不保存账号，不输出角色 ID 或凭据。", flush=True)
    elif role:
        check_new_account(accounts, int(role), (args.name or "").strip() or f"qr-{role}")
    def on_verified(role, token):
        if not args.dry_run:
            name = (args.name or "").strip() or f"qr-{role}"
            save_account(accounts, int(role), name, token)

    asyncio.run(login(role, int(getattr(config, "DASHEN_SERVER", 1)), args.service_dir, on_verified))
    if args.dry_run:
        print("角色与报告 token 验证成功。临时浏览器目录已清理，未写入账号池。")
        return
    print("账号已保存，登录窗口已关闭。")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit("已取消。")
    except (ValueError, RuntimeError) as error:
        sys.exit(str(error))
    except OSError:
        sys.exit("文件操作失败，请检查本地目录权限及账号是否已存在。")

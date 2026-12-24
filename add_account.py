"""Add one local account using the official Dashen login page."""
import argparse
import asyncio
import os
import re
import sys

from config import config
from config.dashen_login import login
from config.local_accounts import check_new_account, save_account


def main():
    parser = argparse.ArgumentParser(description="使用大神 APP 扫码添加 Overstats 本地账号")
    parser.add_argument("--dry-run", action="store_true", help="只验证，不保存账号或输出凭据")
    parser.add_argument("--role-id", help="可选，指定数字战网 ID，跳过自动识别")
    parser.add_argument("--name", help="本地账号别名")
    parser.add_argument("--browser", action="store_true", help="改用可见浏览器扫码")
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

    asyncio.run(login(role, int(getattr(config, "DASHEN_SERVER", 1)), on_verified, browser=args.browser))
    if args.dry_run:
        print("角色与报告 token 验证成功。临时会话已关闭，未写入账号池。")
        return
    print("账号已保存，登录会话已关闭。")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit("已取消。")
    except (ValueError, RuntimeError) as error:
        sys.exit(str(error))
    except OSError:
        sys.exit("文件操作失败，请检查本地目录权限及账号是否已存在。")

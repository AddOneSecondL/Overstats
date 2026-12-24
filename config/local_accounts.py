"""Local QR accounts supplement the manually configured Dashen accounts."""
import json
import os
from pathlib import Path
import tempfile

ACCOUNT_DIR = Path(__file__).resolve().parent / "local_accounts"


def is_example(item):
    return (isinstance(item, dict) and str(item.get("role_id")) == "123456789"
            and item.get("token") == "replace-with-your-token")


def needs_first_login(accounts):
    return (isinstance(accounts, (list, tuple)) and bool(accounts)
            and all(is_example(item) for item in accounts))


def merged_accounts(configured, *, directory=None):
    files = sorted((directory or ACCOUNT_DIR).glob("*.json"))
    if not files or not isinstance(configured, (list, tuple)):
        return configured
    # Skip the sample included in a fresh checkout once a real account exists.
    accounts = [item for item in configured if not is_example(item)]
    for path in files:
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
            if (not isinstance(item, dict) or type(item.get("role_id")) is not int
                    or path.stem != str(item["role_id"]) or item["role_id"] <= 0
                    or not isinstance(item.get("token"), str) or not item["token"].strip()
                    or not isinstance(item.get("name"), str) or not item["name"].strip()):
                raise ValueError
        except (OSError, ValueError):
            raise ValueError("无法读取本地扫码账号，请检查 config/local_accounts 下的 JSON 文件。") from None
        if any(str(a.get("role_id")) == path.stem for a in accounts):
            raise ValueError("本地扫码账号与手动配置的 role_id 重复。")
        accounts.append(item)
    return accounts


def check_new_account(configured, role_id, name, *, directory=None):
    for index, item in enumerate(merged_accounts(configured, directory=directory), 1):
        if str(item.get("role_id")) == str(role_id):
            raise ValueError("该 role_id 已存在，未覆盖原账号。")
        if (str(item.get("name") or "").strip() or f"account-{index}") == name:
            raise ValueError("账号名称已存在，请换一个名称。")


def save_account(configured, role_id, name, token, *, directory=None):
    if type(role_id) is not int or role_id <= 0 or not name.strip() or not token.strip():
        raise ValueError("账号信息不完整。")
    directory = directory or ACCOUNT_DIR
    check_new_account(configured, role_id, name, directory=directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Publish the complete file without overwriting a concurrent addition.
    pending = tempfile.NamedTemporaryFile(dir=directory, delete=False, mode="w", encoding="utf-8")
    try:
        with pending:
            json.dump(dict(name=name, role_id=role_id, token=token), pending, ensure_ascii=False)
        os.link(pending.name, directory / f"{role_id}.json")
    finally:
        Path(pending.name).unlink(missing_ok=True)

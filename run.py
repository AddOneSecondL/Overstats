from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import logging

if __package__:
    from .runtime_logging import configure_logging
else:
    from runtime_logging import configure_logging

if __name__ == "__main__":
    configure_logging()

if __package__:
    from .config import loader
    from .config.local_accounts import needs_first_login
else:
    from config import loader
    from config.local_accounts import needs_first_login


def ensure_local_account():
    if not needs_first_login(loader._configured_accounts()):
        return
    print("检测到仅有示例账号，正在打开大神扫码登录窗口。", flush=True)
    result = subprocess.run([sys.executable, str(Path(__file__).with_name("add_account.py"))])
    if result.returncode or needs_first_login(loader._configured_accounts()):
        raise SystemExit("未完成首次账号配置，服务未启动。")


def main() -> None:
    # The API client snapshots credentials when src is first imported.
    ensure_local_account()
    if __package__:
        from .src import create_server
    else:
        from src import create_server
    config = loader.get_api_config()
    server = create_server(config)
    logging.getLogger("overstats").info(
        f"Serving on http://{config.host}:{config.port} "
        f"(default_stream={config.use_stream_response})"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        logging.getLogger("overstats").info("Server stopped")


if __name__ == "__main__":
    main()

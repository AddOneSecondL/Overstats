from __future__ import annotations

import logging

if __package__:
    from .runtime_logging import configure_logging
else:
    from runtime_logging import configure_logging

if __name__ == "__main__":
    configure_logging()

try:
    from overstats.config import get_api_config
    from overstats.src import create_server
except ModuleNotFoundError:
    from config import get_api_config
    from src import create_server


def main() -> None:
    config = get_api_config()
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

"""Launch the optional local MCP service alongside an existing Overstats API."""
import argparse
import os

from overstats_mcp.client import DEFAULT_URL, OverstatsClient
from overstats_mcp.server import create_mcp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.getenv("OVERSTATS_BASE_URL", DEFAULT_URL),
                        help="Overstats HTTP root, default %(default)s")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    parser.add_argument("--port", type=int, default=18081, help="Loopback MCP port for streamable-http")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("端口须在 1 到 65535 之间。")
    server = create_mcp(OverstatsClient(args.base_url), port=args.port)
    server.run(transport=args.transport)


if __name__ == "__main__":
    main()

from __future__ import annotations

import argparse

import uvicorn

from .app import create_app
from .config import load_config


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="Run the CoinHelm API")
    result.add_argument("--config", required=True, help="Path to the CoinHelm TOML configuration")
    result.add_argument("--frontend-dir", help="Optional built frontend directory")
    result.add_argument('--skip-binance-preflight', action='store_true',
                        help='Do not run Binance account checks or stream probes at API startup')
    return result


def main() -> None:
    args = parser().parse_args()
    config = load_config(args.config)
    uvicorn.run(
        create_app(config, frontend_dir=args.frontend_dir, binance_preflight=not args.skip_binance_preflight),
        host=config.http.host,
        port=config.http.port,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()

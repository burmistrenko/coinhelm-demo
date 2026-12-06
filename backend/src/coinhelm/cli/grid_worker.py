from __future__ import annotations

import argparse

from coinhelm.config import load_config
from coinhelm.grid_worker import GridWorker


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the dedicated CoinHelm Grid worker")
    parser.add_argument("--config", required=True)
    parser.add_argument("--poll-seconds", type=float, default=2.0)
    args = parser.parse_args()
    GridWorker(load_config(args.config)).run_forever(max(0.5, args.poll_seconds))


if __name__ == "__main__":
    main()

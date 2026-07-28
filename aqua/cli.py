"""Command line interface of AQUA."""
from __future__ import annotations

import argparse
import sys
import traceback

from . import stages  # noqa: F401  pylint: disable=unused-import  (registers the stages)
from .config import Config, ConfigError
from .logger import configure, get_logger
from .pipeline import Context, Pipeline, available_stages


def build_parser() -> argparse.ArgumentParser:
    """Define the AQUA command line."""
    parser = argparse.ArgumentParser(
        prog="aqua",
        description="AQUA - A QUality Assurance framework for ALICE MC productions.",
    )
    parser.add_argument("config", help="Path to the YAML configuration file.")
    parser.add_argument(
        "--only", nargs="+", metavar="STAGE", default=None,
        help=f"Run only these stages. Available: {', '.join(available_stages())}",
    )
    parser.add_argument("--skip", nargs="+", metavar="STAGE", default=None, help="Skip these stages.")
    parser.add_argument(
        "--runs", nargs="+", type=int, default=None, metavar="RUN",
        help="Override the run selection of the configuration.",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Resolve the configuration and list what would be done, without touching the Grid data.",
    )
    parser.add_argument(
        "--reuse", action="store_true",
        help="Reuse the AnalysisResults.root files already on disk instead of re-running the "
             "O2 topologies: redraws the figures of a campaign that has already run.",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Print debug messages.")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point: build the pipeline from the configuration and run it."""
    args = build_parser().parse_args(argv)

    try:
        config = Config.from_file(args.config)
        label = str(config.get("label", "aqua"))
        base_dir = config.path("output_directory")

        configure(
            level="DEBUG" if args.verbose else "INFO",
            logfile=None if args.dry_run else base_dir / "aqua.log",
        )
        log = get_logger("main")
        log.info("AQUA campaign '%s'", label)
        log.info("Configuration: %s", args.config)
        log.info("Output directory: %s", base_dir)

        runs = config.section("runs")
        ctx = Context(
            label=label,
            base_dir=base_dir,
            run_list=args.runs if args.runs is not None else runs.get("list", None),
            max_runs=runs.int_or_none("max", None),
            dry_run=args.dry_run,
            reuse=args.reuse,
        )

        Pipeline.from_config(config, ctx, only=args.only, skip=args.skip).run()

    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except Exception as exc:  # pylint: disable=broad-except
        # A configuration mistake is the user's, anything else is a bug: show
        # where it happened rather than a message with no context.
        traceback.print_exc()
        print(f"AQUA failed: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())

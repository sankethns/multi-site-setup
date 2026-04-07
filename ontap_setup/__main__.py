"""CLI entry point — allows ``python -m ontap_setup``."""

from __future__ import annotations

import argparse
import logging
import sys

import urllib3
import yaml

from .config import SetupConfig
from .helpers import LOG, get_active_sites
from .phases import PHASE_REGISTRY

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="ONTAP Multi-Site Automation Script",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "-c", "--config",
        required=True,
        help="Path to YAML configuration file",
    )
    parser.add_argument(
        "-l", "--log-level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        default="INFO",
        help="Logging level (default: INFO)",
    )
    parser.add_argument(
        "--skip-validation",
        action="store_true",
        help="Skip the end-to-end validation phase",
    )
    parser.add_argument(
        "--phase",
        type=str,
        default=None,
        help=(
            "Run only the specified phase. "
            f"Available: {', '.join(name for name, _ in PHASE_REGISTRY)}"
        ),
    )

    args = parser.parse_args()

    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    LOG.info("Loading configuration from %s", args.config)
    with open(args.config, "r") as f:
        raw = yaml.safe_load(f)

    try:
        cfg = SetupConfig(**raw)
    except Exception as exc:
        LOG.error("Configuration validation failed: %s", exc)
        sys.exit(1)

    LOG.info("Setup type: %s", cfg.setup_type)
    LOG.info(
        "Sites: %s",
        ", ".join(label for label, _ in get_active_sites(cfg)),
    )

    if args.phase:
        phase_names = [name for name, _ in PHASE_REGISTRY]
        if args.phase not in phase_names:
            LOG.error(
                "Unknown phase '%s'. Available: %s",
                args.phase, ", ".join(phase_names),
            )
            sys.exit(1)
        phases_to_run = [(n, f) for n, f in PHASE_REGISTRY if n == args.phase]
    else:
        phases_to_run = [
            (n, f) for n, f in PHASE_REGISTRY
            if not (args.skip_validation and n == "e2e_validation")
        ]

    for phase_name, phase_func in phases_to_run:
        LOG.info(">>> Starting phase: %s", phase_name)
        try:
            phase_func(cfg)
        except SystemExit:
            raise
        except Exception as exc:
            LOG.error(
                "Phase '%s' failed with error: %s", phase_name, exc, exc_info=True
            )
            LOG.error("Stopping execution — fix the issue and re-run with --phase %s", phase_name)
            sys.exit(1)
        LOG.info("<<< Phase '%s' completed successfully", phase_name)

    LOG.info("All phases completed successfully!")


if __name__ == "__main__":
    main()

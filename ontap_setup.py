#!/usr/bin/env python3
"""Backward-compatible entry point — delegates to the ontap_setup package.

Usage is unchanged:
    python ontap_setup.py -c config.yaml
    python -m ontap_setup -c config.yaml
"""

from ontap_setup.__main__ import main

if __name__ == "__main__":
    main()

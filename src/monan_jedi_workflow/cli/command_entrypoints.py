"""Public standalone commands installed by the monan-jedi-workflow package.

These are independent CLI entry points, not subcommands of a wrapper binary.
The existing domain app and scientific PBS implementations remain unchanged.
"""
from __future__ import annotations

import sys


def experiment() -> int:
    from monan_jedi_workflow.cli.unified_cli import _experiment
    return _experiment(list(sys.argv[1:]))


def wps() -> int:
    from monan_jedi_workflow.cli.cli_frontend import main
    args = list(sys.argv[1:])
    if args and args[0] in {"-h", "--help"}:
        print("Usage: wps {prepare|run|validate} CONFIG_DIR --cycle UTC")
        return 0
    if not args or args[0] not in {"prepare", "run", "validate"}:
        print("Usage: wps {prepare|run|validate} CONFIG_DIR --cycle UTC", file=sys.stderr)
        return 2
    return main(["wps-" + args[0], *args[1:]])


def diagnostic() -> int:
    from monan_jedi_workflow.cli.platform_cli import main
    return main("diagnostics", list(sys.argv[1:]))


def diagnose() -> int:
    from monan_jedi_workflow.diagnostics.diagnostics import main
    return main(list(sys.argv[1:]))

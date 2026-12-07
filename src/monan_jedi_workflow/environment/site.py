"""Site-specific environment rendering utilities.

This module keeps site configuration in YAML and renders the shell block that
must run inside the PBS job. Python does not load environment modules into the
current process; it only generates an auditable shell snippet for the job script.
"""

from __future__ import annotations

import json
import os
import re
import warnings
from pathlib import Path
from typing import Any

import yaml

from monan_jedi_workflow.configuration.config import require_key

_ENV_REFERENCE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")


def runtime_contract_context(
    install_root: str | Path,
    stack_root: str | Path,
    *,
    allow_legacy: bool = False,
) -> dict[str, str]:
    """Resolve stack settings from the MONAN-JEDI ecosystem contract v2.

    Maintained paths require a valid installed v2 manifest. The legacy JACI
    fallback is available only to callers that explicitly opt in while reading
    an old site profile.
    """
    install = Path(install_root)
    stack = Path(stack_root)
    manifest = install / "share" / "monan-jedi" / "install-manifest.json"
    if not manifest.is_file():
        if not allow_legacy:
            raise ValueError(
                "MONAN-JEDI install does not publish ecosystem contract v2: "
                f"{manifest}. Reinstall/update MONAN-JEDI before using maintained "
                "workflow cases."
            )
        env_name = os.environ.get("STACK_ENV_NAME")
        env_module = os.environ.get("STACK_ENV_MODULE")
        site_setup = os.environ.get("STACK_SITE_SETUP")
        if not env_name or not env_module or not site_setup:
            raise ValueError(
                "Legacy site profile has no runtime contract v2. Explicitly set "
                "STACK_ENV_NAME, STACK_ENV_MODULE and STACK_SITE_SETUP, or migrate "
                "to a current MONAN-JEDI installation."
            )
        warnings.warn(
            "Legacy site profile is using explicitly supplied stack identity. "
            "This compatibility path is deprecated; migrate to the installed "
            "MONAN-JEDI runtime contract v2.",
            DeprecationWarning,
            stacklevel=2,
        )
        module_root = os.environ.get("STACK_MODULE_ROOT")
        if not module_root:
            module_root = str(stack / "envs" / env_name / "modules")
        return {
            "stack_env_name": env_name,
            "stack_env_module": env_module,
            "stack_site_setup": site_setup,
            "stack_module_root": module_root,
        }
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Invalid MONAN-JEDI runtime contract: {manifest}: {error}") from error

    if not isinstance(payload, dict):
        raise ValueError("MONAN-JEDI runtime contract root must be a JSON object.")
    if payload.get("schema_version") != 2:
        raise ValueError(
            "MONAN-JEDI runtime manifest schema_version must be 2."
        )
    if payload.get("ecosystem_contract_version") != 2:
        raise ValueError(
            "MONAN-JEDI installation does not provide ecosystem contract v2; "
            "reinstall the producer before using maintained workflow cases."
        )
    if payload.get("contract") != "monan-jedi-runtime-v2":
        raise ValueError("Unsupported MONAN-JEDI runtime contract identifier.")
    if payload.get("public_anchors") != ["MONAN_JEDI_INSTALL_ROOT", "STACK_ROOT"]:
        raise ValueError("Unexpected MONAN-JEDI runtime contract public anchors.")

    settings = payload.get("stack")
    if not isinstance(settings, dict):
        raise ValueError("MONAN-JEDI runtime contract has no stack block.")
    for key in ("env_name", "env_module", "site_setup", "module_root_template"):
        if not isinstance(settings.get(key), str) or not settings[key]:
            raise ValueError(f"Runtime contract stack.{key} must be a non-empty string.")

    module_root = stack / settings["module_root_template"].format(
        env_name=settings["env_name"]
    )
    return {
        "stack_env_name": settings["env_name"],
        "stack_env_module": settings["env_module"],
        "stack_site_setup": settings["site_setup"],
        "stack_module_root": str(module_root),
    }


def _quote_shell(value: Any) -> str:
    """Return a safely double-quoted shell value for simple site settings."""
    text = str(value)
    return '"' + text.replace('"', '\\"') + '"'


def _export(name: str, value: Any) -> str:
    return f"export {name}={_quote_shell(value)}"


def _expand_environment(value: Any, path: str = "") -> Any:
    """Expand explicit shell variables in the declarative site configuration."""
    if isinstance(value, dict):
        return {
            str(key): _expand_environment(item, f"{path}.{key}" if path else str(key))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            _expand_environment(item, f"{path}[{index}]")
            for index, item in enumerate(value)
        ]
    if not isinstance(value, str):
        return value
    expanded = os.path.expandvars(value)
    match = _ENV_REFERENCE.search(expanded)
    if match is not None:
        name = match.group(1) or match.group(2)
        raise ValueError(
            f"Undefined environment variable in site configuration at {path}: {name}"
        )
    return expanded


def load_site_config(path: str | Path) -> dict[str, Any]:
    """Load a site YAML and resolve its explicitly referenced environment anchors."""
    site_path = Path(path)
    if not site_path.is_file():
        raise FileNotFoundError(f"Site configuration file not found: {site_path}")
    with site_path.open() as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise TypeError(f"Site configuration must be a mapping: {site_path}")
    return _expand_environment(data)


def render_site_environment_block(path: str | Path) -> str:
    """Render a PBS shell block from a site YAML configuration."""
    config = load_site_config(path)

    site = require_key(config, "site", "site.yaml")
    stack = config.get("stack", {})
    jedi = require_key(config, "jedi", "site.yaml")
    mpi = config.get("mpi", {})
    runtime = config.get("runtime", {})

    lines: list[str] = [
        "# ---- site environment ----",
        _export("MONAN_SITE", require_key(site, "name", "site.yaml site")),
    ]

    optional_site_exports = {
        "workspace": "MONAN_JACI_WORKSPACE",
        "workflow_root": "MONAN_WORKFLOW_ROOT",
        "work_root": "MONAN_WORK_ROOT",
        "scratch": "MONAN_SCRATCH",
        "data_root": "MONAN_DATA_ROOT",
        "external_data_root": "MONAN_EXTERNAL_DATA_ROOT",
        "experiment_root": "MONAN_EXPERIMENT_ROOT",
    }
    for key, env_name in optional_site_exports.items():
        if key in site and site[key] is not None:
            lines.append(_export(env_name, site[key]))

    install_root = jedi.get("install_root")
    legacy_bundle = jedi.get("mpas_bundle_build")
    using_legacy_bundle = install_root is None and legacy_bundle is not None
    if install_root is None:
        if legacy_bundle is None:
            raise KeyError("site.yaml jedi.install_root is required")
        warnings.warn(
            "jedi.mpas_bundle_build is deprecated; use jedi.install_root",
            DeprecationWarning,
            stacklevel=2,
        )
        install_root = legacy_bundle
    variational_exe = jedi.get(
        "variational_exe",
        str(Path(str(install_root)) / "bin" / "mpasjedi_variational.x"),
    )
    lines.extend(
        [
            _export("MONAN_JEDI_INSTALL_ROOT", install_root),
            _export("MPASJEDI_VARIATIONAL_EXE", variational_exe),
        ]
    )
    if legacy_bundle is not None:
        lines.append(_export("MPAS_BUNDLE_BUILD", legacy_bundle))

    if "launcher" in mpi:
        lines.append(_export("MPI_LAUNCHER", mpi["launcher"]))
    if "tasks_flag" in mpi:
        lines.append(_export("MPI_TASKS_FLAG", mpi["tasks_flag"]))

    if stack.get("load", False):
        stack_root = require_key(stack, "root", "site.yaml stack")
        contract = runtime_contract_context(
            install_root,
            stack_root,
            allow_legacy=using_legacy_bundle,
        )

        for key, derived_key in (
            ("env_name", "stack_env_name"),
            ("env_module", "stack_env_module"),
            ("module_root", "stack_module_root"),
        ):
            explicit = stack.get(key)
            if explicit is not None and str(explicit) != contract[derived_key]:
                warnings.warn(
                    f"site.yaml stack.{key} is deprecated and differs from the "
                    "installed runtime contract; the installed contract wins.",
                    DeprecationWarning,
                    stacklevel=2,
                )

        stack_env_name = contract["stack_env_name"]
        stack_module_root = contract["stack_module_root"]
        stack_env_module = contract["stack_env_module"]
        stack_site_setup = str(
            Path(str(stack_root)) / contract["stack_site_setup"]
        )

        lines.append(_export("MONAN_LOAD_STACK", "true"))
        lines.append(_export("STACK_ROOT", stack_root))
        if stack_env_name:
            lines.append(_export("STACK_ENV_NAME", stack_env_name))
        lines.append(_export("STACK_MODULE_ROOT", stack_module_root))
        lines.append(_export("STACK_ENV_MODULE", stack_env_module))
        lines.append(_export("STACK_SITE_SETUP", stack_site_setup))

        lines.extend(
            [
                "",
                "module purge",
                "case \"$-\" in",
                "  *u*) monan_had_nounset=1 ;;",
                "  *) monan_had_nounset=0 ;;",
                "esac",
                "set +u",
                "[[ -d \"${STACK_ROOT}\" ]] || { echo \"[ERROR] STACK_ROOT not found: ${STACK_ROOT}\" >&2; exit 1; }",
                "[[ -d \"${STACK_MODULE_ROOT}\" ]] || { echo \"[ERROR] STACK_MODULE_ROOT not found: ${STACK_MODULE_ROOT}\" >&2; exit 1; }",
                "[[ -f \"${STACK_SITE_SETUP}\" ]] || { echo \"[ERROR] STACK_SITE_SETUP not found: ${STACK_SITE_SETUP}\" >&2; exit 1; }",
                "monan_previous_dir=\"$(pwd)\"",
                "cd \"${STACK_ROOT}\"",
                "source \"${STACK_SITE_SETUP}\"",
                "module use \"${STACK_MODULE_ROOT}\"",
                "module load \"${STACK_ENV_MODULE}\"",
            ]
        )
        if runtime.get("unload_anaconda", True):
            lines.extend(
                [
                    "module unload anaconda/24.1.2 >/dev/null 2>&1 || true",
                    "module unload anaconda >/dev/null 2>&1 || true",
                    "hash -r 2>/dev/null || true",
                ]
            )
        lines.extend(
            [
                "cd \"${monan_previous_dir}\"",
                "if [[ \"${monan_had_nounset}\" == \"1\" ]]; then set -u; else set +u; fi",
                "unset monan_had_nounset monan_previous_dir",
            ]
        )

    lines.extend(
        [
            "export PATH=\"${MONAN_JEDI_INSTALL_ROOT}/bin:${PATH}\"",
            "export LD_LIBRARY_PATH=\"${MONAN_JEDI_INSTALL_ROOT}/lib:${LD_LIBRARY_PATH:-}\"",
        ]
    )

    if runtime.get("validate_python", False):
        expected_abi = runtime.get("expected_python_abi")
        if expected_abi:
            lines.extend(
                [
                    "python3 - <<'PY'",
                    "import sys",
                    f"expected = {expected_abi!r}",
                    "actual = f'{sys.version_info.major}.{sys.version_info.minor}'",
                    "if actual != expected:",
                    "    raise SystemExit(f'wrong Python ABI: expected {expected}, got {actual}')",
                    "PY",
                ]
            )

    lines.append("# ---- end site environment ----")
    return "\n".join(lines) + "\n"

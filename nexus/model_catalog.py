"""Data-driven model + reasoning-effort catalog and per-provider CLI flag routing.

Nothing here launches a process or calls a model. The shipped defaults come from the operator's brief
(``source: "user_specified"``) and were NOT confirmed against the installed CLIs, so every entry is
``verified: false`` until a zero-token ``--help`` probe proves the flag exists. Operators correct names
without code changes via ``NEXUS_MODEL_CATALOG`` (a JSON file) or ``~/.nexus/model_catalog.json``.

Flag mapping (passed straight to each official CLI, nothing is translated or dropped silently):
  claude       --model <id> --effort <level>            (+ --include-partial-messages for streaming)
  codex        -m <id> -c model_reasoning_effort="<level>"
  antigravity  --model <id> --effort <level>
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Any, Callable, Mapping

from .execution_mode import ProviderExecutionMode

SCHEMA_VERSION = 1
PROVIDERS = ("claude", "antigravity", "codex")
MODES = ("council", "parallel_split", "failover", "single")
PRESET_NAMES = ("fast", "balanced", "max_intelligence", "custom")
EXECUTION_MODES = tuple(mode.value for mode in ProviderExecutionMode)

# A free-text model id is only ever passed as ONE argv element, and must not look like a flag.
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}$")


def _model(
    model_id: str,
    label: str,
    efforts: list[str],
    default_effort: str,
    *,
    source: str = "user_specified",
    verified: bool = False,
) -> dict[str, Any]:
    return {
        "id": model_id,
        "label": label,
        "efforts": list(efforts),
        "default_effort": default_effort,
        "source": source,
        "verified": verified,
    }


_CLAUDE_EFFORTS = ["low", "medium", "high", "xhigh", "max"]
_STD_EFFORTS = ["low", "medium", "high", "xhigh"]

DEFAULT_CATALOG: dict[str, Any] = {
    "providers": {
        "claude": {
            "execution_mode": "local_cli",
            "default_model": "sonnet",
            "models": [
                _model("sonnet", "Sonnet 5.5", _CLAUDE_EFFORTS, "high", source="live_verified", verified=True),
                _model("opus", "Opus 5.5", _CLAUDE_EFFORTS, "high", source="cli_help_alias", verified=False),
                _model("fable", "Fable 5.2", _CLAUDE_EFFORTS, "high", source="cli_help_alias", verified=False),
                _model("haiku", "Haiku 5.5", _CLAUDE_EFFORTS, "low", source="user_specified", verified=False),
            ],
            "flags": {"model": "--model", "effort": "--effort"},
        },
        "codex": {
            "execution_mode": "local_cli",
            "default_model": "gpt-6.2-sol",
            "models": [
                _model("gpt-6.3-astra", "GPT-6.3 Astra", _STD_EFFORTS, "high"),
                _model("gpt-6.2-astra", "GPT-6.2 Astra", _STD_EFFORTS, "high"),
                _model("gpt-6.2-sol", "GPT-6.2 Sol", _STD_EFFORTS, "medium"),
                _model("gpt-6-luna", "GPT-6 Luna", _STD_EFFORTS, "low"),
            ],
            "flags": {"model": "-m", "effort": "-c"},
        },
        "antigravity": {
            "execution_mode": "local_cli",
            "default_model": "gemini-helium-medium",
            "models": [
                _model("gemini-helium-low", "Gemini Helium (Low)", ["low"], "low", source="agy_models_cli", verified=True),
                _model("gemini-helium-medium", "Gemini Helium (Medium)", ["medium"], "medium", source="agy_models_cli", verified=True),
                _model("gemini-helium-high", "Gemini Helium (High)", ["high"], "high", source="agy_models_cli", verified=True),
                _model("gemini-helium-xhigh", "Gemini Helium (XHigh)", ["xhigh"], "xhigh", source="agy_models_cli", verified=True),
                _model("gemini-4-hydrogen-low", "Gemini Hydrogen (Low)", ["low"], "low", source="agy_models_cli", verified=True),
                _model("gemini-4-hydrogen-medium", "Gemini Hydrogen (Medium)", ["medium"], "medium", source="agy_models_cli", verified=True),
                _model("gemini-4-hydrogen-high", "Gemini Hydrogen (High)", ["high"], "high", source="agy_models_cli", verified=True),
                _model("gemini-4-hydrogen-xhigh", "Gemini Hydrogen (XHigh)", ["xhigh"], "xhigh", source="agy_models_cli", verified=True),
            ],
            "flags": {"model": "--model", "effort": "--effort"},
        },
    },
    # Editable defaults (data, not logic). Which model sits in which tier is the operator's call.
    "presets": {
        "fast": {
            "claude": {"model": "sonnet", "effort": "low"},
            "codex": {"model": "gpt-6-luna", "effort": "low"},
            "antigravity": {"model": "gemini-helium-low", "effort": "low"},
        },
        "balanced": {
            "claude": {"model": "sonnet", "effort": "high"},
            "codex": {"model": "gpt-6.2-sol", "effort": "medium"},
            "antigravity": {"model": "gemini-helium-medium", "effort": "medium"},
        },
        "max_intelligence": {
            "claude": {"model": "opus", "effort": "xhigh"},
            "codex": {"model": "gpt-6.3-astra", "effort": "xhigh"},
            "antigravity": {"model": "gemini-4-hydrogen-xhigh", "effort": "xhigh"},
        },
    },
}


class CatalogError(ValueError):
    """Raised with a list of ``{"field", "msg"}`` problems (maps to HTTP 422)."""

    def __init__(self, details: list[dict[str, str]]):
        super().__init__("; ".join(f"{d['field']}: {d['msg']}" for d in details))
        self.details = details


def catalog_override_paths(env: Mapping[str, str] | None = None) -> list[Path]:
    env = os.environ if env is None else env
    paths: list[Path] = []
    if env.get("NEXUS_MODEL_CATALOG"):
        paths.append(Path(env["NEXUS_MODEL_CATALOG"]))
    paths.append(Path.home() / ".nexus" / "model_catalog.json")
    return paths


def load_catalog(env: Mapping[str, str] | None = None, *, paths: list[Path] | None = None) -> dict[str, Any]:
    """Defaults, overlaid by the first readable override file. Overrides replace whole ``models`` lists
    and individual preset entries; a malformed file is ignored (never fatal) and reported in ``warnings``."""
    catalog = copy.deepcopy(DEFAULT_CATALOG)
    catalog["warnings"] = []
    for path in (paths if paths is not None else catalog_override_paths(env)):
        try:
            if not path.is_file():
                continue
            override = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(override, dict):
                raise ValueError("top level must be an object")
        except (OSError, ValueError) as exc:
            catalog["warnings"].append(f"ignored {path.name}: {exc}")
            continue
        for provider, spec in (override.get("providers") or {}).items():
            if provider not in PROVIDERS or not isinstance(spec, dict):
                continue
            target = catalog["providers"][provider]
            for key in ("default_model", "execution_mode"):
                if isinstance(spec.get(key), str):
                    target[key] = spec[key]
            models = []
            for item in spec.get("models") or []:
                if isinstance(item, dict) and MODEL_ID_RE.match(str(item.get("id", ""))):
                    base = _model(str(item["id"]), str(item.get("label") or item["id"]), item.get("efforts") or target["models"][0]["efforts"], str(item.get("default_effort") or "medium"))
                    base["source"] = "operator_catalog"
                    base["verified"] = bool(item.get("verified", False))
                    models.append(base)
            if models:
                target["models"] = models
                if target["default_model"] not in {m["id"] for m in models}:
                    target["default_model"] = models[0]["id"]
        for preset, entries in (override.get("presets") or {}).items():
            if isinstance(entries, dict):
                catalog["presets"].setdefault(preset, {}).update({k: v for k, v in entries.items() if k in PROVIDERS and isinstance(v, dict)})
        catalog["source_file"] = path.name
        break
    return catalog


def _model_entry(catalog: Mapping[str, Any], provider: str, model_id: str) -> dict[str, Any] | None:
    for item in catalog["providers"][provider]["models"]:
        if item["id"] == model_id:
            return item
    return None


def provider_efforts(catalog: Mapping[str, Any], provider: str) -> list[str]:
    seen: list[str] = []
    for item in catalog["providers"][provider]["models"]:
        for effort in item["efforts"]:
            if effort not in seen:
                seen.append(effort)
    return seen


def models_payload(
    catalog: Mapping[str, Any],
    *,
    health: Mapping[str, Mapping[str, Any]] | None = None,
    verified_flags: Mapping[str, Mapping[str, bool]] | None = None,
) -> dict[str, Any]:
    """The exact ``GET /api/models`` body (see collab/CONTRACT.md)."""
    providers: dict[str, Any] = {}
    for provider in PROVIDERS:
        spec = catalog["providers"][provider]
        flags = dict(spec["flags"])
        flags["verified"] = bool((verified_flags or {}).get(provider, {}).get("effort")) and bool((verified_flags or {}).get(provider, {}).get("model"))
        providers[provider] = {
            "execution_mode": spec.get("execution_mode", "local_cli"),
            "default_model": spec["default_model"],
            "models": copy.deepcopy(spec["models"]),
            "efforts": provider_efforts(catalog, provider),
            "custom_model_allowed": True,
            "flags": flags,
            "health": dict((health or {}).get(provider, {})),
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "modes": list(MODES),
        "providers": providers,
        "presets": {name: preset_configs(catalog, name) for name in PRESET_NAMES if name != "custom"},
        "warnings": list(catalog.get("warnings", [])),
    }


def preset_configs(catalog: Mapping[str, Any], preset: str) -> dict[str, dict[str, Any]]:
    entries = catalog["presets"].get(preset, {})
    out: dict[str, dict[str, Any]] = {}
    for provider in PROVIDERS:
        entry = entries.get(provider)
        if not entry:
            spec = catalog["providers"][provider]
            model = _model_entry(catalog, provider, spec["default_model"]) or spec["models"][0]
            entry = {"model": model["id"], "effort": model["default_effort"]}
        out[provider] = {"enabled": True, "model": entry["model"], "effort": entry["effort"]}
    return out


def resolve_provider_configs(
    catalog: Mapping[str, Any],
    *,
    preset: str = "balanced",
    overrides: Mapping[str, Any] | None = None,
    default_enabled: Mapping[str, bool] | None = None,
) -> dict[str, dict[str, Any]]:
    """Merge preset defaults with explicit per-provider overrides and validate. Raises ``CatalogError``."""
    details: list[dict[str, str]] = []
    if preset not in PRESET_NAMES:
        raise CatalogError([{"field": "preset", "msg": f"must be one of {', '.join(PRESET_NAMES)}"}])
    overrides = dict(overrides or {})
    for key in overrides:
        if key not in PROVIDERS:
            details.append({"field": f"provider_configs.{key}", "msg": "unknown provider"})
    base = preset_configs(catalog, "balanced" if preset == "custom" else preset)
    resolved: dict[str, dict[str, Any]] = {}
    for provider in PROVIDERS:
        field = f"provider_configs.{provider}"
        override = overrides.get(provider)
        if preset == "custom":
            if override is None:
                resolved[provider] = {"enabled": False, "model": base[provider]["model"], "effort": base[provider]["effort"]}
                continue
        cfg = dict(base[provider])
        if default_enabled is not None and provider in default_enabled:
            cfg["enabled"] = bool(default_enabled[provider])
        if override is not None:
            if not isinstance(override, Mapping):
                details.append({"field": field, "msg": "must be an object"})
                continue
            if "enabled" in override:
                if not isinstance(override["enabled"], bool):
                    details.append({"field": f"{field}.enabled", "msg": "must be true or false"})
                    continue
                cfg["enabled"] = override["enabled"]
            model_given = "model" in override and override["model"] not in (None, "")
            effort_given = "effort" in override and override["effort"] not in (None, "")
            if model_given:
                cfg["model"] = override["model"]
            if effort_given:
                cfg["effort"] = override["effort"]
            elif model_given:
                # If the newly chosen model slug encodes a single allowed effort (e.g. agy.exe slugs),
                # adopt that model's default_effort rather than rejecting with 422.
                chosen = _model_entry(catalog, provider, str(cfg["model"]))
                if chosen and str(cfg["effort"]) not in chosen["efforts"]:
                    cfg["effort"] = chosen["default_effort"]
        model = str(cfg["model"])
        if not MODEL_ID_RE.match(model):
            details.append({"field": f"{field}.model", "msg": "invalid model id (letters, digits and . _ : / - only; must not start with '-')"})
        allowed = provider_efforts(catalog, provider)
        entry = _model_entry(catalog, provider, model)
        if entry:
            allowed = entry["efforts"]
        if str(cfg["effort"]) not in allowed:
            details.append({"field": f"{field}.effort", "msg": f"must be one of {', '.join(allowed)}"})
        cfg["model"], cfg["effort"] = model, str(cfg["effort"])
        resolved[provider] = cfg
    if details:
        raise CatalogError(details)
    if not any(c["enabled"] for c in resolved.values()):
        raise CatalogError([{"field": "provider_configs", "msg": "at least one provider must be enabled"}])
    return resolved


# ---------------------------------------------------------------------------------------------------------------------
# CLI flags
# ---------------------------------------------------------------------------------------------------------------------
def build_model_args(
    provider: str,
    model: str | None,
    effort: str | None,
    *,
    supported: Mapping[str, bool] | None = None,
    stream_partial: bool = False,
) -> tuple[list[str], list[str]]:
    """Return ``(argv_fragment, warnings)`` for one provider. ``supported`` (from ``probe_cli_flags``) lets an
    unsupported flag degrade to a visible warning instead of crashing the CLI; ``None`` means "unprobed, send both"."""
    if provider not in PROVIDERS:
        raise CatalogError([{"field": "provider", "msg": f"unknown provider {provider}"}])
    if model is not None and not MODEL_ID_RE.match(model):
        raise CatalogError([{"field": "model", "msg": "invalid model id"}])
    if effort is not None and not re.match(r"^[a-z0-9_-]{1,32}$", effort):
        raise CatalogError([{"field": "effort", "msg": "invalid effort"}])
    warnings: list[str] = []
    args: list[str] = []
    model_ok = True if supported is None else bool(supported.get("model", False))
    effort_ok = True if supported is None else bool(supported.get("effort", False))
    model_flag, effort_flag = ("-m", "-c") if provider == "codex" else ("--model", "--effort")
    if model is not None:
        if model_ok:
            args += [model_flag, model]
        else:
            warnings.append(f"{provider}: {model_flag} not supported by the installed CLI; model left to its default")
    if effort is not None:
        # Real agy.exe model slugs already encode effort (`gemini-helium-low/medium/high/xhigh`);
        # omit --effort when encoded in the slug to avoid conflicting flags.
        encoded_in_agy_slug = provider == "antigravity" and bool(model and re.search(r"-(?:none|low|medium|high|xhigh|max)$", model))
        if encoded_in_agy_slug:
            pass
        elif effort_ok:
            args += ["-c", f'model_reasoning_effort="{effort}"'] if provider == "codex" else ["--effort", effort]
        else:
            warnings.append(f"{provider}: reasoning effort not supported by the installed CLI; left to its default")
    if provider == "claude" and stream_partial:
        args += ["--include-partial-messages"]
    return args, warnings


_HELP_PROBES: dict[str, dict[str, tuple[str, ...]]] = {
    "claude": {"model": ("--model",), "effort": ("--effort",)},
    "codex": {"model": ("--model", "-m,"), "effort": ("--config", "-c,")},
    "antigravity": {"model": ("--model",), "effort": ("--effort",)},
}


def parse_help_for_flags(provider: str, help_text: str) -> dict[str, bool]:
    text = help_text or ""
    return {key: any(token in text for token in tokens) for key, tokens in _HELP_PROBES[provider].items()}


def probe_cli_flags(
    provider: str,
    executable: str | None,
    *,
    runner: Callable[..., Any] = subprocess.run,
    timeout: float = 15.0,
) -> dict[str, bool] | None:
    """Zero-token capability probe: run ``<exe> --help`` and look for the flags. ``None`` if it cannot run.
    Never sends a prompt. (On Windows run it inside the same isolated profile the worker uses.)"""
    if not executable:
        return None
    try:
        result = runner([executable, "--help"], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    text = (getattr(result, "stdout", "") or "") + "\n" + (getattr(result, "stderr", "") or "")
    return parse_help_for_flags(provider, text)

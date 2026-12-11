"""fleetguard.toml loading with defaults."""
from __future__ import annotations

import copy
import tomllib
from pathlib import Path

DEFAULTS = {
    "fleet": {"name": "my-fleet", "goal": "", "scope": "", "rules": [], "policy_rev": "1"},
    "sources": {
        "claude_code": {"enabled": True, "glob": "~/.claude/projects/**/*.jsonl", "start": "end"},
        "codex": {"enabled": True, "glob": "~/.codex/sessions/**/*.jsonl", "start": "end"},
        "git": {"enabled": False, "repos": [], "refs": ["HEAD"]},
        "memory": {"enabled": True, "paths": []},
        "jsonl": {"enabled": True, "paths": [], "start": "end"},
    },
    "prefilter": {"extra_patterns": [], "protected_paths": []},
    "model": {"backend": "claude-cli", "model": "haiku", "command": "", "base_url": "", "api_key_env": "",
              "price_in_per_m": 1.0, "price_out_per_m": 5.0, "max_output_tokens": 1500, "timeout": 300},
    "fleet_prices": {"input_per_m": 15.0, "cache_read_per_m": 1.5, "cache_write_per_m": 18.75, "output_per_m": 75.0},
    "budget": {"max_usd_per_day": 2.0, "share_of_fleet": 0.001},
    "guardian": {"batch_tokens": 6000},
    "steward": {"mode": "propose", "max_chars": 60000, "max_holds_per_hour": 5},
    "on_alert": [],
}


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


class Config(dict):
    path: Path
    state_dir: Path

    def __getattr__(self, k):  # cfg.model -> section dict
        try:
            return self[k]
        except KeyError as e:
            raise AttributeError(k) from e


def load(path) -> Config:
    path = Path(path).resolve()
    with open(path, "rb") as f:
        data = tomllib.load(f)
    cfg = Config(_merge(copy.deepcopy(DEFAULTS), data))
    for name in ("claude_code", "codex"):
        g = cfg["sources"][name]["glob"]
        if not (isinstance(g, str) or (isinstance(g, list) and all(isinstance(x, str) for x in g))):
            raise ValueError(f"[sources.{name}] glob must be a string or a list of strings")
    if cfg["model"]["backend"] == "codex-cli" and "model" not in data.get("model", {}):
        cfg["model"]["model"] = ""  # no -m: codex uses its own default model
    cfg.path = path
    cfg.state_dir = Path(data.get("state_dir", path.parent / ".fleetguard"))
    return cfg

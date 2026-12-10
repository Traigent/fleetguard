import os
import sys

import pytest

from fleetguard import config as config_mod
from fleetguard import engine

FAKE = os.path.join(os.path.dirname(__file__), "fake_model.py")


def write_cfg(tmp_path, extra="", mem=None, env=""):
    mem = mem if mem is not None else tmp_path / "mem"
    mem.mkdir(exist_ok=True)
    (tmp_path / "fleetguard.toml").write_text(f'''
[fleet]
name = "t"
goal = "ship the demo"
rules = ["respect lease caps"]
[sources.claude_code]
enabled = false
[sources.codex]
enabled = false
[sources.memory]
paths = ["{mem}"]
[model]
backend = "command"
command = "{env}{sys.executable} {FAKE}"
price_in_per_m = 0.0
price_out_per_m = 0.0
{extra}
''')
    return config_mod.load(tmp_path / "fleetguard.toml"), mem


@pytest.fixture
def make(tmp_path):
    def _make(extra="", env=""):
        cfg, mem = write_cfg(tmp_path, extra, env=env)
        return engine.Ctx(cfg), mem
    return _make

"""Reproduce Streamlit 1.56 invalidating an in-flight import, in isolated processes."""
import json
from pathlib import Path
import subprocess
import sys
import tomllib

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_deployment_uses_process_restart_not_hot_module_invalidation():
    settings = tomllib.loads((ROOT / ".streamlit/config.toml").read_text(encoding="utf-8"))
    assert settings["server"]["fileWatcherType"] == "none"


PROBE = r'''
import importlib, importlib.abc, importlib.util, importlib.machinery
import json, os, sys, threading, traceback
from types import SimpleNamespace
from streamlit import config
from streamlit.watcher import local_sources_watcher as watchers

name, mode = sys.argv[1:]
config.set_option("server.fileWatcherType", mode)
watchers.PathWatcher = None
spec = importlib.util.find_spec(name)
path = os.path.realpath(spec.origin)
ready, release = threading.Event(), threading.Event()
result = {}

class PausedLoader(importlib.machinery.SourceFileLoader):
    def exec_module(self, module):
        super().exec_module(module)
        ready.set()
        assert release.wait(10), "probe synchronization timed out"

class Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == name:
            return importlib.util.spec_from_file_location(name, spec.origin,
                loader=PausedLoader(name, spec.origin))

finder = Finder()
sys.meta_path.insert(0, finder)
watcher = watchers.LocalSourcesWatcher(SimpleNamespace(
    main_script_path=os.path.realpath("app.py"), get_pages=lambda: {}))
watcher._register_watcher(path, name)

def load():
    try:
        result["loaded"] = importlib.import_module(name).__name__
    except BaseException as exc:
        result.update(error=type(exc).__name__, key=str(exc),
            frames=[(f.name, f.lineno) for f in traceback.extract_tb(exc.__traceback__)])

thread = threading.Thread(target=load)
try:
    thread.start()
    assert ready.wait(10), "module did not reach import completion"
    result["registered"] = path in watcher._watched_modules
    result["present_before_event"] = name in sys.modules
    # Deterministic delivery of the same callback as a deployment file event.
    # With 'none', no source watcher exists and no callback is dispatched.
    if result["registered"]:
        watcher.on_path_changed(path)
    result["present_after_event"] = name in sys.modules
finally:
    release.set()
    thread.join(10)
    watcher.close()
    sys.meta_path.remove(finder)
assert not thread.is_alive()
if "loaded" in result:
    first = sys.modules[name]
    result["rerun_same_module"] = importlib.import_module(name) is first
print(json.dumps(result))
'''


@pytest.mark.parametrize("name", ["news_evidence", "sec_rate", "result_cache"])
@pytest.mark.parametrize("mode", ["auto", "none"])
def test_real_module_import_and_streamlit_file_event(name, mode):
    process = subprocess.run([sys.executable, "-X", "utf8", "-c", PROBE,
        "stock_lab_core." + name, mode], cwd=ROOT, capture_output=True, text=True,
        encoding="utf-8", timeout=35, check=True)
    result = json.loads(process.stdout.splitlines()[-1])
    assert result["present_before_event"]
    if mode == "auto":
        assert result["registered"] and not result["present_after_event"]
        assert result["error"] == "KeyError"
        assert result["key"] == repr("stock_lab_core." + name)
        assert any(frame[0] == "_load_unlocked" for frame in result["frames"])
    else:
        assert not result["registered"] and result["present_after_event"]
        assert result["loaded"] == "stock_lab_core." + name
        assert result["rerun_same_module"]
        assert "error" not in result

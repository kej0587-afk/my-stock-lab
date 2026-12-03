from stock_lab_core import report_build


def test_stale_registered_modules_detects_changed_file(tmp_path, monkeypatch):
    module_file = tmp_path / "mod.py"
    module_file.write_text("def f(a):\n    return a\n", encoding="utf-8")
    monkeypatch.setattr(report_build, "_LOADED", {})
    monkeypatch.setattr(report_build, "_DISK_HASH_CACHE", {})
    report_build.register_loaded_source("stock_lab_core.mod", str(module_file))

    assert report_build.stale_registered_modules() == []

    module_file.write_text("def f(a, rows=None):\n    return a\n", encoding="utf-8")
    assert report_build.stale_registered_modules() == ["stock_lab_core.mod"]


def test_stale_registered_modules_ignores_missing_or_unrecorded(tmp_path, monkeypatch):
    monkeypatch.setattr(report_build, "_LOADED", {
        "a": {"path": str(tmp_path / "gone.py"), "sha256": "abc"},
        "b": {"path": str(tmp_path / "x.py"), "sha256": "unrecorded"},
    })
    monkeypatch.setattr(report_build, "_DISK_HASH_CACHE", {})
    assert report_build.stale_registered_modules() == []

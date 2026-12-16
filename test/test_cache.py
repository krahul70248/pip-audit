from pathlib import Path

import pretend  # type: ignore
import pytest
from packaging.version import Version
from platformdirs import user_cache_path

import pip_audit._cache as cache
from pip_audit._cache import _get_cache_dir, _get_pip_cache


def test_get_cache_dir(monkeypatch):
    # When we supply a cache directory, always use that
    cache_dir = Path("/tmp/foo/cache_dir")
    assert _get_cache_dir(cache_dir) == cache_dir

    cache_dir = Path("/fake/pip/cache/dir")
    get_pip_cache = pretend.call_recorder(lambda: cache_dir)
    monkeypatch.setattr(cache, "_get_pip_cache", get_pip_cache)

    # When `pip cache dir` works, we use it. In this case, it's mocked.
    assert _get_cache_dir(None, use_pip=True) == cache_dir


def test_get_pip_cache():
    # Actually running `pip cache dir` gets us some path that ends with "http"
    cache_dir = _get_pip_cache()
    assert cache_dir.stem == "http"


def test_get_cache_dir_do_not_use_pip():
    expected = user_cache_path("pip-audit", appauthor=False)

    # Even with None, we never use the pip cache if we're told not to.
    assert _get_cache_dir(None, use_pip=False) == expected


def test_get_cache_dir_pip_disabled_in_environment(monkeypatch):
    monkeypatch.setenv("PIP_NO_CACHE_DIR", "1")

    expected = user_cache_path("pip-audit", appauthor=False)

    # Even with use_pip=True, we avoid pip's cache if the environment tells us to.
    assert _get_cache_dir(None, use_pip=True) == expected


def test_get_cache_dir_old_pip(monkeypatch):
    # Check the case where we have an old `pip`
    monkeypatch.setattr(cache, "_PIP_VERSION", Version("1.0.0"))

    # In this case, we can't query `pip` to figure out where its HTTP cache is
    # Instead, we use `~/.pip-audit-cache`
    cache_dir = _get_cache_dir(None)
    expected = user_cache_path("pip-audit", appauthor=False)
    assert cache_dir == expected


def test_cache_warns_about_old_pip(monkeypatch, cache_dir):
    monkeypatch.setattr(cache, "_PIP_VERSION", Version("1.0.0"))
    logger = pretend.stub(warning=pretend.call_recorder(lambda s: None))
    monkeypatch.setattr(cache, "logger", logger)

    # If we supply a cache directory, we're not relying on finding the `pip` cache so no need to log
    # a warning
    _get_cache_dir(cache_dir)
    assert len(logger.warning.calls) == 0

    # However, if we're not specifying a cache directory, we'll try to call `pip cache dir`. If we
    # have an old `pip`, then we should expect a warning to be logged
    _get_cache_dir(None)
    assert len(logger.warning.calls) == 1


def test_delete_legacy_cache_dir(monkeypatch, tmp_path):
    legacy = tmp_path / "pip-audit-cache"
    legacy.mkdir()
    assert legacy.exists()
    monkeypatch.setattr(cache, "_PIP_AUDIT_LEGACY_INTERNAL_CACHE", legacy)

    _get_cache_dir(None, use_pip=False)
    assert not legacy.exists()


@pytest.mark.parametrize("operation", ["replace", "fsync"])
@pytest.mark.parametrize("initial_value", [None, b"previous value"])
def test_safe_cache_cleans_up_failed_write(monkeypatch, tmp_path, operation, initial_value):
    file_cache = cache._SafeFileCache(tmp_path)
    key = "https://example.invalid/cache-key"
    if initial_value is not None:
        file_cache.set(key, initial_value)
    original_files = sorted(p for p in tmp_path.rglob("*") if p.is_file())
    assert len(original_files) == (0 if initial_value is None else 1)

    def fail(*args, **kwargs):
        raise OSError("simulated cache write failure")

    monkeypatch.setattr(cache.os, operation, fail)
    file_cache.set(key, b"new value")

    assert file_cache.get(key) == initial_value
    assert sorted(p for p in tmp_path.rglob("*") if p.is_file()) == original_files


def test_safe_cache_successful_write_replaces_old_entry(tmp_path):
    file_cache = cache._SafeFileCache(tmp_path)
    key = "https://example.invalid/cache-key"
    file_cache.set(key, b"previous value")
    file_cache.set(key, b"new value")

    assert file_cache.get(key) == b"new value"
    assert len([p for p in tmp_path.rglob("*") if p.is_file()]) == 1


def test_safe_cache_preserves_error_when_temporary_file_disappears(monkeypatch, tmp_path):
    file_cache = cache._SafeFileCache(tmp_path)
    key = "https://example.invalid/cache-key"
    file_cache.set(key, b"previous value")
    original_files = sorted(p for p in tmp_path.rglob("*") if p.is_file())

    def remove_then_fail(source, destination):
        Path(source).unlink()
        raise OSError("simulated replace failure")

    monkeypatch.setattr(cache.os, "replace", remove_then_fail)
    with pytest.raises(OSError, match="simulated replace failure"):
        file_cache._set_impl(key, b"new value")

    assert file_cache.get(key) == b"previous value"
    assert sorted(p for p in tmp_path.rglob("*") if p.is_file()) == original_files

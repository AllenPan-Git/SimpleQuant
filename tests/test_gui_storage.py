import asyncio
import json
import os
from pathlib import Path

import pytest
from nicegui import background_tasks, core
from nicegui.storage import Storage

from gui.storage import enable_windows_storage_retry


@pytest.mark.skipif(os.name != "nt", reason="requires Windows file sharing semantics")
async def test_gui_storage_retries_locked_file(tmp_path, monkeypatch):
    monkeypatch.setattr(Storage, "path", tmp_path)
    storage = Storage()
    path = storage.general.filepath
    path.write_text(json.dumps({"dark": False, "recent": [{"name": "previous report"}]}), encoding="utf-8")
    storage.general.initialize_sync()
    enable_windows_storage_retry(storage)
    assert storage.general["recent"] == [{"name": "previous report"}]
    monkeypatch.setattr(core, "loop", asyncio.get_running_loop())

    original_replace = Path.replace
    permission_errors = []
    with path.open("rb") as locked_file:
        def release_after_first_failure(source, destination):
            try:
                return original_replace(source, destination)
            except PermissionError as error:
                permission_errors.append(error.winerror)
                locked_file.close()
                raise

        monkeypatch.setattr(Path, "replace", release_after_first_failure)
        storage.general["dark"] = True
        await background_tasks.lazy_tasks_running[path.stem]

    assert len(permission_errors) == 1
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "dark": True, "recent": [{"name": "previous report"}],
    }
    assert not path.with_suffix(".json.tmp").exists()


@pytest.mark.skipif(os.name != "nt", reason="requires Windows file sharing semantics")
async def test_gui_storage_reports_persistent_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(Storage, "path", tmp_path)
    storage = Storage()
    enable_windows_storage_retry(storage)
    storage.general["dark"] = False
    path = storage.general.filepath
    monkeypatch.setattr(core, "loop", asyncio.get_running_loop())
    reported_errors = []
    monkeypatch.setattr(core.app, "handle_exception", reported_errors.append)

    with path.open("rb"):
        storage.general["dark"] = True
        with pytest.raises(PermissionError) as failure:
            await background_tasks.lazy_tasks_running[path.stem]

    assert reported_errors == [failure.value]
    assert json.loads(path.read_text(encoding="utf-8")) == {"dark": False}

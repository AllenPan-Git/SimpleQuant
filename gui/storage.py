"""Windows 界面状态文件的持久化。"""

import asyncio
from pathlib import Path

from nicegui import background_tasks, core
from nicegui.helpers import unlink_with_retry_async
from nicegui.persistence import FilePersistentDict, PersistentDict
from nicegui.persistence.serialization import dumps
from nicegui.storage import Storage


class _RetryingFileStorage(FilePersistentDict):
    def __init__(self, original: FilePersistentDict):
        self.filepath = original.filepath
        self.encoding = original.encoding
        self.indent = original.indent
        # NiceGUI 在导入时已经读取旧文件，直接接管现有状态，避免启动时再写一次。
        PersistentDict.__init__(self, data=dict(original), on_change=self.backup)

    def backup(self) -> None:
        if not core.is_loop_running():
            super().backup()
            return
        if not self.filepath.exists():
            if not self:
                return
            self.filepath.parent.mkdir(exist_ok=True)
        temporary = self.filepath.with_name(self.filepath.name + ".tmp")
        background_tasks.create_lazy(self._backup_async(temporary), name=self.filepath.stem)

    @background_tasks.await_on_shutdown
    async def _backup_async(self, temporary: Path) -> None:
        if not self:
            temporary.unlink(missing_ok=True)
            await unlink_with_retry_async(self.filepath, missing_ok=True)
            return

        contents = dumps(self, str(self.filepath), indent=self.indent)
        await asyncio.to_thread(temporary.write_text, contents, encoding=self.encoding)
        for delay in (0.05, 0.1, 0.2, 0.4, None):
            try:
                temporary.replace(self.filepath)
                return
            except FileNotFoundError:
                # NiceGUI 清空存储时可能已删除临时文件。
                return
            except PermissionError as error:
                if delay is None or getattr(error, "winerror", None) not in {5, 32, 33}:
                    raise
                await asyncio.sleep(delay)


def enable_windows_storage_retry(storage: Storage) -> None:
    original = storage.general
    if isinstance(original, FilePersistentDict) and not isinstance(original, _RetryingFileStorage):
        # NiceGUI 的 general 属性只读，替换实例以保留原有页面的读写方式。
        storage._general = _RetryingFileStorage(original)

import uuid
from pathlib import Path

from app.config import Settings


class FileStorage:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def path_for(self, key: str) -> Path:
        # Keys are generated server-side; reject path traversal defensively.
        candidate = (self.root / key).resolve()
        root = self.root.resolve()
        if root not in candidate.parents and candidate != root:
            raise ValueError("Invalid storage key")
        return candidate

    def save_bytes(self, key: str, data: bytes) -> Path:
        path = self.path_for(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
        return path

    def delete(self, key: str | None) -> None:
        if not key:
            return
        try:
            self.path_for(key).unlink(missing_ok=True)
        except ValueError:
            pass


def get_storage(settings: Settings) -> FileStorage:
    return FileStorage(Path(settings.upload_dir))


def new_storage_key(extension: str) -> str:
    return f"{uuid.uuid4()}.{extension}"

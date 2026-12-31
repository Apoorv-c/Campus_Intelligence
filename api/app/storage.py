"""Private document storage for the Admissions Desk (PRD 3, 12.3).

P0 keeps files in a private local folder (api/storage, not in git). The API
serves a file only to a signed-in user with the document.read permission.
A hosted deployment can swap this module for a private object bucket later.
"""

from pathlib import Path

from .config import ROOT, settings

ALLOWED_MIME = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "application/pdf": ".pdf",
}


def storage_dir() -> Path:
    path = Path(settings.document_storage_dir)
    if not path.is_absolute():
        path = ROOT / path
    path.mkdir(parents=True, exist_ok=True)
    return path


def make_key(organization_id: str, application_id: str, document_id: str, mime_type: str) -> str:
    ext = ALLOWED_MIME[mime_type]
    return f"{organization_id}/{application_id}/{document_id}{ext}"


def save_bytes(key: str, data: bytes) -> None:
    target = storage_dir() / key
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def read_path(key: str) -> Path:
    base = storage_dir().resolve()
    target = (base / key).resolve()
    if base not in target.parents:
        raise ValueError("storage key is outside the storage folder")
    return target


def copy_file(source_key: str, target_key: str) -> None:
    data = read_path(source_key).read_bytes()
    save_bytes(target_key, data)

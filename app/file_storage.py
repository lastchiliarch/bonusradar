from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Protocol
import uuid


@dataclass(frozen=True, slots=True)
class StoredFile:
    backend: str
    bucket_name: str | None
    object_key: str


class FileStorage(Protocol):
    backend_name: str

    def save(
        self,
        *,
        content: bytes,
        content_type: str,
        original_filename: str,
        category: str,
    ) -> StoredFile:
        ...

    def read_bytes(self, stored_file: StoredFile) -> bytes:
        ...


class LocalFileStorage:
    backend_name = "local"

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def save(
        self,
        *,
        content: bytes,
        content_type: str,
        original_filename: str,
        category: str,
    ) -> StoredFile:
        _ = content_type
        suffix = Path(original_filename).suffix.lower() or ".bin"
        object_key = f"{category.strip('/')}/{uuid.uuid4().hex}{suffix}"
        file_path = self.root_dir / object_key
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_bytes(content)
        return StoredFile(backend=self.backend_name, bucket_name=None, object_key=object_key)

    def read_bytes(self, stored_file: StoredFile) -> bytes:
        return (self.root_dir / stored_file.object_key).read_bytes()


class CosFileStorage:
    backend_name = "cos"

    def __init__(
        self,
        *,
        bucket_name: str,
        region: str,
        secret_id: str,
        secret_key: str,
        prefix: str = "",
    ) -> None:
        try:
            from qcloud_cos import CosConfig, CosS3Client
        except ImportError as error:
            raise RuntimeError("qcloud_cos is required when FILE_STORAGE_BACKEND=cos") from error

        self.bucket_name = bucket_name
        self.prefix = prefix.strip("/")
        config = CosConfig(Region=region, SecretId=secret_id, SecretKey=secret_key)
        self.client = CosS3Client(config)

    def save(
        self,
        *,
        content: bytes,
        content_type: str,
        original_filename: str,
        category: str,
    ) -> StoredFile:
        suffix = Path(original_filename).suffix.lower() or ".bin"
        key_parts = [part for part in (self.prefix, category.strip("/"), f"{uuid.uuid4().hex}{suffix}") if part]
        object_key = "/".join(key_parts)
        self.client.put_object(
            Bucket=self.bucket_name,
            Body=content,
            Key=object_key,
            ContentType=content_type,
        )
        return StoredFile(backend=self.backend_name, bucket_name=self.bucket_name, object_key=object_key)

    def read_bytes(self, stored_file: StoredFile) -> bytes:
        response = self.client.get_object(Bucket=stored_file.bucket_name or self.bucket_name, Key=stored_file.object_key)
        return response["Body"].get_raw_stream().read()


def build_file_storage_from_env(default_root_dir: Path) -> FileStorage:
    backend = os.getenv("FILE_STORAGE_BACKEND", "local").strip().lower() or "local"
    if backend == "local":
        root_dir = Path(os.getenv("LOCAL_FILE_STORAGE_ROOT", str(default_root_dir)))
        return LocalFileStorage(root_dir)
    if backend == "cos":
        bucket_name = os.getenv("COS_BUCKET_NAME", "").strip()
        region = os.getenv("COS_REGION", "").strip()
        secret_id = os.getenv("COS_SECRET_ID", "").strip()
        secret_key = os.getenv("COS_SECRET_KEY", "").strip()
        if not bucket_name or not region or not secret_id or not secret_key:
            raise RuntimeError("COS_BUCKET_NAME/COS_REGION/COS_SECRET_ID/COS_SECRET_KEY must be configured")
        return CosFileStorage(
            bucket_name=bucket_name,
            region=region,
            secret_id=secret_id,
            secret_key=secret_key,
            prefix=os.getenv("COS_PREFIX", ""),
        )
    raise RuntimeError(f"unsupported FILE_STORAGE_BACKEND: {backend}")

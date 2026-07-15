from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

import pyarrow.fs as pafs


@dataclass(frozen=True)
class ResolvedUri:
    uri: str
    scheme: str
    filesystem: pafs.FileSystem
    path: str


def resolve_uri(source_uri: str) -> ResolvedUri:
    parsed = urlparse(source_uri)
    scheme = parsed.scheme

    if scheme == "file":
        path = unquote(parsed.path)
        if parsed.netloc:
            path = f"//{parsed.netloc}{path}"
        return ResolvedUri(
            uri=source_uri,
            scheme=scheme,
            filesystem=pafs.LocalFileSystem(),
            path=path,
        )

    if scheme == "gs":
        return ResolvedUri(
            uri=source_uri,
            scheme=scheme,
            filesystem=pafs.GcsFileSystem(),
            path=_cloud_path(parsed),
        )

    if scheme == "s3":
        return ResolvedUri(
            uri=source_uri,
            scheme=scheme,
            filesystem=pafs.S3FileSystem(),
            path=_cloud_path(parsed),
        )

    raise ValueError(f"Unsupported source URI scheme: {scheme or '<missing>'}")


def open_uri(source_uri: str):
    resolved = resolve_uri(source_uri)
    return resolved.filesystem.open_input_file(resolved.path)


def file_uri(path: str | Path) -> str:
    return Path(path).resolve().as_uri()


def _cloud_path(parsed) -> str:
    if not parsed.netloc or not parsed.path:
        raise ValueError("Cloud URI must include a bucket and object path")
    return f"{parsed.netloc}{unquote(parsed.path)}"

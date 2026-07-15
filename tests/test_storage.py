from pathlib import Path

import pytest

from app import storage


def test_file_uri_parsing(tmp_path):
    path = tmp_path / "monthly.parquet"
    path.write_bytes(b"placeholder")

    resolved = storage.resolve_uri(path.as_uri())

    assert resolved.scheme == "file"
    assert Path(resolved.path) == path


def test_gs_uri_parsing_without_live_cloud_access(monkeypatch):
    sentinel = object()
    monkeypatch.setattr(storage.pafs, "GcsFileSystem", lambda: sentinel)

    resolved = storage.resolve_uri("gs://example-risk-alert-data/sample/monthly_account_status.parquet")

    assert resolved.scheme == "gs"
    assert resolved.filesystem is sentinel
    assert resolved.path == "example-risk-alert-data/sample/monthly_account_status.parquet"


def test_s3_uri_parsing_without_live_cloud_access(monkeypatch):
    sentinel = object()
    monkeypatch.setattr(storage.pafs, "S3FileSystem", lambda: sentinel)

    resolved = storage.resolve_uri("s3://bucket/path/monthly_account_status.parquet")

    assert resolved.scheme == "s3"
    assert resolved.filesystem is sentinel
    assert resolved.path == "bucket/path/monthly_account_status.parquet"


def test_unsupported_uri_scheme():
    with pytest.raises(ValueError, match="Unsupported source URI scheme"):
        storage.resolve_uri("ftp://example.test/monthly.parquet")

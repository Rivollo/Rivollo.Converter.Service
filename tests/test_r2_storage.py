"""R2 backend for the USDZ job (STORAGE_BACKEND=r2). No network access."""
import asyncio

import pytest
from pydantic import ValidationError

from core.config import Settings, settings
from services import blob_service


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.calls = []

    def upload_file(self, filename, bucket, key, ExtraArgs=None):
        with open(filename, "rb") as f:
            self.objects[(bucket, key)] = f.read()
        self.calls.append(("upload_file", bucket, key, ExtraArgs))

    def download_file(self, bucket, key, filename):
        self.calls.append(("download_file", bucket, key))
        with open(filename, "wb") as f:
            f.write(self.objects[(bucket, key)])


@pytest.fixture
def r2(monkeypatch):
    fake = FakeS3()
    for name, value in {
        "storage_backend": "r2",
        "r2_bucket": "rivollo-dev",
        "storage_container": "dev",
        "cdn_base_url": "https://cdn-dev.rivollo.com",
        "cdn_legacy_base_urls": "https://dev-cdn-old.z01.azurefd.net, https://cdn-dev.rivollo.com",
        "azure_blob_base_url": "https://rivollodevwestus3.blob.core.windows.net",
    }.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(blob_service, "_get_r2_client", lambda: fake)

    def no_azure(*a, **k):
        raise AssertionError("Azure must not be used in r2 mode")

    monkeypatch.setattr(blob_service.BlobServiceClient, "from_connection_string", no_azure)
    monkeypatch.setattr(blob_service.BlobClient, "from_blob_url", no_azure)
    return fake


def test_upload_usdz_uses_container_key_and_returns_cdn_url(r2, tmp_path):
    src = tmp_path / "model.usdz"
    src.write_bytes(b"usdz")
    url = asyncio.run(blob_service.upload_usdz(str(src), "u1/p1/model.usdz"))
    assert url == "https://cdn-dev.rivollo.com/dev/u1/p1/model.usdz"
    assert r2.objects[("rivollo-dev", "dev/u1/p1/model.usdz")] == b"usdz"
    assert r2.calls[0][3] == {"ContentType": "model/vnd.usdz+zip"}


def test_stored_asset_url_is_cdn_url_in_r2_mode(r2):
    url = "https://cdn-dev.rivollo.com/dev/u1/p1/model.usdz"
    assert blob_service.stored_asset_url("u1/p1/model.usdz", url) == url


def test_stored_asset_url_is_blob_url_in_azure_mode(monkeypatch):
    monkeypatch.setattr(settings, "storage_backend", "azure")
    monkeypatch.setattr(settings, "storage_container", "dev")
    monkeypatch.setattr(settings, "azure_blob_base_url", "https://acct.blob.core.windows.net/")
    assert (
        blob_service.stored_asset_url("u1/p1/model.usdz", "ignored")
        == "https://acct.blob.core.windows.net/dev/u1/p1/model.usdz"
    )


@pytest.mark.parametrize(
    "url",
    [
        "https://cdn-dev.rivollo.com/dev/u1/p1/model.glb",
        "https://dev-cdn-old.z01.azurefd.net/dev/u1/p1/model.glb",
        "https://rivollodevwestus3.blob.core.windows.net/dev/u1/p1/model.glb",
        "https://cdn-dev.rivollo.com/dev/u1/p1/model.glb?v=3",
    ],
)
def test_download_glb_maps_known_hosts_to_key(r2, tmp_path, url):
    r2.objects[("rivollo-dev", "dev/u1/p1/model.glb")] = b"glb"
    dest = tmp_path / "model.glb"
    asyncio.run(blob_service.download_glb(url, str(dest)))
    assert dest.read_bytes() == b"glb"
    assert r2.calls[-1] == ("download_file", "rivollo-dev", "dev/u1/p1/model.glb")


def test_download_glb_decodes_percent_escapes(r2, tmp_path):
    r2.objects[("rivollo-dev", "dev/u1/p1/my model.glb")] = b"glb"
    dest = tmp_path / "m.glb"
    asyncio.run(blob_service.download_glb("https://cdn-dev.rivollo.com/dev/u1/p1/my%20model.glb", str(dest)))
    assert dest.read_bytes() == b"glb"


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.com/dev/u1/p1/model.glb",
        "http://rivollodevwestus3.blob.core.windows.net/dev/x.glb",
        "https://cdn-dev.rivollo.com.evil.com/dev/x.glb",
        "https://cdn-dev.rivollo.com/model.glb",
    ],
)
def test_download_glb_rejects_unknown_or_bad_urls(r2, tmp_path, url):
    with pytest.raises(ValueError):
        asyncio.run(blob_service.download_glb(url, str(tmp_path / "x.glb")))


def test_legacy_list_excludes_current_cdn(r2):
    assert settings.legacy_cdn_base_urls() == ["https://dev-cdn-old.z01.azurefd.net"]


def test_settings_default_is_azure():
    assert Settings(_env_file=None).storage_backend == "azure"


def test_settings_r2_requires_all_values():
    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=None, storage_backend="R2", r2_bucket="b")
    msg = str(exc.value)
    for name in ("R2_ENDPOINT", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "CDN_BASE_URL", "STORAGE_CONTAINER"):
        assert name in msg


def test_settings_r2_complete_is_normalised():
    s = Settings(
        _env_file=None,
        storage_backend=" R2 ",
        r2_endpoint="https://x.r2.cloudflarestorage.com",
        r2_bucket="b",
        r2_access_key_id="k",
        r2_secret_access_key="s",
        cdn_base_url="https://cdn-dev.rivollo.com",
        storage_container="dev",
    )
    assert s.storage_backend == "r2"


def test_settings_rejects_unknown_backend():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, storage_backend="gcs")

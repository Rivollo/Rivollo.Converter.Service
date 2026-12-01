"""Read the source GLB and write the USDZ to object storage.

STORAGE_BACKEND selects the backend:
  azure (default) — Azure Blob, exactly as before.
  r2              — Cloudflare R2 through its S3 API. The object key is
                    "{container}/{blob_path}", so the public URL
                    "{CDN_BASE_URL}/{container}/{blob_path}" keeps its shape.
"""
import asyncio
import logging
import re
import threading
from typing import Any, Optional
from urllib.parse import unquote, urlsplit

from azure.storage.blob import BlobClient, BlobServiceClient, ContentSettings

from core.config import settings

logger = logging.getLogger(__name__)

USDZ_CONTENT_TYPE = "model/vnd.usdz+zip"

_AZURE_BLOB_HOST = re.compile(r"^[a-z0-9]{3,24}\.blob\.core\.windows\.net$", re.IGNORECASE)

_r2_client: Optional[Any] = None
_r2_lock = threading.Lock()


def _use_r2() -> bool:
    return settings.storage_backend == "r2"


def _get_r2_client() -> Any:
    global _r2_client
    if _r2_client is None:
        with _r2_lock:
            if _r2_client is None:
                import boto3
                from botocore.config import Config

                _r2_client = boto3.client(
                    "s3",
                    endpoint_url=settings.r2_endpoint,
                    aws_access_key_id=settings.r2_access_key_id,
                    aws_secret_access_key=settings.r2_secret_access_key,
                    region_name="auto",
                    config=Config(
                        signature_version="s3v4",
                        retries={"max_attempts": 5, "mode": "standard"},
                        request_checksum_calculation="when_required",
                        response_checksum_validation="when_required",
                    ),
                )
    return _r2_client


def _r2_key_from_url(url: str) -> str:
    """Map a stored GLB URL to its R2 key ("{container}/{path}").

    Accepted: the current CDN base, any CDN_LEGACY_BASE_URLS entry, or an Azure
    blob URL (https://<account>.blob.core.windows.net/...). The path after the
    host is the same in every case, because the copy kept the container as the
    first key segment. Anything else is rejected rather than guessed.
    """
    clean = url.split("?", 1)[0].split("#", 1)[0]
    bases = [settings.cdn_base_url.strip().rstrip("/"), *settings.legacy_cdn_base_urls()]
    for base in bases:
        if base and clean.startswith(base + "/"):
            key = clean[len(base) + 1:]
            break
    else:
        parts = urlsplit(clean)
        if parts.scheme == "https" and _AZURE_BLOB_HOST.match(parts.hostname or ""):
            key = parts.path.lstrip("/")
        else:
            raise ValueError(
                f"GLB URL host is not a known storage/CDN host: {urlsplit(clean).hostname}"
            )
    key = unquote(key)
    if "/" not in key or key.endswith("/"):
        raise ValueError("GLB URL has no container/path")
    return key


async def download_glb(blob_url: str, dest_path: str) -> None:
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, _download_glb_sync, blob_url, dest_path)


def _download_glb_sync(blob_url: str, dest_path: str) -> None:
    if _use_r2():
        key = _r2_key_from_url(blob_url)
        _get_r2_client().download_file(settings.r2_bucket, key, dest_path)
        logger.debug(f"Downloaded GLB from R2 key {key} to {dest_path}")
        return
    client = BlobClient.from_blob_url(blob_url)
    with open(dest_path, "wb") as f:
        client.download_blob().readinto(f)
    logger.debug(f"Downloaded GLB to {dest_path}")


async def upload_usdz(local_path: str, blob_name: str) -> str:
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, _upload_usdz_sync, local_path, blob_name)


def _public_url(blob_name: str) -> str:
    return f"{settings.cdn_base_url.rstrip('/')}/{settings.storage_container}/{blob_name}"


def _upload_usdz_sync(local_path: str, blob_name: str) -> str:
    if _use_r2():
        key = f"{settings.storage_container}/{blob_name}"
        _get_r2_client().upload_file(
            local_path,
            settings.r2_bucket,
            key,
            ExtraArgs={"ContentType": USDZ_CONTENT_TYPE},
        )
    else:
        service_client = BlobServiceClient.from_connection_string(settings.azure_storage_conn_string)
        blob_client = service_client.get_container_client(settings.storage_container).get_blob_client(blob_name)
        content_settings = ContentSettings(content_type=USDZ_CONTENT_TYPE)
        with open(local_path, "rb") as f:
            blob_client.upload_blob(f, overwrite=True, content_settings=content_settings)

    url = _public_url(blob_name)
    logger.debug(f"Uploaded USDZ to {url}")
    return url


def stored_asset_url(blob_name: str, uploaded_url: str) -> str:
    """URL written to tbl_product_assets.

    Azure: the blob URL, as before (APIs rewrite it to the CDN on the way out).
    R2: the CDN URL — an Azure blob URL would point at a file that is not there.
    """
    if _use_r2():
        return uploaded_url
    return f"{settings.azure_blob_base_url.rstrip('/')}/{settings.storage_container}/{blob_name}"

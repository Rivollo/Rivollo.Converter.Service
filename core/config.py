from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    azure_storage_conn_string: str = ""
    storage_container: str = ""
    cdn_base_url: str = ""
    blender_bin: str = "blender"
    bake_resolution: int = 1024
    log_level: str = "INFO"
    database_url: str = ""
    azure_blob_base_url: str = ""

    # Object storage backend: "azure" (default, unchanged behaviour) or "r2"
    # (Cloudflare R2 via its S3 API). With "r2", objects are stored at
    # "{storage_container}/{blob_name}" in R2_BUCKET and served from
    # CDN_BASE_URL, so public URLs keep the same path and only the host changes.
    storage_backend: str = "azure"
    r2_endpoint: str = ""
    r2_bucket: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    # Comma-separated former CDN base URLs (e.g. the Azure Front Door host).
    # GLB URLs on these hosts stay readable after the move to R2.
    cdn_legacy_base_urls: str = ""

    model_config = {"env_file": ".env", "extra": "ignore"}

    @model_validator(mode="after")
    def _validate_storage_backend(self) -> "Settings":
        self.storage_backend = (self.storage_backend or "azure").strip().lower()
        if self.storage_backend not in ("azure", "r2"):
            raise ValueError("STORAGE_BACKEND must be 'azure' or 'r2'")
        if self.storage_backend == "r2":
            missing = [
                name
                for name, value in (
                    ("R2_ENDPOINT", self.r2_endpoint),
                    ("R2_BUCKET", self.r2_bucket),
                    ("R2_ACCESS_KEY_ID", self.r2_access_key_id),
                    ("R2_SECRET_ACCESS_KEY", self.r2_secret_access_key),
                    ("CDN_BASE_URL", self.cdn_base_url),
                    ("STORAGE_CONTAINER", self.storage_container),
                )
                if not (value or "").strip()
            ]
            if missing:
                raise ValueError("STORAGE_BACKEND=r2 requires: " + ", ".join(missing))
        return self

    def legacy_cdn_base_urls(self) -> list[str]:
        """Former CDN bases from CDN_LEGACY_BASE_URLS, excluding the current one."""
        current = (self.cdn_base_url or "").strip().rstrip("/")
        urls: list[str] = []
        for raw in (self.cdn_legacy_base_urls or "").split(","):
            url = raw.strip().rstrip("/")
            if url and url != current and url not in urls:
                urls.append(url)
        return urls


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

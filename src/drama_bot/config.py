"""Fail-closed configuration. Enabling calls is not budget authorization."""
import os
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Explicit environment variables always win over the local .env file.
    model_config = SettingsConfigDict(env_prefix="DRAMA_", extra="ignore", env_file=".env")

    database_url: str = "sqlite:///./var/drama.db"
    asset_root: Path = Path("var/assets")
    paid_calls_enabled: bool = False
    paid_authorization_id: str | None = None
    max_paid_submissions: int = 0
    allowed_user_ids: tuple[str, ...] = ()
    allowed_tenant_ids: tuple[str, ...] = ()
    default_aspect_ratio: Literal["9:16", "16:9", "1:1"] = "9:16"
    ppapi_base_url: str = ""
    ppapi_api_key: SecretStr | None = None
    feishu_app_id: str | None = None
    feishu_app_secret: SecretStr | None = None
    feishu_verification_token: SecretStr | None = None
    feishu_encrypt_key: SecretStr | None = None
    local_api_token: SecretStr | None = None
    local_tenant_id: str | None = None
    local_user_id: str | None = None
    local_chat_id: str | None = None
    download_allowed_hosts: tuple[str, ...] = ()
    download_allow_tun_fake_ip: bool = False
    allow_unverified_preview: bool = False

    @model_validator(mode="after")
    def accept_platform_aliases(self):
        """PPAPI's own docs use PPMODEL_BASE_URL / PPMODEL_API_KEY.

        Accept those names when the DRAMA_ settings are absent so a working curl
        translates directly. Explicit DRAMA_ values always take precedence, and
        aliases never enable paid calls on their own.
        """
        if not self.ppapi_base_url:
            alias = (os.environ.get("PPMODEL_BASE_URL") or "").strip()
            if alias:
                object.__setattr__(self, "ppapi_base_url", alias)
        if not self.ppapi_api_key:
            alias = (os.environ.get("PPMODEL_API_KEY") or "").strip()
            if alias:
                object.__setattr__(self, "ppapi_api_key", SecretStr(alias))
        # Trim common copy/paste damage and normalize full endpoint URLs to scheme://host[:port].
        if self.ppapi_base_url:
            cleaned_url = self.ppapi_base_url.strip().rstrip("/")
            from urllib.parse import urlsplit

            parts = urlsplit(cleaned_url)
            if parts.scheme and parts.netloc:
                cleaned_url = f"{parts.scheme}://{parts.netloc}"
            object.__setattr__(self, "ppapi_base_url", cleaned_url)
            if not self.download_allowed_hosts and parts.hostname:
                object.__setattr__(self, "download_allowed_hosts", (parts.hostname.lower(),))
        if self.ppapi_api_key:
            cleaned = self.ppapi_api_key.get_secret_value().strip()
            if cleaned != self.ppapi_api_key.get_secret_value():
                object.__setattr__(self, "ppapi_api_key", SecretStr(cleaned))
        return self

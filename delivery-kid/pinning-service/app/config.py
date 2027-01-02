"""Configuration settings loaded from environment variables."""

import os
from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    # Service identity
    node_name: str = "delivery-kid"
    port: int = 3001

    # IPFS
    ipfs_api_url: str = "http://ipfs:5001"
    ipfs_gateway_url: str = "https://ipfs.delivery-kid.pickipedia.xyz"
    # The kubo gateway inside the compose network, for reading local content
    # without a round trip through Caddy (waveform peaks).
    ipfs_local_gateway_url: str = "http://ipfs:8080"

    # Pinata backup
    pinata_jwt: str = ""

    # Staging directory for uploads and transcoding
    staging_dir: str = "/staging"

    # Seeding directory for BitTorrent (persistent, on storage box)
    seeding_dir: str = "/staging/seeding"

    # Authorized wallets (comma-separated)
    authorized_wallets: str = ""

    # Auth settings
    max_timestamp_drift_seconds: int = 30 * 24 * 3600  # 30 days — tokens are checked on draft pages that may be revisited long after creation
    api_key: str = ""  # Shared API key for server-to-server auth (e.g., from PickiPedia)
    # A second key that can sign *upload* tokens and nothing else: no finalize
    # tokens, no X-API-Key. magenta holds this one, so videos sent from a Mood
    # carry the authority to upload and no more; finalizing stays with the
    # wiki's finalize-release right (Justin, 10 Oct). Empty: no such key.
    upload_key: str = ""
    # Tokens signed with upload_key are minted the moment they're used, so they
    # live a day, not the 30 the wiki's draft pages need.
    upload_key_max_drift_seconds: int = 24 * 3600

    # Upload limits
    max_file_size_mb: int = 50000  # 50GB - effectively no limit for albums
    max_files_per_upload: int = 50

    # Wall-clock ceiling for a /draft-content/from-url yt-dlp fetch. Generous
    # because a long set filmed at 4K over a slow origin is a legitimate case;
    # it exists to stop a wedged fetch holding staging space forever.
    url_fetch_timeout_seconds: int = 3600

    # Draft settings
    # draft_ttl_hours removed — drafts persist until explicitly finalized or deleted
    max_staging_size_gb: int = 10  # Maximum total size of staging directory

    # Paying the gas for ticket stub claims (routes/ticket_stubs.py). Off while either of the first two is empty.
    ticket_stubs_address: str = ""
    ticket_stubs_payer_key: str = ""  # a small wallet with a few dollars in it, and no power over the contract
    ticket_stubs_max_gwei: float = 5  # at 5 gwei and $1,500 an ether, a claim is about 75 cents
    ethereum_rpc_url: str = "https://ethereum-rpc.publicnode.com"

    # CORS
    cors_origins: list[str] = [
        "https://cryptograss.live",
        "https://www.cryptograss.live",
        "https://pickipedia.xyz",
        # magenta: videos sent into a Mood upload from the browser straight
        # here, with a token magenta's server minted (memory-lane
        # services/delivery_kid.py).
        "https://magenta.pickipedia.xyz",
        "https://magenta.cryptograss.live",
    ]
    cors_origin_regex: str = r"https://[\w.-]+\.hunter\.(pickipedia\.xyz|cryptograss\.live)"

    class Config:
        env_file = ".env"

    @property
    def authorized_wallet_list(self) -> list[str]:
        """Parse comma-separated wallet addresses into a list."""
        if not self.authorized_wallets:
            return []
        return [w.strip().lower() for w in self.authorized_wallets.split(",") if w.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


def get_commit() -> str:
    """Return the git commit hash baked into this build."""
    return os.environ.get("GIT_COMMIT", "unknown")

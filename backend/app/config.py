"""Application configuration — all values are environment-driven (12-factor).

Never hardcode secrets, hosts, or ports. Everything comes from the environment
(or `.env` in development). See `.env.example` for the full list.
"""
from functools import lru_cache
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    # --- App ---
    app_name: str = "MediScan OCR Connect API"
    environment: str = "development"

    # --- Security ---
    jwt_secret: str = "dev-insecure-secret-change-me-in-production-0123456789"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60 * 24

    # --- Database ---
    database_url: str = "sqlite:///./mediscan_dev.db"

    # --- CORS ---
    cors_origins: str = "http://localhost:5173,http://localhost:8081,http://localhost:19006"

    # --- OCR ---
    gemini_api_key: Optional[str] = None
    # Multi-key pool: comma-separated list of Gemini API keys for load balancing & 429 rotation
    gemini_api_keys: Optional[str] = None
    # Maximum concurrent background OCR jobs across the server (smooth pacing for simultaneous users)
    ocr_max_concurrent_jobs: int = 6
    # Stable Flash-Lite endpoint for high-throughput document parsing.
    ocr_model: str = "gemini-3.5-flash-lite"
    # Fallback tried when the primary is overloaded or errors.
    #
    # gemini-2.5-flash sat here until it was RETIRED - Google answers 404 "no
    # longer available to new users" - so for some time the fallback did nothing
    # but add latency before failing. Pinned model versions go away; the live
    # check now calls this model nightly so the next retirement surfaces within
    # a day instead of being discovered by a pharmacist.
    ocr_fallback_model: Optional[str] = "gemini-3.1-flash-lite"
    # 0 = the AI gives the same answer for the same page every time. Above it,
    # each reading varies - the same scan once came back without its Bill-to
    # GSTIN and once with it.
    ocr_temperature: float = 0.0
    # Check the parties' GSTINs against a second, local reading of the page
    # (services/ocr/party_check.py). Costs a few seconds of CPU on a scan.
    ocr_party_check_enabled: bool = True
    # Longest a single AI request may run. Without a limit, an overloaded model
    # held each request for minutes before failing: one MSV scan took 12m45s on
    # production with nothing logged. A timed-out request goes straight to the
    # fallback model rather than being retried on the one that hung.
    ocr_request_timeout_seconds: float = 90.0
    # After a timeout or an overload, a model is tried last for this long, so
    # the scans that follow start on the model that is working.
    ocr_model_rest_seconds: float = 600.0
    ocr_max_retries: int = 2          # attempts per model on transient errors (fast failover)
    ocr_base_backoff: float = 1.0     # seconds; doubles each retry
    # Local requests per minute per key and model. Google's quota is per
    # project, so multiple keys from the same project share its capacity.
    # Configure this conservatively for that project; 0 turns local pacing off.
    ocr_rpm_per_key: int = 10
    # How long a scan may wait in place for a free slot before going back to
    # the queue (which waits as long as Gemini said, without holding a worker).
    ocr_rate_wait_max_seconds: float = 20.0
    # When the day's Gemini quota is gone: "manual_entry" sends the scan for
    # completion by hand at once; "wait" keeps it queued until the quota resets
    # at midnight Pacific time.
    ocr_daily_quota_mode: str = "manual_entry"
    # When the AI is still busy after those retries, the scan is put back in the
    # queue and read again later instead of failing: free-tier per-minute limits
    # clear within a minute, so waiting is usually all it needs. Waits double
    # from the base (20s, 40s, 80s, 160s, 300s ~ 10 minutes in all), capped.
    ocr_busy_requeue_attempts: int = 5
    ocr_busy_requeue_base_delay: float = 20.0
    ocr_busy_requeue_max_delay: float = 300.0
    # Extraction work is kept in the ocr_jobs table and run by a background
    # worker, so a restart or deploy cannot lose a scan in flight. Tests turn
    # the worker off and run due jobs explicitly.
    ocr_worker_enabled: bool = True
    ocr_worker_poll_seconds: float = 5.0
    # The lease on a running job. Its holder renews it every poll; a lease left
    # unrenewed this long means the holder is dead, and the job is re-queued.
    ocr_job_lease_seconds: float = 90.0
    # A scan whose process dies this many times running is given up on, so a
    # file that crashes the server cannot be retried forever.
    ocr_job_max_attempts: int = 3

    # When the AI cannot read a document, read its text locally and send it for
    # manual entry instead of failing it (services/ocr/fallback.py).
    ocr_fallback_enabled: bool = True
    ocr_fallback_max_pages: int = 10
    # Read a SCANNED invoice's line-item table with Tesseract before spending an
    # AI call. Default OFF: on real scans it currently recovers the totals and
    # part of the table, but loses lines where OCR drops a header word and the
    # columns shift. The reconciliation gate catches that and falls back to the
    # AI, so nothing wrong is ever kept - but the OCR pass costs ~30s first, and
    # a pharmacist waiting at a counter should not pay that for a fallback.
    # Turn on to evaluate: OCR_TESSERACT_TABLES=true
    ocr_tesseract_tables: bool = False
    # Which OCR reads a scan's words for that table reader and the cross-read:
    # "tesseract", or "paddle" for PaddleOCR's PP-OCRv6 (services/ocr/
    # paddle_words.py; needs requirements-paddle.txt, ~1 GB). On a 24-bill
    # trial PP-OCRv6 let 5 scans skip the AI against Tesseract's 1, and read
    # header values right 64% of the time against 15%, at ~5.5 s a page
    # against ~3. Falls back to Tesseract when Paddle is not installed.
    ocr_scan_engine: str = "tesseract"
    # PP-OCRv6 size: "tiny" (fastest; as accurate as medium in the trial),
    # "small" or "medium".
    ocr_paddle_model: str = "tiny"
    # Read every scan a second time with Tesseract and compare it with the
    # AI's reading, field by field (services/ocr/cross_read.py). A checker,
    # not a reader - on wherever Tesseract is installed.
    ocr_cross_read: bool = True
    # A second AI, acting as a reviewer: a different model is shown the scan
    # and every value read, and says which it sees differently
    # (services/ocr/ai_review.py). Scans and photos only - one extra AI call.
    ocr_ai_review: bool = True
    # A digital invoice whose table reading does not add up to its total is
    # read again by the AI, and the AI's reading kept if IT adds up.
    ocr_second_read_unreconciled: bool = True
    # Longest one scan may be read for (not counting time waiting for a busy
    # AI). Past it, the scan goes to manual entry with its text.
    ocr_job_deadline_seconds: float = 1200.0
    # How often the worker looks for documents left queued with no job, and
    # how old such a document must be (so an upload in flight is never caught).
    ocr_orphan_sweep_seconds: float = 60.0
    ocr_orphan_min_age_seconds: float = 120.0
    ocr_ai_review_max_pages: int = 6
    ocr_ai_review_max_lines: int = 60
    # Ask the AI, from the page text, for fields a reading left blank - only
    # when one is printed but unread or essential, and only keeping answers
    # printed on the page word for word (services/ocr/gap_fill.py).
    ocr_gap_fill: bool = True

    tesseract_cmd: str = "tesseract"
    tesseract_lang: str = "eng"
    tesseract_timeout_seconds: float = 60.0

    # Database connection pool (Postgres). Requests and the scan workers share it.
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_timeout: float = 30.0
    # Large multi-page PDFs (e.g. long distributor invoices) are processed in
    # page-chunks and merged, to stay under the model's output-token limit.
    ocr_pdf_chunk_pages: int = 2
    ocr_max_output_tokens: int = 65536
    # Parallel chunk extraction: how many page-chunks to send to the model at
    # once. Kept low to respect the model's rate limits (429). Raise only if your
    # API tier has generous per-minute quota.
    ocr_chunk_concurrency: int = 2
    # Digital (text) PDFs are extracted from embedded text — compact & reliable —
    # allowing more pages per call than image chunks.
    ocr_text_chunk_pages: int = 6
    # Mock OCR must be OFF by default: we never fabricate medical data in real use.
    # Enabled only for tests/local demos via env ALLOW_MOCK_OCR=true.
    allow_mock_ocr: bool = False
    low_confidence_threshold: float = 0.6

    # --- ERP connectors ---
    # A cloud install must not POST invoices to its own network (loopback,
    # private, link-local addresses). A self-hosted install beside its ERP
    # (SohamERP's server) sets WEBHOOK_ALLOW_PRIVATE_HOSTS=true to reach it.
    webhook_allow_private_hosts: bool = False
    # The desktop agent release shop PCs should run (desktop-agent/agent.py
    # AGENT_VERSION), where to download it, and its SHA-256 - the agent will
    # not install a download that does not match.
    agent_latest_version: str = "1.1.0"
    agent_download_url: Optional[str] = None
    agent_sha256: Optional[str] = None

    # --- Storage ---
    storage_backend: str = "local"  # "local" | "s3"
    storage_local_dir: str = "./storage"
    s3_bucket: Optional[str] = None
    s3_region: Optional[str] = None
    s3_endpoint_url: Optional[str] = None
    # Comma-separated Fernet keys, newest first. Without a key, existing
    # processed-source behavior remains available but originals are not kept.
    source_encryption_keys: str = ""

    # --- Email (alerts and password codes); nothing is sent without it ---
    smtp_host: Optional[str] = None
    smtp_port: int = 587
    smtp_starttls: bool = True
    smtp_user: Optional[str] = None
    smtp_password: Optional[str] = None
    smtp_from: Optional[str] = None

    # --- Limits ---
    max_upload_mb: int = 25
    # Photos larger than this (longest side, pixels) are scaled down at upload:
    # sharper than any bill needs, and the AI and local OCR read them faster.
    upload_max_image_side: int = 3000
    # A PDF holding several separate invoices becomes one document per invoice.
    upload_split_invoices: bool = True
    rate_limit_per_minute: int = 60
    # Calls a minute each partner API key may make (docs/PARTNER_API.md).
    partner_rate_limit_per_minute: int = 300
    partner_max_upload_mb: int = 10
    # How long an upload waits for its result before answering PROCESSING,
    # unless the caller says (waitSeconds).
    partner_upload_wait_seconds: float = 25.0
    # https://api.example.in - for links in answers. Taken from the request when unset.
    public_base_url: Optional[str] = None

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment.lower() in {"production", "prod"}

    @property
    def gemini_keys_list(self) -> list[str]:
        keys: list[str] = []
        if self.gemini_api_keys:
            keys.extend([k.strip() for k in self.gemini_api_keys.split(",") if k.strip()])
        if self.gemini_api_key and self.gemini_api_key.strip() and self.gemini_api_key.strip() not in keys:
            keys.append(self.gemini_api_key.strip())
        return keys


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

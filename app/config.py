"""Central settings with pydantic-settings for secure configuration management.

Security Note:
- Environment variables should be properly secured and never committed to version control
- Use .env files locally and environment variables in production
- Implement secrets management for production deployments
"""
import os
from pydantic import ConfigDict
from pydantic_settings import BaseSettings
from typing import List


class Settings(BaseSettings):
    """Application settings with validation and defaults."""

    model_config = ConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="allow",
    )

    # Supabase Configuration
    SUPABASE_URL: str = ""
    SUPABASE_KEY: str = ""                 # anon/public key (legacy setups)
    # Server-only key that bypasses row-level security. Required in production: the
    # app_documents table (staff accounts, jobs, applications) is closed to the anon key.
    SUPABASE_SERVICE_ROLE_KEY: str = ""

    # AI Services
    GROQ_API_KEY: str = ""
    GROQ_API_KEY2: str = ""
    GROQ_API_KEY3: str = ""
    GROQ_API_KEY4: str = ""

    @property
    def groq_api_keys(self) -> list[str]:
        return [
            key
            for key in (self.GROQ_API_KEY, self.GROQ_API_KEY2, self.GROQ_API_KEY3, self.GROQ_API_KEY4)
            if key and not key.startswith("your-") and not key.startswith("<")
        ]

    # Reliability (app/services/llm_clients.py). When the main model fails on every Groq key, calls that
    # did not ask for a model by name are answered by this one instead. Empty turns the fallback off.
    LLM_FALLBACK_MODEL: str = "openai/gpt-oss-20b"
    # Optional second route: Vercel AI Gateway, tried last, with the same model unless AI_GATEWAY_MODEL
    # names another. Left empty, calls only use Groq.
    AI_GATEWAY_API_KEY: str = ""
    AI_GATEWAY_MODEL: str = ""

    # Self-hosted Interview Room
    ROOM_BASE_URL: str = "http://localhost:5173"

    # CORS Configuration - Security
    # In development: use http://localhost:5173 (Vite default)
    # In production: use your actual domain(s) separated by commas
    CORS_ORIGINS: str = "http://localhost:5173"

    # Agent Configuration
    CONFIDENCE_THRESHOLD: float = 0.6
    K_ANONYMITY: int = 5
    # Model that tags the evidence in each interview answer (app/agents/turn_assessor.py). A small,
    # fast model on its own Groq rate limit; falls back to the main model if it's unavailable.
    ASSESSOR_MODEL: str = "openai/gpt-oss-20b"
    # Independent judges that rate each finished interview (app/agents/judges.py), comma-separated.
    # Different models (and families) on separate Groq rate limits: disagreement is a real signal.
    JUDGE_MODELS: str = "openai/gpt-oss-120b,qwen/qwen3.8-27b,openai/gpt-oss-20b"
    # Writes the hiring manager's summary from the final, computed ratings.
    SUMMARY_MODEL: str = "openai/gpt-oss-20b"
    # The restricted AI assistant in the coding workspace (app/workspace/assistant.py).
    ASSISTANT_MODEL: str = "openai/gpt-oss-120b"
    # Plans the Defend stage's questions about the candidate's own coding work (app/agents/probe_planner.py).
    PROBE_MODEL: str = "openai/gpt-oss-120b"
    # Bug Forge (scripts/bug_forge.py): writes and reviews the tickets of new bugs, and proposes bugs when
    # asked to. It runs offline, so it can afford the slower, more careful reasoning.
    FORGE_MODEL: str = "openai/gpt-oss-120b"
    FORGE_REASONING: str = "medium"

    # Coding workspace (app/workspace/runner.py): where candidates' code runs. "auto" uses Vercel Sandbox
    # when credentials are available and the local runner otherwise, but never the local runner in production.
    WORKSPACE_RUNNER: str = "auto"              # auto | vercel | local
    VERCEL_SANDBOX_TOKEN: str = ""              # a Vercel access token; on Vercel the function's OIDC token is used
    VERCEL_PROJECT_ID: str = ""                 # needed with an access token (prj_…)
    VERCEL_TEAM_ID: str = ""                    # team_…, when the project belongs to a team
    WORKSPACE_DIR: str = "data/workspaces"      # local runner folders (development only)

    # Staff authentication (see app/auth.py)
    # Local fallback for staff accounts + hiring data when the app_documents table isn't available
    DOCUMENTS_FILE: str = "data/documents.json"
    # Public careers site (job links shared on LinkedIn etc.); defaults to ROOM_BASE_URL
    PUBLIC_SITE_URL: str = ""
    COMPANY_NAME: str = "TalentOps"
    AUTH_SECRET: str = ""            # token-signing secret; required in production (random file secret locally)
    DEV_SEED_PASSWORD: str = ""      # password for the seeded demo accounts (see app/auth.py)
    # Separates local and production data in the shared app_documents table: "dev" / "prod" by default.
    DATA_NAMESPACE: str = ""

    # Logging Configuration
    LOG_LEVEL: str = "INFO"
    IS_PRODUCTION: bool = False  # Set to True for production environment

    # Offline Mode (for testing without API calls)
    OFFLINE_MODE: str = "false"

    # SMTP Email Configuration
    SMTP_SERVER: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM_EMAIL: str = ""
    SMTP_USE_TLS: bool = True

    # Embedding & LLM Provider Configuration
    EMBED_DIM: int = 384
    LLM_PROVIDER: str = "groq"
    EMBED_PROVIDER: str = "groq"

    @property
    def supabase_configured(self) -> bool:
        if not (self.SUPABASE_URL and self.supabase_key):
            return False
        if "your-project" in self.SUPABASE_URL or "your-anon-key" in self.supabase_key:
            return False
        return True

    @property
    def supabase_url(self) -> str:
        return self.SUPABASE_URL

    @property
    def supabase_key(self) -> str:
        """The key the server uses: the service-role key when set, else the legacy anon key."""
        return self.SUPABASE_SERVICE_ROLE_KEY or self.SUPABASE_KEY

    @property
    def on_vercel(self) -> bool:
        return bool(os.environ.get("VERCEL"))

    @property
    def data_namespace(self) -> str:
        return (self.DATA_NAMESPACE or ("prod" if self.IS_PRODUCTION else "dev")).strip()

    def model_post_init(self, __context) -> None:  # noqa: D401
        """On Vercel, default public links to the project's production domain."""
        prod_host = os.environ.get("VERCEL_PROJECT_PRODUCTION_URL", "").strip()
        if prod_host and (not self.ROOM_BASE_URL or "localhost" in self.ROOM_BASE_URL):
            self.ROOM_BASE_URL = f"https://{prod_host}"

    @property
    def embed_dim(self) -> int:
        return self.EMBED_DIM

    @property
    def llm_provider(self) -> str:
        return self.LLM_PROVIDER

    @property
    def embed_provider(self) -> str:
        return self.EMBED_PROVIDER

    @property
    def confidence_threshold(self) -> float:
        return self.CONFIDENCE_THRESHOLD

    @property
    def cors_origins_list(self) -> List[str]:
        """Parse CORS_ORIGINS string into a list of origins."""
        if not self.CORS_ORIGINS:
            return ["http://localhost:5173"]
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    @property
    def is_offline_mode(self) -> bool:
        """Check if application is running in offline mode."""
        return self.OFFLINE_MODE and self.OFFLINE_MODE.lower() == "true"

    # Provider & Path Settings
    EMAIL_PROVIDER: str = "smtp"
    FROM_ADDRESS: str = "noreply@talentops.ai"
    LLM_MODEL: str = "meta-llama/llama-3.3-70b-instruct"

    @property
    def email_provider(self) -> str:
        return self.EMAIL_PROVIDER

    @property
    def from_address(self) -> str:
        return self.FROM_ADDRESS

    @property
    def llm_model(self) -> str:
        return self.LLM_MODEL


    # Speech Engine Provider Configuration
    STT_PROVIDER: str = "system"
    TTS_PROVIDER: str = "system"
    TTS_VOICE: str = "auto"         # macOS `say` voice; "auto" picks the best installed Premium/Enhanced voice
    TTS_RATE: int = 178             # words per minute for the system voice
    DEEPGRAM_API_KEY: str = ""
    GOOGLE_TTS_API_KEY: str = ""   # Dedicated Google Cloud TTS API key (separate from Gemini)
    GOOGLE_CLOUD_API_KEY: str = "" # Fallback alias

    @property
    def stt_provider(self) -> str:
        return self.STT_PROVIDER

    @property
    def tts_provider(self) -> str:
        return self.TTS_PROVIDER


settings = Settings()





def get_settings() -> Settings:
    """Get or create settings instance."""
    return settings

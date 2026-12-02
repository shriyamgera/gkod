"""Settings for the API, the loader and the migrate command, read from the environment."""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

# api/migrations, next to the package. GKOD_MIGRATIONS points somewhere else.
DEFAULT_MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"


DEFAULT_ORIGINS = (
    "https://shriyamgera.github.io",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
)
ORIGIN = re.compile(r"^https?://[A-Za-z0-9.-]+(:\d{1,5})?$")
LABEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class SettingsError(Exception):
    """A setting is missing or wrong. The message is plain enough to show as it is."""


@dataclass(frozen=True)
class Settings:
    database_url: str
    # Most connections the API keeps open to the database.
    pool_max: int = 5
    # Seconds to wait for a database connection before answering "not reachable".
    db_timeout: float = 5.0
    # Longest a single SQL statement may run.
    statement_timeout_ms: int = 10_000
    migrations_dir: Path = DEFAULT_MIGRATIONS
    # Our model's server (mlx_lm.server on the Mac, see gkod_api/model.py). Empty: /make answers that it is off.
    model_url: str = ""
    # The name /make reports, so an answer says which adapter wrote it.
    model_label: str = "gkod"
    # Longest wait for one answer, in seconds.
    model_timeout: float = 180.0
    # The classic model's server for typed edits (ml/tree/serve.py, see gkod_api/edits.py). Empty: the language model
    # answers every request.
    edits_url: str = ""
    # Web pages that may call the API from a browser: the live site and the local dev servers.
    allowed_origins: tuple[str, ...] = DEFAULT_ORIGINS


def _int(env: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise SettingsError(f"{name} must be a whole number, not {raw!r}.") from None
    if not low <= value <= high:
        raise SettingsError(f"{name} must be between {low} and {high}, not {value}.")
    return value


def get_settings(env: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env
    url = env.get("DATABASE_URL", "").strip()
    if not url:
        raise SettingsError(
            "DATABASE_URL is not set. Point it at the parts database, for example "
            "postgresql://gkod:<password>@127.0.0.1:5432/gkod (see .env.example)."
        )
    migrations = env.get("GKOD_MIGRATIONS", "").strip()
    model_url = env.get("GKOD_MODEL_URL", "").strip().rstrip("/")
    if model_url and not ORIGIN.match(model_url):
        raise SettingsError(f"GKOD_MODEL_URL must be like http://127.0.0.1:8090, not {model_url!r}.")
    edits_url = env.get("GKOD_EDITS_URL", "").strip().rstrip("/")
    if edits_url and not ORIGIN.match(edits_url):
        raise SettingsError(f"GKOD_EDITS_URL must be like http://127.0.0.1:8091, not {edits_url!r}.")
    label = env.get("GKOD_MODEL_LABEL", "").strip() or "gkod"
    if not LABEL.match(label):
        raise SettingsError(f"GKOD_MODEL_LABEL is up to 64 letters, digits, '.', '_' and '-', not {label!r}.")
    raw_origins = env.get("GKOD_ALLOWED_ORIGINS")
    origins = DEFAULT_ORIGINS if raw_origins is None else tuple(o.strip().rstrip("/") for o in raw_origins.split(",") if o.strip())
    for origin in origins:
        if not ORIGIN.match(origin):
            raise SettingsError(f"GKOD_ALLOWED_ORIGINS holds web addresses like https://example.com, not {origin!r}.")
    return Settings(
        database_url=url,
        pool_max=_int(env, "GKOD_DB_POOL_MAX", 5, 1, 50),
        db_timeout=float(_int(env, "GKOD_DB_TIMEOUT", 5, 1, 60)),
        statement_timeout_ms=_int(env, "GKOD_STATEMENT_TIMEOUT_MS", 10_000, 100, 600_000),
        migrations_dir=Path(migrations) if migrations else DEFAULT_MIGRATIONS,
        model_url=model_url,
        model_label=label,
        model_timeout=float(_int(env, "GKOD_MODEL_TIMEOUT", 180, 5, 900)),
        edits_url=edits_url,
        allowed_origins=origins,
    )

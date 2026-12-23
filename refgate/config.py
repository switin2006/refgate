import os
from dataclasses import dataclass
from pathlib import Path


def _required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is not set")
    return value


def database_url() -> str:
    return _required("DATABASE_URL")


@dataclass(frozen=True)
class Settings:
    database_url: str
    data_dir: Path
    # The only account until real ones arrive in M2.
    dev_username: str
    dev_password: str
    reconcile_seconds: float = 60

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=database_url(),
            data_dir=Path(_required("REFGATE_DATA_DIR")),
            dev_username=_required("REFGATE_DEV_USERNAME"),
            dev_password=_required("REFGATE_DEV_PASSWORD"),
            reconcile_seconds=float(os.environ.get("REFGATE_RECONCILE_SECONDS", "60")),
        )

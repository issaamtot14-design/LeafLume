import os
import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

DATA = Path(__file__).parent / "data"


class Issue(Exception):
    def __init__(self, msg: str, fix: str = "check the arguments", code: int = 2, label: str = "input"):
        super().__init__(msg)
        self.fix, self.code, self.label = fix, code, label


def load(p: Path) -> dict[str, Any]:
    return tomllib.loads(p.read_text(encoding="utf8"))


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    database: Path = Path(".leads/leads.sqlite")
    workbook_folder: Path | None = None
    online: bool = False
    lia_approved: bool = False
    allow_named: bool = False
    ni_licensed: bool = False
    permitted_domains: list[str] = []
    osm_file: Path = Path("united-kingdom-latest.osm.pbf")
    screen_days: int = Field(default=28, ge=1, le=28)
    retention_days: int = Field(default=365, ge=1)
    max_employees: int = Field(default=20, ge=1)
    max_sites: int = Field(default=500, ge=1)
    psi_per_minute: int = Field(default=30, ge=1, le=600)
    psi_shortlist: int = Field(default=0, ge=0, le=200)
    concurrency: int = Field(default=48, ge=1, le=50)
    trades_file: Path = DATA / "trades.toml"
    exclusions_file: Path = DATA / "exclusions.toml"
    weights: dict[str, int] = {
        "no_site": 40,
        "broken_site": 35,
        "social_only": 35,
        "not_mobile": 20,
        "no_https": 15,
        "slow": 10,
        "outdated": 10,
        "new_business": 10,
        "reachable": 10,
    }
    ttl: dict[str, int] = {
        "ch": 30,
        "dns": 7,
        "audit": 30,
        "negative": 7,
        "psi": 30,
        "postcodes": 90,
        "robots": 1,
    }
    limits: dict[str, tuple[int, int]] = {
        "ch": (500, 3000),
        "postcodes": (250, 1500),
        "bulk": (4, 8),
        "overture": (96, 192),
        "psi": (10, 50),
        "dns": (12000, 50000),
        "web": (3000, 12000),
        "places": (0, 0),
    }
    ch_key: SecretStr = SecretStr("")
    psi_key: SecretStr = SecretStr("")
    contact_url: str = ""

    @model_validator(mode="after")
    def validate_settings(self) -> "Settings":
        for key in ("weights", "ttl", "limits"):
            default = type(self).model_fields[key].default
            v = getattr(self, key)
            if v.keys() - default.keys():
                raise ValueError("unknown setting")
            setattr(self, key, default | v)
        if (
            any(x < 0 for a in self.limits.values() for x in a)
            or any(x < 0 for x in self.weights.values())
            or min(self.ttl.values()) < 1
            or self.limits["places"] != (0, 0)
        ):
            raise ValueError("invalid cap")
        return self

    @property
    def ready(self) -> bool:
        u = urlsplit(self.contact_url)
        return bool(
            u.scheme == "https"
            and u.hostname
            and "." in u.hostname
            and not u.hostname.endswith((".invalid", ".example"))
            and not u.username
            and not u.query
        )

    @property
    def agent(self) -> str:
        return "LeaflumeResearch/1.0 (+" + self.contact_url + ")"


def data_home() -> Path:
    """Resolve this portable installation relative to the code, with no global changes."""
    if override := os.getenv("LEADS_HOME"):
        return Path(override).expanduser().resolve()
    project = Path(__file__).resolve().parents[2]
    if (project / "Windows-layout.txt").is_file():
        private = project.parent / "Private"
        if not (private / "config.toml").is_file() or not (private / ".env").is_file():
            raise Issue(
                "incomplete Leaflume folder",
                "keep Private with its .env and config.toml next to leadgen",
            )
        return private
    return Path.cwd().resolve()


def settings() -> Settings:
    root = data_home()
    p = root / "config.toml"
    config = load(p) if p.exists() else {}
    if config.keys() & {"ch_key", "psi_key", "contact_url"}:
        raise Issue("secrets belong in .env")
    env = dotenv_values(root / ".env", interpolate=False, encoding="utf-8-sig")
    s = Settings(
        **config,
        ch_key=SecretStr(env.get("CH_API_KEY") or ""),
        psi_key=SecretStr(env.get("PSI_API_KEY") or ""),
        contact_url=env.get("LEADS_CONTACT_URL") or "",
    )
    for k in ("database", "osm_file", "trades_file", "exclusions_file"):
        setattr(s, k, root / getattr(s, k))
    if s.workbook_folder is not None:
        s.workbook_folder = (root / s.workbook_folder).resolve()
    return s

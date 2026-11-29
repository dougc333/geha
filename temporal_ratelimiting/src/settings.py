from dataclasses import dataclass
import os
from pathlib import Path

@dataclass(frozen=True)
class Settings:
    root: Path = Path(__file__).resolve().parents[1]
    legacy_root: Path = Path(os.getenv("TEMPORAL_CRAWLER_ROOT", "/Users/dc/geha/temporal_crawler"))
    legacy_url: str = os.getenv("TEMPORAL_CRAWLER_URL", "http://127.0.0.1:4190").rstrip("/")
    @property
    def output(self) -> Path: return self.legacy_root / "output"
    @property
    def pdf(self) -> Path: return self.legacy_root / "pdf"
    @property
    def ui_dist(self) -> Path: return self.root / "ui" / "dist"

settings = Settings()

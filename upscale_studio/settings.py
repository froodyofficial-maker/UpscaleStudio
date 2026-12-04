"""Small JSON-backed settings store."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .paths import app_data_dir, default_output_dir, default_work_dir

DEFAULTS: dict[str, Any] = {
    "output_dir": str(default_output_dir()),
    "work_dir": str(default_work_dir()),
    "target": "4K",
    "image_target": "4x",
    "image_format": "png",
    "library_filter": "all",
    "style": "live",
    "codec": "h264",
    "quality": "very_high",
    "gpu_id": 0,
    "tta": False,
    "tile": 0,
    "preview_seconds": 5,
    "library_sort": "newest",
    "window_geometry": None,
}


class Settings:
    def __init__(self, path: Path | None = None):
        self.path = path or (app_data_dir() / "settings.json")
        self.data: dict[str, Any] = dict(DEFAULTS)
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self.data.update({k: v for k, v in loaded.items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass

    def get(self, key: str) -> Any:
        return self.data.get(key, DEFAULTS.get(key))

    def set(self, key: str, value: Any) -> None:
        self.data[key] = value
        self.save()

    def save(self) -> None:
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass

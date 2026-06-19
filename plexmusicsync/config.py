from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from platformdirs import user_config_dir


APP_NAME = "plexmusicsync"
DEFAULT_PLEX_URL = "http://192.168.68.75:32400/"
DEFAULT_PLEX_TOKEN = "H28HLcAyStky5sBf8Wdo"
DEFAULT_DESTINATION = str(Path.home() / "Music" / "GarminSync")
DEFAULT_PATH_MAPPINGS = [
    {"plex_prefix": "/media/music", "local_prefix": "Z:\\"},
]


@dataclass
class PathMapping:
    plex_prefix: str
    local_prefix: str


@dataclass
class AppConfig:
    plex_url: str = DEFAULT_PLEX_URL
    plex_token: str = DEFAULT_PLEX_TOKEN
    destination: str = DEFAULT_DESTINATION
    path_mappings: list[PathMapping] = field(
        default_factory=lambda: [PathMapping(**item) for item in DEFAULT_PATH_MAPPINGS]
    )
    selected_playlist_keys: list[str] = field(default_factory=list)


def config_path() -> Path:
    return Path(user_config_dir(APP_NAME)) / "config.json"


def load_config() -> AppConfig:
    path = config_path()
    if not path.exists():
        return AppConfig()

    data = json.loads(path.read_text(encoding="utf-8"))
    raw_mappings = data.get("path_mappings") or DEFAULT_PATH_MAPPINGS
    mappings = [PathMapping(**item) for item in raw_mappings]
    return AppConfig(
        plex_url=data.get("plex_url") or DEFAULT_PLEX_URL,
        plex_token=data.get("plex_token") or DEFAULT_PLEX_TOKEN,
        destination=data.get("destination") or DEFAULT_DESTINATION,
        path_mappings=mappings,
        selected_playlist_keys=[str(item) for item in data.get("selected_playlist_keys", [])],
    )


def save_config(config: AppConfig) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(config), indent=2), encoding="utf-8")

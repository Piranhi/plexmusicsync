from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from plexapi.server import PlexServer

from .config import AppConfig


@dataclass(frozen=True)
class PlaylistSummary:
    rating_key: str
    title: str
    leaf_count: int


@dataclass(frozen=True)
class Track:
    rating_key: str
    title: str
    artist: str
    album: str
    index: int | None
    source_path: Path


def connect(config: AppConfig) -> PlexServer:
    if not config.plex_url or not config.plex_token:
        raise ValueError("Plex URL and token are required.")
    return PlexServer(config.plex_url, config.plex_token)


def music_playlists(plex: PlexServer) -> list[PlaylistSummary]:
    playlists = []
    for playlist in plex.playlists():
        if getattr(playlist, "playlistType", "") != "audio":
            continue
        playlists.append(
            PlaylistSummary(
                rating_key=str(playlist.ratingKey),
                title=playlist.title,
                leaf_count=int(getattr(playlist, "leafCount", 0) or 0),
            )
        )
    return sorted(playlists, key=lambda item: item.title.casefold())


def playlist_tracks(plex: PlexServer, rating_key: str) -> list[Track]:
    playlist = plex.fetchItem(int(rating_key))
    tracks = []
    for item in playlist.items():
        path = first_media_file(item)
        if path is None:
            continue
        tracks.append(
            Track(
                rating_key=str(item.ratingKey),
                title=item.title or "Unknown Title",
                artist=getattr(item, "grandparentTitle", None) or "Unknown Artist",
                album=getattr(item, "parentTitle", None) or "Unknown Album",
                index=getattr(item, "index", None),
                source_path=Path(path),
            )
        )
    return tracks


def playlist_title(plex: PlexServer, rating_key: str) -> str:
    return plex.fetchItem(int(rating_key)).title


def first_media_file(item: object) -> str | None:
    for media in getattr(item, "media", []) or []:
        for part in getattr(media, "parts", []) or []:
            file_path = getattr(part, "file", None)
            if file_path:
                return str(file_path)
    return None


def unmapped_paths(tracks: Iterable[Track]) -> list[Path]:
    return [track.source_path for track in tracks if not track.source_path.exists()]

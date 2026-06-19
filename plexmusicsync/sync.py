from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

from .config import PathMapping
from .plex_client import Track


MANIFEST_NAME = ".plexmusicsync-manifest.json"
INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass(frozen=True)
class PlannedTrack:
    rating_key: str
    position: int
    title: str
    artist: str
    album: str
    source_path: Path
    destination_path: Path
    exists: bool
    changed: bool


@dataclass(frozen=True)
class SyncPlan:
    playlist_title: str
    destination: Path
    playlist_file: Path
    tracks: list[PlannedTrack]
    stale_files: list[Path]
    missing_sources: list[Path]


@dataclass(frozen=True)
class SyncResult:
    copied: list[Path]
    skipped: list[Path]
    removed: list[Path]
    playlist_file: Path
    missing_sources: list[Path]


def build_sync_plan(
    tracks: list[Track],
    destination_root: Path,
    mappings: list[PathMapping],
    playlist_title: str = "Playlist",
) -> SyncPlan:
    playlist_folder = clean_name(playlist_title) or "Playlist"
    destination = destination_root / playlist_folder
    playlist_file = destination / f"{playlist_folder}.m3u"
    manifest = load_manifest(destination)
    planned = []
    seen_destinations: set[str] = set()
    missing_sources = []

    for position, track in enumerate(tracks, start=1):
        mapped_source = map_source_path(track.source_path, mappings)
        destination_path = unique_destination_path(
            destination,
            track,
            position,
            seen_destinations,
        )
        seen_destinations.add(path_key(destination_path))

        if not mapped_source.exists():
            missing_sources.append(mapped_source)

        existing_entry = manifest.get(track.rating_key)
        changed = (
            not destination_path.exists()
            or existing_entry is None
            or existing_entry.get("source_path") != str(mapped_source)
            or existing_entry.get("destination_path") != str(destination_path)
            or existing_entry.get("source_mtime") != source_mtime(mapped_source)
            or existing_entry.get("source_size") != source_size(mapped_source)
        )

        planned.append(
            PlannedTrack(
                rating_key=track.rating_key,
                position=position,
                title=track.title,
                artist=track.artist,
                album=track.album,
                source_path=mapped_source,
                destination_path=destination_path,
                exists=mapped_source.exists(),
                changed=changed,
            )
        )

    planned_by_rating_key = {
        track.rating_key: track.destination_path for track in planned
    }
    current_destination_keys = {path_key(path) for path in planned_by_rating_key.values()}
    stale_files = []
    for rating_key, entry in manifest.items():
        previous_destination = Path(entry["destination_path"])
        if path_key(previous_destination) in current_destination_keys:
            continue
        current_destination = planned_by_rating_key.get(rating_key)
        if current_destination is None:
            stale_files.append(previous_destination)
        elif path_key(previous_destination) != path_key(current_destination):
            stale_files.append(Path(entry["destination_path"]))

    return SyncPlan(
        playlist_title=playlist_title,
        destination=destination,
        playlist_file=playlist_file,
        tracks=planned,
        stale_files=stale_files,
        missing_sources=missing_sources,
    )


def sync_plan(plan: SyncPlan, remove_stale: bool = True) -> SyncResult:
    return sync_plan_with_progress(plan, remove_stale=remove_stale)


def sync_plan_with_progress(
    plan: SyncPlan,
    remove_stale: bool = True,
    progress: Callable[[dict], None] | None = None,
) -> SyncResult:
    copied = []
    skipped = []
    removed = []
    manifest = {}

    plan.destination.mkdir(parents=True, exist_ok=True)
    total_steps = len(plan.tracks) + (len(plan.stale_files) if remove_stale else 0) + 1
    completed_steps = 0

    def report(status: str, current: str = "") -> None:
        if progress is None:
            return
        progress(
            {
                "status": status,
                "current": current,
                "completed_steps": completed_steps,
                "total_steps": total_steps,
                "copied": len(copied),
                "skipped": len(skipped),
                "removed": len(removed),
                "missing": len(plan.missing_sources),
            }
        )

    report("running", "Preparing playlist folder")

    for track in plan.tracks:
        report("running", f"{track.position:03d} - {track.artist} - {track.title}")
        if not track.exists:
            completed_steps += 1
            continue

        track.destination_path.parent.mkdir(parents=True, exist_ok=True)
        if track.changed:
            shutil.copy2(track.source_path, track.destination_path)
            copied.append(track.destination_path)
        else:
            skipped.append(track.destination_path)

        manifest[track.rating_key] = {
            "title": track.title,
            "artist": track.artist,
            "album": track.album,
            "source_path": str(track.source_path),
            "destination_path": str(track.destination_path),
            "source_mtime": source_mtime(track.source_path),
            "source_size": source_size(track.source_path),
        }
        completed_steps += 1

    if remove_stale:
        for stale_file in plan.stale_files:
            report("running", f"Removing stale file: {stale_file.name}")
            if is_inside(stale_file, plan.destination) and stale_file.exists():
                stale_file.unlink()
                removed.append(stale_file)
            completed_steps += 1

    report("running", f"Writing playlist: {plan.playlist_file.name}")
    write_m3u(plan)
    save_manifest(plan.destination, manifest)
    prune_empty_dirs(plan.destination)
    completed_steps += 1
    report("complete", "Sync complete")

    return SyncResult(
        copied=copied,
        skipped=skipped,
        removed=removed,
        playlist_file=plan.playlist_file,
        missing_sources=plan.missing_sources,
    )


def map_source_path(source_path: Path, mappings: list[PathMapping]) -> Path:
    source_text = str(source_path)
    source_norm = normalize_path_text(source_text)

    for mapping in sorted(mappings, key=lambda item: len(item.plex_prefix), reverse=True):
        plex_prefix = normalize_path_text(mapping.plex_prefix).rstrip("/")
        if source_norm == plex_prefix or source_norm.startswith(f"{plex_prefix}/"):
            suffix = source_norm[len(plex_prefix) :].lstrip("/")
            local_prefix = Path(mapping.local_prefix)
            return local_prefix.joinpath(*suffix.split("/")) if suffix else local_prefix

    return source_path


def unique_destination_path(
    destination: Path,
    track: Track,
    position: int,
    seen_destinations: set[str],
) -> Path:
    extension = track.source_path.suffix
    artist = clean_name(track.artist) or "Unknown Artist"
    title = clean_name(track.title) or f"Track {position:03d}"
    base_name = clean_name(f"{position:03d} - {artist} - {title}") or f"Track {position:03d}"

    candidate = destination / f"{base_name}{extension}"
    if path_key(candidate) not in seen_destinations:
        return candidate

    digest = hashlib.sha1(track.rating_key.encode("utf-8")).hexdigest()[:8]
    return destination / f"{base_name} [{digest}]{extension}"


def write_m3u(plan: SyncPlan) -> None:
    lines = ["#EXTM3U"]
    for track in plan.tracks:
        if track.exists:
            lines.append(f"#EXTINF:-1,{track.artist} - {track.title}")
            lines.append(track.destination_path.name)
    plan.playlist_file.write_text("\n".join(lines) + "\n", encoding="utf-8")


def clean_name(value: str) -> str:
    cleaned = INVALID_FILENAME_CHARS.sub("_", value).strip().rstrip(".")
    return re.sub(r"\s+", " ", cleaned)


def load_manifest(destination: Path) -> dict[str, dict]:
    path = destination / MANIFEST_NAME
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_manifest(destination: Path, manifest: dict[str, dict]) -> None:
    path = destination / MANIFEST_NAME
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def normalize_path_text(value: str) -> str:
    text = value.replace("\\", "/")
    if re.match(r"^[A-Za-z]:/", text):
        return str(PureWindowsPath(value)).replace("\\", "/").casefold()
    if value.startswith("\\\\"):
        return str(PureWindowsPath(value)).replace("\\", "/").casefold()
    return str(PurePosixPath(text))


def path_key(path: Path) -> str:
    return str(path.resolve() if path.exists() else path).casefold()


def source_mtime(path: Path) -> float | None:
    return path.stat().st_mtime if path.exists() else None


def source_size(path: Path) -> int | None:
    return path.stat().st_size if path.exists() else None


def is_inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def prune_empty_dirs(destination: Path) -> None:
    for child in sorted(destination.rglob("*"), key=lambda item: len(item.parts), reverse=True):
        if child.is_dir():
            try:
                child.rmdir()
            except OSError:
                pass

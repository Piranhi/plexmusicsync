from pathlib import Path

from plexmusicsync.config import PathMapping
from plexmusicsync.plex_client import Track
from plexmusicsync.sync import build_sync_plan, clean_name, map_source_path, sync_plan


def test_clean_name_removes_windows_reserved_characters():
    assert clean_name('A<B>C:D"E/F\\G|H?I*') == "A_B_C_D_E_F_G_H_I_"


def test_map_source_path_posix_to_unc():
    mapped = map_source_path(
        Path("/volume1/music/Artist/Album/song.mp3"),
        [PathMapping("/volume1/music", r"\\ugreen-nas\music")],
    )

    assert str(mapped) == r"\\ugreen-nas\music\Artist\Album\song.mp3"


def test_map_source_path_posix_to_mapped_drive():
    mapped = map_source_path(
        Path("/media/music/Artist/Album/song.mp3"),
        [PathMapping("/media/music", "Z:\\")],
    )

    assert str(mapped) == r"Z:\Artist\Album\song.mp3"


def test_sync_copies_and_removes_stale_files(tmp_path):
    source = tmp_path / "source"
    destination = tmp_path / "dest"
    source.mkdir()
    first = source / "first.mp3"
    second = source / "second.mp3"
    first.write_bytes(b"one")
    second.write_bytes(b"two")

    first_track = Track("1", "First", "Artist", "Album", 1, first)
    second_track = Track("2", "Second", "Artist", "Album", 2, second)

    initial_plan = build_sync_plan(
        [first_track, second_track],
        destination,
        [],
        playlist_title="Running Mix",
    )
    initial_result = sync_plan(initial_plan)

    assert len(initial_result.copied) == 2
    assert (destination / "Running Mix" / "001 - Artist - First.mp3").exists()
    assert (destination / "Running Mix" / "Running Mix.m3u").read_text(
        encoding="utf-8"
    ) == (
        "#EXTM3U\n"
        "#EXTINF:-1,Artist - First\n"
        "001 - Artist - First.mp3\n"
        "#EXTINF:-1,Artist - Second\n"
        "002 - Artist - Second.mp3\n"
    )

    next_plan = build_sync_plan(
        [second_track],
        destination,
        [],
        playlist_title="Running Mix",
    )
    next_result = sync_plan(next_plan)

    assert len(next_result.removed) == 2
    assert not (destination / "Running Mix" / "001 - Artist - First.mp3").exists()
    assert not (destination / "Running Mix" / "002 - Artist - Second.mp3").exists()
    assert (destination / "Running Mix" / "001 - Artist - Second.mp3").exists()

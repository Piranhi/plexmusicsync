# Plex Music Sync

A small local web app for selecting a Plex music playlist and syncing its files into a folder that can be copied to a Garmin watch with Garmin Express.

The app does not download/transcode from Plex. It uses Plex to discover playlist contents, then copies the original local/NAS music files into a destination folder. That keeps quality intact and makes repeat syncs fast.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
plexmusicsync
```

Open <http://127.0.0.1:5055>.

## Plex Token

This personal build has your Plex URL and token pre-filled in the app. You can still edit them from the settings form if the token changes.

Plex documents several ways to find a token; one common route is:

1. Open a media item in Plex Web.
2. Choose **Get Info**.
3. Choose **View XML**.
4. Copy the `X-Plex-Token` value from the URL.

## Path Mapping

Plex stores the file path as seen by the Plex server. If your Plex server sees music as:

```text
/volume1/music/Artist/Album/Track.mp3
```

but this Windows machine sees the same files as:

```text
\\ugreen-nas\music\Artist\Album\Track.mp3
```

add a path mapping in the app:

```text
Plex prefix: /volume1/music
Local prefix: \\ugreen-nas\music
```

If Plex and this machine see exactly the same paths, no mapping is needed.

For the Ugreen NAS, the job is to identify these two equivalent folders:

- **Plex prefix:** the start of the path Plex reports for a track.
- **Local prefix:** the Windows path to the same folder, usually a UNC share like `\\ugreen-nas\music` or a mapped drive like `Z:\music`.

The easiest way to find the Plex prefix is to run a sync plan first. If files are missing, the app will show the exact paths Plex returned. Take the common beginning of those paths and map it to the matching NAS share in Windows.

Examples:

```text
Plex reports: /volume1/Music/Daft Punk/Discovery/One More Time.flac
Windows sees: \\ugreen-nas\Music\Daft Punk\Discovery\One More Time.flac

Plex prefix: /volume1/Music
Local prefix: \\ugreen-nas\Music
```

```text
Plex reports: /mnt/media/music/Daft Punk/Discovery/One More Time.flac
Windows sees: Z:\Daft Punk\Discovery\One More Time.flac

Plex prefix: /mnt/media/music
Local prefix: Z:\
```

## Sync Behavior

- Copies playlist tracks into `Artist\Album\NN - Title.ext` when metadata is available.
- Keeps a manifest in the destination folder at `.plexmusicsync-manifest.json`.
- Adds new files on later syncs.
- Removes files previously created by this app when they are no longer in the selected playlist.
- Avoids overwriting unrelated files in the destination.

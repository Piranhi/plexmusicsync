from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock, Thread
from time import time
from uuid import uuid4

from flask import Flask, flash, jsonify, redirect, render_template, request, url_for
from waitress import serve

from .config import AppConfig, PathMapping, load_config, save_config
from .plex_client import connect, music_playlists, playlist_title, playlist_tracks
from .sync import build_sync_plan, sync_plan_with_progress


@dataclass
class SyncJob:
    id: str
    playlist_title: str
    playlist_count: int = 1
    current_playlist_index: int = 0
    status: str = "queued"
    current: str = "Queued"
    completed_steps: int = 0
    total_steps: int = 1
    copied: int = 0
    skipped: int = 0
    removed: int = 0
    missing: int = 0
    error: str | None = None
    playlist_file: str = ""
    playlist_files: list[str] = field(default_factory=list)
    started_at: float = field(default_factory=time)
    finished_at: float | None = None


jobs: dict[str, SyncJob] = {}
jobs_lock = Lock()


def create_app() -> Flask:
    app = Flask(__name__)
    app.secret_key = "local-dev-only"

    @app.get("/")
    def index():
        config = load_config()
        playlists = []
        error = None
        if config.plex_url and config.plex_token:
            try:
                playlists = music_playlists(connect(config))
            except Exception as exc:  # Plex/network errors should be visible in the UI.
                error = str(exc)
        return render_template(
            "index.html",
            config=config,
            playlists=playlists,
            error=error,
        )

    @app.post("/settings")
    def settings():
        mappings = []
        plex_prefixes = request.form.getlist("plex_prefix")
        local_prefixes = request.form.getlist("local_prefix")
        for plex_prefix, local_prefix in zip(plex_prefixes, local_prefixes):
            if plex_prefix.strip() and local_prefix.strip():
                mappings.append(
                    PathMapping(
                        plex_prefix=plex_prefix.strip(),
                        local_prefix=local_prefix.strip(),
                    )
                )

        config = AppConfig(
            plex_url=request.form.get("plex_url", "").strip(),
            plex_token=request.form.get("plex_token", "").strip(),
            destination=request.form.get("destination", "").strip(),
            path_mappings=mappings,
            selected_playlist_keys=load_config().selected_playlist_keys,
        )
        save_config(config)
        flash("Settings saved.")
        return redirect(url_for("index"))

    @app.post("/playlists/selection")
    def save_playlist_selection():
        config = load_config()
        config.selected_playlist_keys = request.form.getlist("playlist_key")
        save_config(config)
        flash(f"Saved {len(config.selected_playlist_keys)} playlist selections.")
        return redirect(url_for("index"))

    @app.post("/playlists/sync")
    def sync_selected_playlists():
        config = load_config()
        submitted_keys = request.form.getlist("playlist_key")
        if submitted_keys:
            config.selected_playlist_keys = submitted_keys
            save_config(config)
        selected_keys = config.selected_playlist_keys
        if not selected_keys:
            flash("Choose at least one playlist to sync.")
            return redirect(url_for("index"))

        job = SyncJob(
            id=uuid4().hex,
            playlist_title="Selected playlists",
            playlist_count=len(selected_keys),
        )
        with jobs_lock:
            jobs[job.id] = job

        worker = Thread(
            target=run_batch_sync_job,
            args=(job.id, selected_keys, config, True),
            daemon=True,
        )
        worker.start()

        return redirect(url_for("sync_progress", job_id=job.id))

    @post_or_get("/playlist/<rating_key>/plan", app)
    def plan(rating_key: str):
        config = load_config()
        if not config.destination:
            flash("Choose a destination folder before planning a sync.")
            return redirect(url_for("index"))

        try:
            plex = connect(config)
            title = playlist_title(plex, rating_key)
            tracks = playlist_tracks(plex, rating_key)
            sync_preview = build_sync_plan(
                tracks,
                Path(config.destination),
                config.path_mappings,
                playlist_title=title,
            )
        except Exception as exc:
            flash(f"Could not build sync plan: {exc}")
            return redirect(url_for("index"))

        return render_template(
            "plan.html",
            rating_key=rating_key,
            plan=sync_preview,
        )

    @app.post("/playlist/<rating_key>/sync")
    def sync(rating_key: str):
        config = load_config()
        remove_stale = request.form.get("remove_stale") == "on"
        try:
            plex = connect(config)
            title = playlist_title(plex, rating_key)
        except Exception as exc:
            flash(f"Sync failed: {exc}")
            return redirect(url_for("index"))

        job = SyncJob(id=uuid4().hex, playlist_title=title)
        with jobs_lock:
            jobs[job.id] = job

        worker = Thread(
            target=run_sync_job,
            args=(job.id, rating_key, config, remove_stale),
            daemon=True,
        )
        worker.start()

        return redirect(url_for("sync_progress", job_id=job.id))

    @app.get("/sync/<job_id>")
    def sync_progress(job_id: str):
        with jobs_lock:
            job = jobs.get(job_id)
        if job is None:
            flash("That sync job is no longer available.")
            return redirect(url_for("index"))
        return render_template("progress.html", job=job)

    @app.get("/sync/<job_id>/status")
    def sync_status(job_id: str):
        with jobs_lock:
            job = jobs.get(job_id)
            if job is None:
                return jsonify({"status": "missing", "error": "Job not found"}), 404
            payload = job.__dict__.copy()
        return jsonify(payload)

    return app


def run_sync_job(
    job_id: str,
    rating_key: str,
    config: AppConfig,
    remove_stale: bool,
) -> None:
    def update(**changes):
        with jobs_lock:
            job = jobs[job_id]
            for key, value in changes.items():
                setattr(job, key, value)

    try:
        update(status="running", current="Loading Plex playlist")
        plex = connect(config)
        title = playlist_title(plex, rating_key)
        tracks = playlist_tracks(plex, rating_key)
        sync_preview = build_sync_plan(
            tracks,
            Path(config.destination),
            config.path_mappings,
            playlist_title=title,
        )
        update(
            playlist_title=sync_preview.playlist_title,
            playlist_file=str(sync_preview.playlist_file),
            total_steps=len(sync_preview.tracks)
            + (len(sync_preview.stale_files) if remove_stale else 0)
            + 1,
        )

        def report(progress):
            update(**progress)

        result = sync_plan_with_progress(
            sync_preview,
            remove_stale=remove_stale,
            progress=report,
        )
        update(
            status="complete",
            current="Sync complete",
            copied=len(result.copied),
            skipped=len(result.skipped),
            removed=len(result.removed),
            missing=len(result.missing_sources),
            playlist_file=str(result.playlist_file),
            finished_at=time(),
        )
    except Exception as exc:
        update(status="error", current="Sync failed", error=str(exc), finished_at=time())


def run_batch_sync_job(
    job_id: str,
    rating_keys: list[str],
    config: AppConfig,
    remove_stale: bool,
) -> None:
    def update(**changes):
        with jobs_lock:
            job = jobs[job_id]
            for key, value in changes.items():
                setattr(job, key, value)

    try:
        update(status="running", current="Loading selected playlists")
        plex = connect(config)
        plans = []
        total_steps = 0
        for rating_key in rating_keys:
            title = playlist_title(plex, rating_key)
            tracks = playlist_tracks(plex, rating_key)
            plan = build_sync_plan(
                tracks,
                Path(config.destination),
                config.path_mappings,
                playlist_title=title,
            )
            plans.append(plan)
            total_steps += len(plan.tracks) + (len(plan.stale_files) if remove_stale else 0) + 1

        update(total_steps=max(total_steps, 1), playlist_count=len(plans))

        completed_offset = 0
        total_copied = 0
        total_skipped = 0
        total_removed = 0
        total_missing = 0
        playlist_files = []

        for index, plan in enumerate(plans, start=1):
            update(
                playlist_title=plan.playlist_title,
                current_playlist_index=index,
                current=f"Playlist {index} of {len(plans)}: {plan.playlist_title}",
                playlist_file=str(plan.playlist_file),
            )

            def report(progress):
                update(
                    status="running",
                    current=(
                        f"Playlist {index} of {len(plans)} - "
                        f"{plan.playlist_title}: {progress['current']}"
                    ),
                    completed_steps=completed_offset + progress["completed_steps"],
                    total_steps=total_steps,
                    copied=total_copied + progress["copied"],
                    skipped=total_skipped + progress["skipped"],
                    removed=total_removed + progress["removed"],
                    missing=total_missing + progress["missing"],
                )

            result = sync_plan_with_progress(
                plan,
                remove_stale=remove_stale,
                progress=report,
            )
            total_copied += len(result.copied)
            total_skipped += len(result.skipped)
            total_removed += len(result.removed)
            total_missing += len(result.missing_sources)
            completed_offset += len(plan.tracks) + (len(plan.stale_files) if remove_stale else 0) + 1
            playlist_files.append(str(result.playlist_file))
            update(
                copied=total_copied,
                skipped=total_skipped,
                removed=total_removed,
                missing=total_missing,
                completed_steps=completed_offset,
                playlist_files=playlist_files,
            )

        update(
            status="complete",
            playlist_title="Selected playlists",
            current=f"Synced {len(plans)} playlists",
            completed_steps=total_steps,
            copied=total_copied,
            skipped=total_skipped,
            removed=total_removed,
            missing=total_missing,
            playlist_files=playlist_files,
            finished_at=time(),
        )
    except Exception as exc:
        update(status="error", current="Batch sync failed", error=str(exc), finished_at=time())


def post_or_get(rule: str, app: Flask):
    def decorator(func):
        app.add_url_rule(rule, view_func=func, methods=["GET", "POST"])
        return func

    return decorator


def main() -> None:
    app = create_app()
    print("Plex Music Sync running at http://127.0.0.1:5055")
    serve(app, host="127.0.0.1", port=5055)


if __name__ == "__main__":
    main()

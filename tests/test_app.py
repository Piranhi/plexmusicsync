from plexmusicsync.app import SyncJob, create_app, jobs, jobs_lock


def test_sync_progress_status_endpoint_reports_job():
    app = create_app()
    job = SyncJob(
        id="test-job",
        playlist_title="Running Chilled",
        status="running",
        current="001 - Artist - Track",
        completed_steps=2,
        total_steps=10,
        copied=1,
    )
    with jobs_lock:
        jobs[job.id] = job

    try:
        client = app.test_client()
        response = client.get("/sync/test-job/status")

        assert response.status_code == 200
        assert response.json["playlist_title"] == "Running Chilled"
        assert response.json["completed_steps"] == 2
        assert response.json["copied"] == 1
    finally:
        with jobs_lock:
            jobs.pop(job.id, None)


def test_sync_progress_status_endpoint_reports_batch_fields():
    app = create_app()
    job = SyncJob(
        id="batch-job",
        playlist_title="Selected playlists",
        playlist_count=3,
        current_playlist_index=2,
        playlist_files=["C:/Music/One/One.m3u", "C:/Music/Two/Two.m3u"],
    )
    with jobs_lock:
        jobs[job.id] = job

    try:
        client = app.test_client()
        response = client.get("/sync/batch-job/status")

        assert response.status_code == 200
        assert response.json["playlist_count"] == 3
        assert response.json["current_playlist_index"] == 2
        assert response.json["playlist_files"] == [
            "C:/Music/One/One.m3u",
            "C:/Music/Two/Two.m3u",
        ]
    finally:
        with jobs_lock:
            jobs.pop(job.id, None)

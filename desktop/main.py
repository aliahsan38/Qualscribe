import sys


def selftest():
    """Checks the bundled ffmpeg, splitting, Word export and the audio player without opening a window."""
    import os
    import tempfile
    import time
    from pathlib import Path
    from qualscribe.core import Job, ffmpeg_exe, run_ffmpeg
    d = Path(tempfile.mkdtemp())
    run_ffmpeg(["-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=f=300:d=400", "-c:a", "aac", str(d / "t.m4a")])
    job = Job.create(d / "jobs", d / "t.m4a", 3)
    job.ensure_part_audio(0)
    for i in range(job.n_parts):
        job.save_part(i, "[00:01] Interviewer: পরীক্ষা")
    job.save_english("\n".join("[00:00:01] Interviewer: test" for _ in range(job.n_parts)))
    _, docx = job.build_outputs()
    assert job.bilingual_docx_path.exists()
    import google.genai  # noqa: F401
    from qualscribe.gui import ASSETS
    assert (ASSETS / "icon_256.png").exists(), "app icon missing from the build"
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QUrl
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    player = QMediaPlayer()
    player.setAudioOutput(QAudioOutput())
    player.setSource(QUrl.fromLocalFile(str(job.ensure_playback_audio())))
    for _ in range(100):
        app.processEvents()
        if player.duration() > 0:
            break
        time.sleep(0.05)
    assert player.duration() > 0, "audio player could not load the file"
    print(f"selftest ok: ffmpeg={Path(ffmpeg_exe()).name} parts={job.n_parts} docx={docx.stat().st_size}B "
          f"player={player.duration() // 1000}s")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        from qualscribe.gui import main
        main()

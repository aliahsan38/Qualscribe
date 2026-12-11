"""Tests with Gemini and Firebase simulated (no network needed).
Run:  QT_QPA_PLATFORM=offscreen python -m pytest tests -q
"""
import os
import subprocess
import types
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "desktop"))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fake_firebase import FakeFirebase  # noqa: E402


class FakeEngine:
    model = "fake-model"

    def __init__(self, fail_once=False, drop_line=False):
        self.calls, self.fail_once, self.drop_line = [], fail_once, drop_line

    def transcribe(self, audio, prompt, audio_seconds=0):
        from qualscribe.engines import ServerBusy
        self.calls.append(prompt)
        if self.fail_once and len(self.calls) == 2:
            raise ServerBusy("busy (503)")
        n = len(self.calls)
        return {"text": f"[00:01] Interviewer: প্রশ্ন {n}\n[00:30] Respondent: উত্তর {n}", "finish_reason": "STOP",
                "model": self.model}

    def generate_text(self, prompt):
        lines = prompt.split("Lines to translate:\n", 1)[1].strip().splitlines()
        out = []
        for i, l in enumerate(lines):
            if self.drop_line and i == 1 and len(lines) > 10:
                continue  # simulate a merged/missing line in a big batch
            out.append(l.replace("প্রশ্ন", "question").replace("উত্তর", "answer"))
        return {"text": "\n".join(out), "finish_reason": "STOP", "model": self.model}


@pytest.fixture(scope="session")
def audio(tmp_path_factory):
    from qualscribe.core import ffmpeg_exe
    d = tmp_path_factory.mktemp("audio")
    seg, out = d / "seg.wav", d / "interview.m4a"
    subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=f=300:d=7,apad=pad_dur=1.5", "-t", "8.5", str(seg)], check=True)
    subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-stream_loop", "100", "-i", str(seg),
                    "-t", "720", "-c:a", "aac", str(out)], check=True)
    return out


@pytest.fixture
def done_job(audio, tmp_path):
    import qualscribe.engines as E
    from qualscribe.core import Job
    E.time = types.SimpleNamespace(sleep=lambda s: None)
    job = Job.create(tmp_path / "jobs", audio, 5)
    assert E.run_job(job, FakeEngine(), "PROMPT", 0, lambda m: None, lambda d, n: None, lambda: False)
    return job


def test_split_transcribe_retry(audio, tmp_path):
    import qualscribe.engines as E
    from qualscribe.core import Job
    E.time = types.SimpleNamespace(sleep=lambda s: None)
    job = Job.create(tmp_path / "jobs", audio, 5)
    assert job.n_parts == 3
    assert Job.create(tmp_path / "jobs", audio, 5).dir == job.dir
    logs, eng = [], FakeEngine(fail_once=True)
    assert E.run_job(job, eng, "PROMPT", 0, logs.append, lambda d, n: None, lambda: False)
    assert any("busy" in l for l in logs)
    assert "Do NOT repeat" in eng.calls[-1]
    txt = job.bangla_text()
    assert txt.startswith("[00:00:01] Interviewer:") and "[00:05:" in txt
    assert job.status_label == "Transcribed"


def test_edit_translate_export(done_job):
    from docx import Document
    from qualscribe.engines import translate_text
    job = done_job
    edited = job.bangla_text().replace("প্রশ্ন 1", "প্রশ্ন এক (সংশোধিত)")
    job.save_bangla(edited)
    assert "সংশোধিত" in job.bangla_text() and job.status_label == "Edited"
    en = translate_text(FakeEngine(), job.bangla_text(), lambda m: None, lambda d, n: None, lambda: False)
    assert en.count("\n") == job.bangla_text().strip().count("\n")
    assert "Interviewer: question" in en
    job.save_english(en)
    job.set_final(True)
    job.build_outputs()
    assert job.status_label == "Final + English"
    d = Document(job.docx_path)
    assert any("সংশোধিত" in p.text for p in d.paragraphs)
    assert any("final" in p.text for p in d.paragraphs)
    t = Document(job.bilingual_docx_path).tables[0]
    assert len(t.rows) == 1 + len(job.bangla_text().strip().splitlines())
    assert t.rows[1].cells[0].text == "00:00:01" and t.rows[1].cells[1].text == "Interviewer"
    assert "question" in t.rows[1].cells[3].text
    assert any("question" in p.text for p in Document(job.english_docx_path).paragraphs)


def test_translation_misaligned_lines_recovered():
    from qualscribe.engines import translate_text
    src = "\n".join(f"[00:00:{i:02d}] Respondent: উত্তর {i}" for i in range(12))
    out = translate_text(FakeEngine(drop_line=True), src, print, lambda d, n: None, lambda: False, batch=12)
    lines = out.splitlines()
    assert len(lines) == 12 and lines[1].startswith("[00:00:01] Respondent: answer")


def test_accounts_request_approve_revoke():
    from qualscribe.cloud import Cloud, CloudError, PermissionDenied
    fb = FakeFirebase()
    fb.add_admin("admin@x.org", "adminpass1")
    user = Cloud("k", "p", http=fb)
    user.sign_up("rahim@x.org", "pass12345")
    assert user.ensure_profile()["status"] == "new"
    user.claim_device("dev-1", "PC")
    assert user.fetch_key() is None and not user.is_admin()
    with pytest.raises(PermissionDenied):
        user.set_fields(f"users/{user.uid}", {"status": "approved"})
    with pytest.raises(PermissionDenied):
        user.set_fields(f"apiKeys/{user.uid}", {"key": "mine"})
    with pytest.raises(PermissionDenied):
        user.admin_users()
    user.request_access("Rahim", "BRAC", "10 IDIs")
    assert user.profile()["status"] == "requested"

    admin = Cloud("k", "p", http=fb)
    admin.sign_in("admin@x.org", "adminpass1")
    assert admin.is_admin()
    users = admin.admin_users()
    assert users[0]["email"] == "rahim@x.org" and users[0]["status"] == "requested"
    admin.admin_approve(users[0]["_id"], " AIza-rahim-key ")
    assert user.fetch_key() == "AIza-rahim-key"

    # session restore from refresh token works; wrong password doesn't
    again = Cloud("k", "p", http=fb)
    again.restore(user.uid, user.email, user.refresh_token)
    assert again.fetch_key() == "AIza-rahim-key"
    with pytest.raises(CloudError):
        Cloud("k", "p", http=fb).sign_in("rahim@x.org", "wrong")

    admin.admin_set_status(user.uid, "revoked")
    assert user.fetch_key() is None
    with pytest.raises(PermissionDenied):
        user.request_access("Rahim", "BRAC", "again")


def _window(tmp_path, monkeypatch, fb, accounts=True):
    import qualscribe.cloud as cloudmod
    import qualscribe.config as cfg
    from qualscribe import gui
    monkeypatch.setattr(cfg, "DATA_DIR", tmp_path / "appdata")
    monkeypatch.setattr(cfg, "SETTINGS_FILE", tmp_path / "appdata" / "settings.json")
    monkeypatch.setattr(cloudmod, "configured", lambda: accounts)
    monkeypatch.setattr(gui.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda *a, **k: None)
    from qualscribe.cloud import Cloud
    return gui, gui.MainWindow(cloud_factory=lambda: Cloud("k", "p", http=fb))


def test_gui_accounts_one_computer_and_admin(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    fb = FakeFirebase()
    fb.add_admin("admin@x.org", "adminpass1")
    gui, w = _window(tmp_path, monkeypatch, fb)

    # first start: sign-in dialog -> create account
    def fake_exec(dlg):
        dlg.tabs.setCurrentIndex(1)
        dlg.up_email.setText("rahim@x.org")
        dlg.up_pw.setText("pass12345")
        dlg.up_pw2.setText("pass12345")
        dlg.go()
        return dlg.result()
    monkeypatch.setattr(gui.SignInDialog, "exec", fake_exec)
    assert w.startup()
    assert w.cloud.email == "rahim@x.org" and w.key_source() is None
    assert w.btn_request.isVisibleTo(w) and w.tabs.indexOf(w.admin_tab) < 0
    uid = w.cloud.uid
    assert fb.docs[f"users/{uid}"]["device_id"] == w.s["device_id"]

    # admin approves directly in Firestore
    fb.docs[f"users/{uid}"]["status"] = "approved"
    fb.docs[f"apiKeys/{uid}"] = {"key": "AIza-team"}
    w.load_account(claim=False)
    assert w.team_key == "AIza-team" and w.key_source() == "team"
    assert "AIza-team" not in (tmp_path / "appdata" / "settings.json").read_text()  # never written to disk

    # same account signs in on another computer -> this one is pushed out on next check
    fb.docs[f"users/{uid}"]["device_id"] = "other-pc"
    fb.docs[f"users/{uid}"]["device_name"] = "LAPTOP-2"
    monkeypatch.setattr(gui.SignInDialog, "exec", lambda dlg: 0)  # user declines to sign in again
    assert not w.recheck_access()
    assert w.team_key is None and w.s["refresh_token"] == ""

    # admin window shows the Admin tab with requests
    fb.docs[f"users/{uid}"].update(status="requested", device_id="other-pc")
    gui2, a = _window(tmp_path / "admin", monkeypatch, fb)

    def admin_exec(dlg):
        dlg.in_email.setText("admin@x.org")
        dlg.in_pw.setText("adminpass1")
        dlg.go()
        return dlg.result()
    monkeypatch.setattr(gui2.SignInDialog, "exec", admin_exec)
    assert a.startup() and a.admin
    a.tabs.setCurrentWidget(a.admin_tab)
    assert a.users_table.rowCount() == 2 and a.users_table.item(0, 3).text() == "requested"  # requests listed first
    assert "Admin (1)" in a.tabs.tabText(a.tabs.indexOf(a.admin_tab))
    a.close()
    w.close()


def test_gui_review_window(done_job, tmp_path, monkeypatch):
    import time as _t
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from qualscribe.review import ReviewWindow
    w = ReviewWindow(done_job, lambda: FakeEngine())
    w.show()
    for _ in range(100):  # wait for playback audio to be prepared
        app.processEvents()
        if done_job.playback_path.exists() and w.player is not None:
            break
        _t.sleep(0.1)
    assert done_job.playback_path.exists()
    assert not w.en_panel.isVisible()
    # edit + save
    new = w.bn.toPlainText().replace("প্রশ্ন 2", "প্রশ্ন দুই")
    cur = w.bn.textCursor()
    cur.select(cur.SelectionType.Document)
    cur.insertText(new)  # like typing: marks the document as modified
    assert w.modified()
    w.save()
    assert "প্রশ্ন দুই" in done_job.bangla_text() and not w.modified()
    # time -> line lookup used for highlighting
    from qualscribe.core import line_seconds
    blk = w.bn.block_at_time(301)
    doc = w.bn.document()
    assert line_seconds(doc.findBlockByNumber(blk).text()) <= 301 < line_seconds(doc.findBlockByNumber(blk + 1).text())
    # translate (runs in a thread)
    w.translate()
    for _ in range(100):
        app.processEvents()
        if w.tthread is None:
            break
        _t.sleep(0.05)
    assert w.en_panel.isVisible() and "question" in w.en.toPlainText()
    assert done_job.english_docx_path.exists() and done_job.bilingual_docx_path.exists()
    # click a Bangla line -> matching English line highlighted
    w.bn.setFocus()
    cur = w.bn.textCursor()
    cur.movePosition(cur.MoveOperation.Start)
    cur.movePosition(cur.MoveOperation.Down)
    w.bn.setTextCursor(cur)
    assert w.en._pair_sel and w.en._pair_sel[0].cursor.block().text().startswith("[00:00:30]")
    w.chk_final.setChecked(True)
    assert done_job.is_final
    w.close()

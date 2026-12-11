"""Main window (PySide6): accounts, transcription, my transcripts, admin."""

from __future__ import annotations

import shutil
import sys
import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget,
    QVBoxLayout, QWidget,
)

from . import APP_NAME, __version__
from . import cloud as cloudmod
from .cloud import Cloud, CloudError, NotSignedIn
from .config import device_name, jobs_root, load_settings, save_settings
from .core import AUDIO_EXTENSIONS, DEFAULT_MODEL, DEFAULT_PROMPT, Job, fmt_ts
from .engines import EngineError, GeminiEngine, run_job
from .review import ReviewWindow
from .updater import check_for_update

AI_STUDIO_KEYS = "https://aistudio.google.com/apikey"
ASSETS = Path(__file__).resolve().parent / "assets"


def app_icon():
    icon = QIcon()
    for name in ("icon_16.png", "icon_32.png", "icon_48.png", "icon_256.png", "icon.png"):
        if (ASSETS / name).exists():
            icon.addFile(str(ASSETS / name))
    return icon
STATUS_TEXT = {
    "new": "no team access yet",
    "requested": "team access requested - waiting for approval",
    "approved": "team access active",
    "rejected": "team access request not approved",
    "revoked": "team access removed",
}


def open_path(path):
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def busy_cursor(fn):
    def wrapper(*a, **k):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            return fn(*a, **k)
        finally:
            QApplication.restoreOverrideCursor()
    return wrapper


# ---------------------------------------------------------------- worker

class Worker(QObject):
    log = Signal(str)
    progress = Signal(int, int)
    prepared = Signal(object)
    finished = Signal(str, str)  # done|stopped|error, message

    def __init__(self, settings, engine, source=None, job=None):
        super().__init__()
        self.s, self.engine, self.source, self.job = settings, engine, source, job
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        try:
            if self.job is None:
                self.log.emit("Reading the audio and finding pauses to cut at...")
                self.job = Job.create(jobs_root(self.s), self.source, self.s["chunk_min"])
            self.prepared.emit(self.job)
            m = self.job.manifest
            self.log.emit(f"{m['source_name']}: {fmt_ts(m['duration'])}, {self.job.n_parts} parts, "
                          f"{len(self.job.done_parts())} already done.")
            ok = run_job(self.job, self.engine, self.s["prompt"], self.s["pause_s"],
                         self.log.emit, self.progress.emit, lambda: self._stop)
            if self.job.done_parts():
                self.job.build_outputs()
            self.finished.emit("done" if ok else "stopped", "")
        except EngineError as e:
            if self.job is not None and self.job.done_parts():
                self.job.build_outputs()
            self.finished.emit("error", str(e))
        except Exception as e:
            self.finished.emit("error", f"{type(e).__name__}: {e}")


# ---------------------------------------------------------------- dialogs

class SignInDialog(QDialog):
    def __init__(self, cloud, email="", parent=None):
        super().__init__(parent)
        self.cloud = cloud
        self.setWindowTitle(f"{APP_NAME} - sign in")
        self.setMinimumWidth(440)
        lay = QVBoxLayout(self)
        head = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(QPixmap(str(ASSETS / "icon_256.png")).scaled(56, 56, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        head.addWidget(logo)
        head.addWidget(QLabel(f"<span style='font-size:22px; font-weight:700; color:#0F1E24'>Qual</span>"
                              f"<span style='font-size:22px; color:#0F1E24'>scribe</span><br>"
                              "<span style='color:#4F5F66'>Interview transcription for qualitative research</span>"), 1)
        lay.addLayout(head)
        lay.addWidget(QLabel("Sign in, or create an account if you are new."))
        self.tabs = QTabWidget()
        # sign in
        w1 = QWidget()
        f1 = QFormLayout(w1)
        self.in_email = QLineEdit(email)
        self.in_pw = QLineEdit()
        self.in_pw.setEchoMode(QLineEdit.Password)
        f1.addRow("Email:", self.in_email)
        f1.addRow("Password:", self.in_pw)
        forgot = QPushButton("Forgot password?")
        forgot.setFlat(True)
        forgot.clicked.connect(self.forgot)
        f1.addRow("", forgot)
        # create
        w2 = QWidget()
        f2 = QFormLayout(w2)
        self.up_email, self.up_pw, self.up_pw2 = QLineEdit(), QLineEdit(), QLineEdit()
        self.up_pw.setEchoMode(QLineEdit.Password)
        self.up_pw2.setEchoMode(QLineEdit.Password)
        f2.addRow("Email:", self.up_email)
        f2.addRow("Password:", self.up_pw)
        f2.addRow("Repeat password:", self.up_pw2)
        f2.addRow(QLabel("After creating your account you can request team access."))
        self.tabs.addTab(w1, "Sign in")
        self.tabs.addTab(w2, "Create account")
        lay.addWidget(self.tabs)
        self.msg = QLabel("")
        self.msg.setWordWrap(True)
        self.msg.setStyleSheet("color:#b00020")
        lay.addWidget(self.msg)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Continue")
        bb.button(QDialogButtonBox.Cancel).setText("Quit")
        bb.accepted.connect(self.go)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.in_pw.returnPressed.connect(self.go)

    @busy_cursor
    def go(self):
        try:
            if self.tabs.currentIndex() == 0:
                self.cloud.sign_in(self.in_email.text().strip(), self.in_pw.text())
            else:
                if self.up_pw.text() != self.up_pw2.text():
                    self.msg.setText("The passwords don't match.")
                    return
                if len(self.up_pw.text()) < 8:
                    self.msg.setText("Use at least 8 characters for your password.")
                    return
                self.cloud.sign_up(self.up_email.text().strip(), self.up_pw.text())
        except CloudError as e:
            self.msg.setText(str(e))
            return
        self.accept()

    def forgot(self):
        email = self.in_email.text().strip()
        if not email:
            self.msg.setText("Type your email above, then click 'Forgot password?'.")
            return
        try:
            self.cloud.send_password_reset(email)
            self.msg.setStyleSheet("color:#1a7f37")
            self.msg.setText("If that account exists, a password-reset email is on its way.")
        except CloudError as e:
            self.msg.setText(str(e))


class RequestAccessDialog(QDialog):
    def __init__(self, profile, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Request team access")
        self.setMinimumWidth(460)
        lay = QFormLayout(self)
        lay.addRow(QLabel("The administrator will review your request. When it is approved, "
                          "a Gemini key is added to your account automatically."))
        self.name = QLineEdit(profile.get("name", ""))
        self.aff = QLineEdit(profile.get("affiliation", ""))
        self.aff.setPlaceholderText("e.g. BRAC JPGSPH, MPH student 2026")
        self.note = QPlainTextEdit(profile.get("note", ""))
        self.note.setPlaceholderText("What will you transcribe? (study name, number of interviews...)")
        self.note.setMaximumHeight(90)
        lay.addRow("Full name:", self.name)
        lay.addRow("Affiliation:", self.aff)
        lay.addRow("Purpose:", self.note)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Send request")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addRow(bb)

    def _ok(self):
        if not self.name.text().strip():
            QMessageBox.information(self, "Request", "Please enter your name.")
            return
        self.accept()


class ApproveDialog(QDialog):
    def __init__(self, user, model, parent=None):
        super().__init__(parent)
        self.model = model
        self.setWindowTitle(f"Give a key to {user.get('name') or user.get('email')}")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            f"<b>{user.get('name', '')}</b> &lt;{user.get('email', '')}&gt;<br>{user.get('affiliation', '')}<br>"
            f"<i>{user.get('note', '')}</i>"))
        lay.addWidget(QLabel(
            "1. Open AI Studio and click <b>Create API key</b> (name it after this person, e.g. "
            f"<i>IDI - {user.get('name') or user.get('email')}</i>).<br>2. Copy the key and paste it below.<br>"
            "Use one key per person - then you can see each person's usage and delete their key at any time."))
        open_btn = QPushButton("Open AI Studio API keys page")
        open_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(AI_STUDIO_KEYS)))
        lay.addWidget(open_btn, alignment=Qt.AlignLeft)
        row = QHBoxLayout()
        self.key = QLineEdit()
        self.key.setPlaceholderText("Paste the new Gemini API key")
        test = QPushButton("Test key")
        test.clicked.connect(self.test)
        row.addWidget(self.key, 1)
        row.addWidget(test)
        lay.addLayout(row)
        self.msg = QLabel("")
        self.msg.setWordWrap(True)
        lay.addWidget(self.msg)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Approve and assign key")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    @busy_cursor
    def test(self):
        try:
            GeminiEngine(self.key.text().strip(), self.model).test_key()
            self.msg.setStyleSheet("color:#1a7f37")
            self.msg.setText("The key works.")
        except Exception as e:
            self.msg.setStyleSheet("color:#b00020")
            self.msg.setText(f"Key test failed: {e}")

    def _ok(self):
        if len(self.key.text().strip()) < 20:
            self.msg.setStyleSheet("color:#b00020")
            self.msg.setText("Paste the full key first.")
            return
        self.accept()


class SettingsDialog(QDialog):
    def __init__(self, s, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(580)
        self.s = dict(s)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.key = QLineEdit(s["personal_api_key"])
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("Optional - from aistudio.google.com → Get API key")
        form.addRow("My own Gemini key:", self.key)
        self.use_own = QCheckBox("Use my own key even when I have team access")
        self.use_own.setChecked(s["use_personal_key"])
        form.addRow("", self.use_own)
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.addItems([DEFAULT_MODEL])
        self.model.setCurrentText(s["model"])
        form.addRow("Model:", self.model)
        self.chunk = QSpinBox()
        self.chunk.setRange(3, 20)
        self.chunk.setValue(s["chunk_min"])
        self.chunk.setSuffix(" min")
        form.addRow("Part length:", self.chunk)
        self.pause = QSpinBox()
        self.pause.setRange(0, 300)
        self.pause.setValue(s["pause_s"])
        self.pause.setSuffix(" s")
        form.addRow("Pause between parts:", self.pause)
        lay.addLayout(form)
        lay.addWidget(QLabel("Transcription instructions (prompt):"))
        self.prompt = QPlainTextEdit(s["prompt"])
        self.prompt.setMinimumHeight(220)
        lay.addWidget(self.prompt)
        reset = QPushButton("Restore default instructions")
        reset.clicked.connect(lambda: self.prompt.setPlainText(DEFAULT_PROMPT))
        lay.addWidget(reset, alignment=Qt.AlignLeft)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def result_settings(self):
        self.s.update(personal_api_key=self.key.text().strip(), use_personal_key=self.use_own.isChecked(),
                      model=self.model.currentText().strip() or DEFAULT_MODEL, chunk_min=self.chunk.value(),
                      pause_s=self.pause.value(), prompt=self.prompt.toPlainText().strip() or DEFAULT_PROMPT)
        return self.s


class ChangePasswordDialog(QDialog):
    def __init__(self, cloud, parent=None):
        super().__init__(parent)
        self.cloud = cloud
        self.setWindowTitle("Change password")
        lay = QFormLayout(self)
        self.new, self.new2 = QLineEdit(), QLineEdit()
        for w in (self.new, self.new2):
            w.setEchoMode(QLineEdit.Password)
        lay.addRow("New password:", self.new)
        lay.addRow("Repeat new password:", self.new2)
        self.msg = QLabel("")
        self.msg.setStyleSheet("color:#b00020")
        lay.addRow(self.msg)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._go)
        bb.rejected.connect(self.reject)
        lay.addRow(bb)

    @busy_cursor
    def _go(self):
        if self.new.text() != self.new2.text():
            self.msg.setText("The passwords don't match.")
            return
        if len(self.new.text()) < 8:
            self.msg.setText("Use at least 8 characters.")
            return
        try:
            self.cloud.change_password(self.new.text())
        except CloudError as e:
            self.msg.setText(str(e))
            return
        self.accept()


# ---------------------------------------------------------------- main window

class MainWindow(QMainWindow):
    update_found = Signal(str, str)

    def __init__(self, cloud_factory=Cloud):
        super().__init__()
        self.s = load_settings()
        self.accounts = cloudmod.configured()
        self.cloud = cloud_factory() if self.accounts else None
        self.profile, self.team_key, self.admin = {}, None, False
        self.thread = self.worker = self.current_job = None
        self.source = None
        self.reviews = {}
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(980, 680)

        central = QWidget()
        root = QVBoxLayout(central)
        self.update_bar = QLabel("")
        self.update_bar.setStyleSheet("background:#fff4ce; padding:8px; border-radius:4px;")
        self.update_bar.setOpenExternalLinks(True)
        self.update_bar.hide()
        root.addWidget(self.update_bar)

        acc = QHBoxLayout()
        self.account_label = QLabel()
        self.account_label.setWordWrap(True)
        acc.addWidget(self.account_label, 1)
        self.btn_request = QPushButton("Request team access")
        self.btn_request.clicked.connect(self.request_access)
        self.btn_refresh = QPushButton("Check status")
        self.btn_refresh.clicked.connect(lambda: self.load_account(claim=False, quiet=False))
        self.btn_pw = QPushButton("Change password")
        self.btn_pw.clicked.connect(lambda: ChangePasswordDialog(self.cloud, self).exec())
        self.btn_signout = QPushButton("Sign out")
        self.btn_signout.clicked.connect(self.sign_out)
        btn_settings = QPushButton("Settings")
        btn_settings.clicked.connect(self.open_settings)
        for b in (self.btn_request, self.btn_refresh, btn_settings, self.btn_pw, self.btn_signout):
            acc.addWidget(b)
        root.addLayout(acc)
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        root.addWidget(line)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_transcribe_tab(), "Transcribe")
        self.tabs.addTab(self._build_history_tab(), "My transcripts")
        self.admin_tab = self._build_admin_tab()
        self.tabs.currentChanged.connect(self._tab_changed)
        root.addWidget(self.tabs)
        self.setCentralWidget(central)
        self.setAcceptDrops(True)

        self.update_found.connect(self._show_update)
        threading.Thread(target=lambda: (lambda r: r and self.update_found.emit(*r))(check_for_update()),
                         daemon=True).start()
        self.refresh_account_bar()

    # ============================================================ startup / accounts
    def startup(self):
        """Called once after the window is shown. Returns False if the user chose to quit."""
        if not self.accounts:
            self.log("Accounts are not set up in this copy of the app - add your own Gemini key in Settings.")
            self.refresh_account_bar()
            return True
        if self.s.get("refresh_token"):
            try:
                busy_cursor(self.cloud.restore)(self.s["uid"], self.s["email"], self.s["refresh_token"])
                return self.load_account(claim=False)
            except NotSignedIn:
                pass
            except CloudError as e:
                QMessageBox.warning(self, APP_NAME, f"{e}\nYou can still review saved transcripts.")
                self.refresh_account_bar()
                return True
        return self.sign_in()

    def sign_in(self):
        d = SignInDialog(self.cloud, self.s.get("email", ""), self)
        if not d.exec():
            return False
        self.s.update(uid=self.cloud.uid, email=self.cloud.email, refresh_token=self.cloud.refresh_token)
        save_settings(self.s)
        self.current_job = None
        return self.load_account(claim=True)

    def load_account(self, claim, quiet=True):
        """Load profile, enforce one-computer rule, fetch the team key into memory."""
        try:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            self.profile = self.cloud.ensure_profile() or {}
            if claim or not self.profile.get("device_id"):
                self.cloud.claim_device(self.s["device_id"], device_name())
                self.profile = self.cloud.profile() or {}
            elif self.profile.get("device_id") != self.s["device_id"]:
                QApplication.restoreOverrideCursor()
                QMessageBox.information(
                    self, APP_NAME,
                    f"Your account is now in use on another computer ({self.profile.get('device_name', 'unknown')}).\n\n"
                    "An account can be used on one computer at a time. Sign in again to use it here "
                    "(the other computer will then be signed out).")
                self._forget_session()
                return self.sign_in()
            else:
                self.cloud.claim_device(self.s["device_id"], device_name())  # updates last_seen
            self.team_key = self.cloud.fetch_key() if self.profile.get("status") == "approved" else None
            self.admin = self.cloud.is_admin()
        except NotSignedIn:
            QApplication.restoreOverrideCursor()
            self._forget_session()
            return self.sign_in()
        except CloudError as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, APP_NAME, str(e))
        finally:
            QApplication.restoreOverrideCursor()
        self.refresh_account_bar()
        if not quiet:
            QMessageBox.information(self, APP_NAME, "Status: " + STATUS_TEXT.get(self.profile.get("status", "new"), "-"))
        return True

    def _forget_session(self):
        if self.cloud:
            self.cloud.sign_out()
        self.team_key, self.profile, self.admin = None, {}, False
        self.s.update(refresh_token="", uid="")
        save_settings(self.s)

    def sign_out(self):
        if self.busy():
            QMessageBox.information(self, APP_NAME, "Stop the current transcription first.")
            return
        for w in list(self.reviews.values()):
            w.close()
        self._forget_session()
        self.current_job = None
        self.refresh_account_bar()
        if not self.sign_in():
            self.close()

    def request_access(self):
        d = RequestAccessDialog(self.profile, self)
        if d.exec():
            try:
                busy_cursor(self.cloud.request_access)(d.name.text().strip(), d.aff.text().strip(),
                                                       d.note.toPlainText().strip())
                self.profile = self.cloud.profile() or {}
                QMessageBox.information(self, APP_NAME, "Request sent. Click 'Check status' later to see if it was approved.")
            except CloudError as e:
                QMessageBox.warning(self, APP_NAME, str(e))
            self.refresh_account_bar()

    def refresh_account_bar(self):
        signed_in = bool(self.accounts and self.cloud and self.cloud.uid)
        status = self.profile.get("status", "new")
        parts = []
        if signed_in:
            parts.append(f"Signed in as <b>{self.cloud.email}</b>" + ("  ·  <b>admin</b>" if self.admin else ""))
            color = "#1a7f37" if status == "approved" and self.team_key else ("#9a6700" if status == "requested" else "#555")
            parts.append(f"<span style='color:{color}'>{STATUS_TEXT.get(status, status)}</span>")
        key = self.key_source()
        parts.append("Key: " + {"team": "team key", "own": "your own key"}.get(key, "<span style='color:#b00020'>none</span>"))
        self.account_label.setText("  ·  ".join(parts))
        self.btn_request.setVisible(signed_in and status in ("new", "rejected"))
        self.btn_refresh.setVisible(signed_in and status in ("requested", "approved", "revoked", "rejected"))
        self.btn_pw.setVisible(signed_in)
        self.btn_signout.setVisible(signed_in)
        idx = self.tabs.indexOf(self.admin_tab)
        if self.admin and idx < 0:
            self.tabs.addTab(self.admin_tab, "Admin")
        elif not self.admin and idx >= 0:
            self.tabs.removeTab(idx)
        self.refresh_history()

    def key_source(self):
        if self.s["use_personal_key"] and self.s["personal_api_key"]:
            return "own"
        if self.team_key:
            return "team"
        if self.s["personal_api_key"]:
            return "own"
        return None

    def engine_factory(self):
        src = self.key_source()
        if src is None:
            raise EngineError("No Gemini key available. Request team access, or add your own key in Settings.")
        return GeminiEngine(self.team_key if src == "team" else self.s["personal_api_key"], self.s["model"])

    def recheck_access(self):
        """Before using the team key: still this computer? still approved? (picks up revocations)"""
        if not (self.accounts and self.cloud and self.cloud.uid) or self.key_source() != "team":
            return True
        try:
            p = busy_cursor(self.cloud.profile)() or {}
        except CloudError as e:
            QMessageBox.warning(self, APP_NAME, str(e))
            return False
        if p.get("device_id") != self.s["device_id"]:
            self.load_account(claim=False)
            return False
        if p.get("status") != "approved":
            self.profile, self.team_key = p, None
            self.refresh_account_bar()
            QMessageBox.warning(self, APP_NAME, "Your team access is no longer active.")
            return False
        return True

    # ============================================================ tabs
    def _tab_changed(self, i):
        if self.tabs.widget(i) is self.admin_tab:
            self.refresh_admin()
        elif i == 1:
            self.refresh_history()

    def _build_transcribe_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        pick = QHBoxLayout()
        self.file_label = QLabel("No file chosen. Click 'Choose audio file' or drag a file onto this window.")
        self.file_label.setWordWrap(True)
        pick.addWidget(self.file_label, 1)
        self.btn_choose = QPushButton("Choose audio file...")
        self.btn_choose.clicked.connect(self.choose_file)
        pick.addWidget(self.btn_choose)
        lay.addLayout(pick)
        ctl = QHBoxLayout()
        self.btn_start = QPushButton("▶  Start transcription")
        self.btn_start.setMinimumHeight(36)
        f = self.btn_start.font()
        f.setBold(True)
        self.btn_start.setFont(f)
        self.btn_start.clicked.connect(self._on_start_clicked)
        self.btn_start.setEnabled(False)
        self.btn_stop = QPushButton("■  Stop")
        self.btn_stop.setMinimumHeight(36)
        self.btn_stop.clicked.connect(self.stop)
        self.btn_stop.setEnabled(False)
        self.btn_review = QPushButton("Review && edit transcript")
        self.btn_review.setMinimumHeight(36)
        self.btn_review.setEnabled(False)
        self.btn_review.clicked.connect(lambda: self.current_job and self.open_review(self.current_job))
        for b in (self.btn_start, self.btn_stop, self.btn_review):
            ctl.addWidget(b)
        ctl.addStretch(1)
        lay.addLayout(ctl)
        self.progress = QProgressBar()
        self.progress.setFormat("%v / %m parts")
        lay.addWidget(self.progress)
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setFont(QFont("Consolas" if sys.platform == "win32" else "Monospace", 9))
        lay.addWidget(self.log_box, 1)
        return w

    def _build_history_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["File", "Length", "Status", "Last updated"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.doubleClicked.connect(lambda _: self._hist(self._hist_review))
        lay.addWidget(self.table)
        row = QHBoxLayout()
        for text, fn in [("Review && edit", self._hist_review), ("Download Word file", self._hist_save),
                         ("Continue transcribing", self._hist_resume), ("Open folder", lambda j: open_path(j.dir)),
                         ("Delete", self._hist_delete)]:
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, fn=fn: self._hist(fn))
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        return w

    def _build_admin_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel("Requests and users. Approving gives the person a Gemini key you create in AI Studio "
                             "(one key per person). Revoking removes their access at once - also delete their key "
                             "in AI Studio if you no longer want it to work anywhere."))
        self.users_table = QTableWidget(0, 7)
        self.users_table.setHorizontalHeaderLabels(["Email", "Name", "Affiliation", "Status", "Requested", "Computer", "Purpose"])
        self.users_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        self.users_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.users_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.users_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        lay.addWidget(self.users_table)
        row = QHBoxLayout()
        for text, fn in [("Refresh", self.refresh_admin), ("Approve / give new key...", self._admin_approve),
                         ("Reject request", lambda: self._admin_status("rejected")),
                         ("Revoke access", lambda: self._admin_status("revoked")),
                         ("Open AI Studio keys", lambda: QDesktopServices.openUrl(QUrl(AI_STUDIO_KEYS)))]:
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self._users = []
        return w

    # ============================================================ admin
    def refresh_admin(self):
        if not self.admin:
            return
        try:
            self._users = busy_cursor(self.cloud.admin_users)()
        except CloudError as e:
            QMessageBox.warning(self, APP_NAME, str(e))
            return
        t = self.users_table
        t.setRowCount(len(self._users))
        for r, u in enumerate(self._users):
            vals = [u.get("email", ""), u.get("name", ""), u.get("affiliation", ""), u.get("status", ""),
                    (u.get("requested_at") or "")[:16].replace("T", " "), u.get("device_name", ""), u.get("note", "")]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(v)
                if c == 3 and v == "requested":
                    item.setBackground(Qt.yellow)
                t.setItem(r, c, item)
        t.resizeColumnsToContents()
        n = sum(1 for u in self._users if u.get("status") == "requested")
        self.tabs.setTabText(self.tabs.indexOf(self.admin_tab), f"Admin ({n})" if n else "Admin")

    def _admin_selected(self):
        r = self.users_table.currentRow()
        if r < 0 or r >= len(self._users):
            QMessageBox.information(self, APP_NAME, "Select a person first.")
            return None
        return self._users[r]

    def _admin_approve(self):
        u = self._admin_selected()
        if not u:
            return
        d = ApproveDialog(u, self.s["model"], self)
        if d.exec():
            try:
                busy_cursor(self.cloud.admin_approve)(u["_id"], d.key.text().strip())
            except CloudError as e:
                QMessageBox.warning(self, APP_NAME, str(e))
            self.refresh_admin()
            if u["_id"] == self.cloud.uid:
                self.load_account(claim=False)

    def _admin_status(self, status):
        u = self._admin_selected()
        if not u:
            return
        verb = "Reject the request from" if status == "rejected" else "Remove team access for"
        if QMessageBox.question(self, APP_NAME, f"{verb} {u.get('email')}?") != QMessageBox.Yes:
            return
        try:
            busy_cursor(self.cloud.admin_set_status)(u["_id"], status)
        except CloudError as e:
            QMessageBox.warning(self, APP_NAME, str(e))
        if status == "revoked":
            QMessageBox.information(self, APP_NAME, "Access removed. To make sure the key can't be used anywhere, "
                                                    "also delete it in AI Studio (Open AI Studio keys).")
        self.refresh_admin()

    # ============================================================ transcription
    def log(self, msg):
        self.log_box.appendPlainText(f"{datetime.now():%H:%M:%S}  {msg}")

    def busy(self):
        return self.thread is not None and self.thread.isRunning()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = e.mimeData().urls()
        if urls and not self.busy():
            self.set_file(urls[0].toLocalFile())

    def choose_file(self):
        pattern = " ".join(f"*.{x}" for x in AUDIO_EXTENSIONS)
        path, _ = QFileDialog.getOpenFileName(self, "Choose interview audio", "", f"Audio files ({pattern});;All files (*)")
        if path:
            self.set_file(path)

    def set_file(self, path):
        self.source = Path(path)
        self.current_job = None
        self.file_label.setText(f"<b>{self.source.name}</b>  ({self.source.stat().st_size / 1e6:.1f} MB)")
        self.btn_start.setEnabled(True)
        self.btn_start.setText("▶  Start transcription")
        self.btn_review.setEnabled(False)
        self.tabs.setCurrentIndex(0)

    def _on_start_clicked(self):
        if self.current_job is not None and not self.current_job.complete:
            self.start(job=self.current_job)
        else:
            self.start()

    def start(self, job=None):
        if self.busy():
            return
        if job is None and self.source is None:
            return
        if not self.recheck_access():
            return
        try:
            engine = self.engine_factory()
        except EngineError as e:
            QMessageBox.warning(self, APP_NAME, str(e))
            return
        self.worker = Worker(dict(self.s), engine, source=None if job else self.source, job=job)
        self.thread = QThread()
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.log.connect(self.log)
        self.worker.progress.connect(lambda d, n: (self.progress.setMaximum(n), self.progress.setValue(d)))
        self.worker.prepared.connect(self._prepared)
        self.worker.finished.connect(self._finished)
        self.worker.finished.connect(self.thread.quit, Qt.DirectConnection)
        self.btn_start.setEnabled(False)
        self.btn_choose.setEnabled(False)
        self.btn_review.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.tabs.setCurrentIndex(0)
        self.thread.start()

    def stop(self):
        if self.worker:
            self.worker.stop()
            self.btn_stop.setEnabled(False)
            self.log("Stopping after the current step...")

    def _prepared(self, job):
        self.current_job = job
        self.file_label.setText(f"<b>{job.manifest['source_name']}</b>  ·  {fmt_ts(job.manifest['duration'])}  ·  {job.n_parts} parts")

    def _finished(self, status, message):
        self.thread.wait()
        self.btn_stop.setEnabled(False)
        self.btn_choose.setEnabled(True)
        complete = bool(self.current_job and self.current_job.complete)
        self.btn_start.setEnabled(not complete)
        self.btn_start.setText("▶  Continue transcription" if not complete else "▶  Start transcription")
        self.btn_review.setEnabled(complete)
        if status == "done":
            if QMessageBox.question(self, APP_NAME, "Transcription finished. Open it now to check it against the audio?") == QMessageBox.Yes:
                self.open_review(self.current_job)
        elif status == "error":
            self.log("Problem: " + message)
            QMessageBox.warning(self, APP_NAME, message)
        self.refresh_history()

    # ============================================================ review / history
    def open_review(self, job):
        key = str(job.dir)
        if key in self.reviews:
            self.reviews[key].raise_()
            self.reviews[key].activateWindow()
            return
        if not job.complete:
            QMessageBox.information(self, APP_NAME, "Finish transcribing all parts first ('Continue transcribing').")
            return

        def factory():
            if not self.recheck_access():
                raise EngineError("Access check failed.")
            return self.engine_factory()

        w = ReviewWindow(job, factory)
        w.closed.connect(lambda: (self.reviews.pop(key, None), self.refresh_history()))
        self.reviews[key] = w
        w.show()

    def refresh_history(self):
        if not hasattr(self, "table"):
            return
        self._jobs = Job.list_jobs(jobs_root(self.s))
        self.table.setRowCount(len(self._jobs))
        for r, j in enumerate(self._jobs):
            m = j.manifest
            for c, v in enumerate([m["source_name"], fmt_ts(m["duration"]), j.status_label,
                                   m.get("updated", "").replace("T", " ")]):
                self.table.setItem(r, c, QTableWidgetItem(v))

    def _hist(self, fn):
        r = self.table.currentRow()
        if r < 0 or r >= len(getattr(self, "_jobs", [])):
            QMessageBox.information(self, APP_NAME, "Select a transcript first.")
            return
        fn(self._jobs[r])

    def _hist_review(self, j):
        self.open_review(j)

    def _hist_save(self, j):
        if not j.done_parts():
            QMessageBox.information(self, APP_NAME, "Nothing transcribed yet.")
            return
        j.build_outputs()
        choices = [("Bangla transcript", j.docx_path)]
        if j.english_docx_path.exists():
            choices += [("English translation", j.english_docx_path), ("Bangla + English table", j.bilingual_docx_path)]
        src = choices[0][1]
        if len(choices) > 1:
            box = QMessageBox(self)
            box.setWindowTitle("Download Word file")
            box.setText("Which file?")
            btns = [box.addButton(name, QMessageBox.AcceptRole) for name, _ in choices]
            box.addButton(QMessageBox.Cancel)
            box.exec()
            if box.clickedButton() not in btns:
                return
            src = choices[btns.index(box.clickedButton())][1]
        dest, _ = QFileDialog.getSaveFileName(self, "Save Word file", str(Path.home() / src.name), "Word (*.docx)")
        if dest:
            shutil.copy2(src, dest)

    def _hist_resume(self, j):
        if j.complete:
            QMessageBox.information(self, APP_NAME, "This transcript is already complete.")
            return
        self.current_job = j
        self._prepared(j)
        self.start(job=j)

    def _hist_delete(self, j):
        if (self.busy() and self.current_job and self.current_job.dir == j.dir) or str(j.dir) in self.reviews:
            QMessageBox.information(self, APP_NAME, "Close it / stop it first.")
            return
        if QMessageBox.question(self, APP_NAME, f"Delete '{j.manifest['source_name']}' and its transcripts from this computer?") == QMessageBox.Yes:
            j.delete()
            if self.current_job and self.current_job.dir == j.dir:
                self.current_job = None
            self.refresh_history()

    # ============================================================ misc
    def open_settings(self):
        if self.busy():
            QMessageBox.information(self, APP_NAME, "Stop the current transcription before changing settings.")
            return
        d = SettingsDialog(self.s, self)
        if d.exec():
            self.s = d.result_settings()
            save_settings(self.s)
            self.refresh_account_bar()

    def _show_update(self, version, url):
        self.update_bar.setText(f"A new version ({version}) is available. <a href='{url}'>Download it here</a>, "
                                "then install it over this one.")
        self.update_bar.show()

    def closeEvent(self, e):
        for w in list(self.reviews.values()):
            if not w.close():
                e.ignore()
                return
        if self.busy():
            if QMessageBox.question(self, APP_NAME, "A transcription is running. Stop it and quit? Progress is saved.") != QMessageBox.Yes:
                e.ignore()
                return
            self.worker.stop()
            self.thread.quit()
            self.thread.wait(3000)
        e.accept()


def main():
    if sys.platform == "win32":  # show our icon (not Python's) on the taskbar when run from source
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Qualscribe.Desktop")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(app_icon())
    w = MainWindow()
    w.show()
    QTimer.singleShot(0, lambda: w.startup() or app.quit())
    sys.exit(app.exec())

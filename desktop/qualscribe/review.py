"""Review window: play the interview audio next to the transcript, edit, translate, export Word files."""

from __future__ import annotations

import bisect
import shutil
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QShortcut, QTextCursor, QTextFormat
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox,
    QPlainTextEdit, QPushButton, QSlider, QSplitter, QStyle, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from .core import fmt_ts, line_seconds, parse_line
from .engines import EngineError, translate_text

SPEEDS = [0.5, 0.75, 0.9, 1.0, 1.25, 1.5, 2.0]
BANGLA_FONTS = ["Nirmala UI", "Noto Sans Bengali", "Kohinoor Bangla", "Bangla Sangam MN", "Vrinda", "Noto Sans"]
HL_AUDIO = QColor("#fff2a8")
HL_PAIR = QColor("#dbeafe")


class TranscriptEdit(QPlainTextEdit):
    """Plain-text editor; double-clicking a line with a timestamp asks to play from there."""
    play_from = Signal(int)

    def __init__(self):
        super().__init__()
        f = QFont()
        f.setFamilies(BANGLA_FONTS)
        f.setPointSize(12)
        self.setFont(f)
        self.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self._audio_sel = []
        self._pair_sel = []
        self._index = []  # sorted (seconds, block_number)
        self._ts_blocks = {}
        self._dirty_index = True
        self.textChanged.connect(lambda: setattr(self, "_dirty_index", True))

    def mouseDoubleClickEvent(self, e):
        super().mouseDoubleClickEvent(e)
        secs = line_seconds(self.cursorForPosition(e.position().toPoint()).block().text())
        if secs is not None:
            self.play_from.emit(secs)

    def _rebuild_index(self):
        idx, by_ts = [], {}
        block = self.document().firstBlock()
        while block.isValid():
            text = block.text()
            secs = line_seconds(text)
            if secs is not None:
                idx.append((secs, block.blockNumber()))
                by_ts.setdefault(parse_line(text)[0], block.blockNumber())
            block = block.next()
        idx.sort()
        self._index, self._ts_blocks, self._dirty_index = idx, by_ts, False

    def block_at_time(self, secs):
        if self._dirty_index:
            self._rebuild_index()
        i = bisect.bisect_right([s for s, _ in self._index], secs) - 1
        return self._index[i][1] if i >= 0 else None

    def block_for_timestamp(self, ts):
        if self._dirty_index:
            self._rebuild_index()
        return self._ts_blocks.get(ts)

    def _selection(self, block_no, color):
        block = self.document().findBlockByNumber(block_no)
        if not block.isValid():
            return []
        sel = QTextEdit.ExtraSelection()
        sel.format.setBackground(color)
        sel.format.setProperty(QTextFormat.FullWidthSelection, True)
        cur = QTextCursor(block)
        cur.clearSelection()
        sel.cursor = cur
        return [sel]

    def set_audio_line(self, block_no, scroll=False):
        self._audio_sel = self._selection(block_no, HL_AUDIO) if block_no is not None else []
        self.setExtraSelections(self._pair_sel + self._audio_sel)
        if scroll and block_no is not None:
            self.scroll_to(block_no)

    def set_pair_line(self, block_no):
        self._pair_sel = self._selection(block_no, HL_PAIR) if block_no is not None else []
        self.setExtraSelections(self._pair_sel + self._audio_sel)
        if block_no is not None:
            self.scroll_to(block_no)

    def scroll_to(self, block_no):
        first = self.firstVisibleBlock().blockNumber()
        visible = max(3, self.viewport().height() // max(1, self.fontMetrics().lineSpacing()) // 2)
        if not (first <= block_no < first + visible):
            self.verticalScrollBar().setValue(max(0, block_no - 2))


class TranslateWorker(QObject):
    log = Signal(str)
    progress = Signal(int, int)
    done = Signal(object, str)  # english text or None, error message

    def __init__(self, engine, text):
        super().__init__()
        self.engine, self.text, self._stop = engine, text, False

    def run(self):
        try:
            out = translate_text(self.engine, self.text, self.log.emit, self.progress.emit, lambda: self._stop)
            self.done.emit(out, "")
        except EngineError as e:
            self.done.emit(None, str(e))
        except Exception as e:
            self.done.emit(None, f"{type(e).__name__}: {e}")


class ReviewWindow(QMainWindow):
    audio_ready = Signal(str)
    audio_failed = Signal(str)
    closed = Signal()

    def __init__(self, job, engine_factory, parent=None):
        super().__init__(parent)
        self.job = job
        self.engine_factory = engine_factory
        self.tthread = self.tworker = None
        self.player = None
        self.setWindowTitle(f"Review - {job.manifest['source_name']}")
        self.resize(1280, 800)
        self.setAttribute(Qt.WA_DeleteOnClose)

        central = QWidget()
        root = QVBoxLayout(central)

        # ---- audio bar
        bar = QHBoxLayout()
        st = self.style()
        self.btn_play = QPushButton(st.standardIcon(QStyle.SP_MediaPlay), "")
        self.btn_play.setToolTip("Play / pause  (Esc)")
        self.btn_back = QPushButton("⟲ 5s")
        self.btn_back.setToolTip("Back 5 seconds  (F1)")
        self.btn_fwd = QPushButton("5s ⟳")
        self.btn_fwd.setToolTip("Forward 5 seconds  (F2)")
        self.slider = QSlider(Qt.Horizontal)
        self.time_label = QLabel("Preparing audio...")
        self.time_label.setMinimumWidth(150)
        self.speed = QComboBox()
        self.speed.addItems([f"{s:g}×" for s in SPEEDS])
        self.speed.setCurrentIndex(SPEEDS.index(1.0))
        self.speed.setToolTip("Playback speed  (F3 slower, F4 faster)")
        self.follow = QCheckBox("Follow audio")
        self.follow.setChecked(True)
        for w in (self.btn_play, self.btn_back, self.btn_fwd):
            w.setEnabled(False)
            bar.addWidget(w)
        bar.addWidget(self.slider, 1)
        bar.addWidget(self.time_label)
        bar.addWidget(self.speed)
        bar.addWidget(self.follow)
        root.addLayout(bar)
        hint = QLabel("Double-click a line to play from it  ·  Esc play/pause  ·  F1/F2 back/forward 5s  ·  "
                      "F3/F4 slower/faster  ·  Ctrl+J insert current time  ·  Ctrl+S save")
        hint.setStyleSheet("color:#666; font-size:11px;")
        root.addWidget(hint)

        # ---- editors
        self.split = QSplitter(Qt.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(QLabel("<b>Bangla transcript</b>"))
        self.bn = TranscriptEdit()
        ll.addWidget(self.bn)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(QLabel("<b>English translation</b>"))
        self.en = TranscriptEdit()
        rl.addWidget(self.en)
        self.split.addWidget(left)
        self.split.addWidget(right)
        self.en_panel = right
        root.addWidget(self.split, 1)

        # ---- bottom bar
        bottom = QHBoxLayout()
        self.btn_save = QPushButton("Save")
        self.btn_save.setToolTip("Ctrl+S")
        self.btn_translate = QPushButton("Translate to English")
        self.chk_final = QCheckBox("Final (checked against the audio)")
        self.btn_download = QToolButton()
        self.btn_download.setText("Download Word file ▾")
        self.btn_download.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self)
        self.act_bn = menu.addAction("Bangla transcript (.docx)", lambda: self.download("bn"))
        self.act_en = menu.addAction("English translation (.docx)", lambda: self.download("en"))
        self.act_bi = menu.addAction("Bangla + English table (.docx)", lambda: self.download("bi"))
        self.btn_download.setMenu(menu)
        self.status = QLabel("")
        self.status.setStyleSheet("color:#555")
        for w in (self.btn_save, self.btn_translate, self.chk_final, self.btn_download):
            bottom.addWidget(w)
        bottom.addWidget(self.status, 1)
        root.addLayout(bottom)
        self.setCentralWidget(central)

        # ---- content
        self.bn.setPlainText(job.bangla_text())
        eng = job.english_text()
        self.en.setPlainText(eng)
        self.en_panel.setVisible(bool(eng))
        for ed in (self.bn, self.en):
            ed.document().setModified(False)
        self.chk_final.setChecked(job.is_final)
        self._refresh_actions()

        # ---- signals
        self.btn_save.clicked.connect(self.save)
        self.btn_translate.clicked.connect(self.translate)
        self.chk_final.toggled.connect(self._final_toggled)
        self.bn.play_from.connect(self.play_from)
        self.en.play_from.connect(self.play_from)
        self.bn.cursorPositionChanged.connect(lambda: self._sync_pair(self.bn, self.en))
        self.en.cursorPositionChanged.connect(lambda: self._sync_pair(self.en, self.bn))
        self.bn.textChanged.connect(self._edited)
        self.en.textChanged.connect(self._edited)
        self.btn_play.clicked.connect(self.toggle_play)
        self.btn_back.clicked.connect(lambda: self.skip(-5))
        self.btn_fwd.clicked.connect(lambda: self.skip(5))
        self.speed.currentIndexChanged.connect(self._set_speed)
        self.slider.sliderMoved.connect(lambda v: self.player and self.player.setPosition(v))
        for key, fn in [("Esc", self.toggle_play), ("F1", lambda: self.skip(-5)), ("F2", lambda: self.skip(5)),
                        ("F3", lambda: self._step_speed(-1)), ("F4", lambda: self._step_speed(1)),
                        ("Ctrl+J", self.insert_time), ("Ctrl+S", self.save)]:
            QShortcut(QKeySequence(key), self, activated=fn, context=Qt.WindowShortcut)

        self.audio_ready.connect(self._setup_player)
        self.audio_failed.connect(lambda m: self.time_label.setText("Audio unavailable"))
        self.audio_failed.connect(lambda m: QMessageBox.warning(self, "Audio", m))
        threading.Thread(target=self._prepare_audio, daemon=True).start()

        self._hl_timer = QTimer(self)
        self._hl_timer.setInterval(250)
        self._hl_timer.timeout.connect(self._update_highlight)

    # ------------------------------------------------------------ audio
    def _prepare_audio(self):
        try:
            self.audio_ready.emit(str(self.job.ensure_playback_audio()))
        except Exception as e:
            self.audio_failed.emit(str(e))

    def _setup_player(self, path):
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        self.player = QMediaPlayer(self)
        self.audio_out = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_out)
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.durationChanged.connect(lambda d: self.slider.setRange(0, d))
        self.player.positionChanged.connect(self._position)
        self.player.playbackStateChanged.connect(self._state)
        self.player.errorOccurred.connect(lambda err, msg: self.time_label.setText("Audio error"))
        for w in (self.btn_play, self.btn_back, self.btn_fwd):
            w.setEnabled(True)
        self._set_speed(self.speed.currentIndex())
        self.time_label.setText(f"00:00:00 / {fmt_ts(self.job.manifest['duration'])}")
        self._hl_timer.start()

    def _position(self, ms):
        if not self.slider.isSliderDown():
            self.slider.setValue(ms)
        self.time_label.setText(f"{fmt_ts(ms / 1000)} / {fmt_ts(self.job.manifest['duration'])}")

    def _state(self, state):
        from PySide6.QtMultimedia import QMediaPlayer
        playing = state == QMediaPlayer.PlayingState
        self.btn_play.setIcon(self.style().standardIcon(QStyle.SP_MediaPause if playing else QStyle.SP_MediaPlay))

    def _update_highlight(self):
        if not self.player:
            return
        from PySide6.QtMultimedia import QMediaPlayer
        playing = self.player.playbackState() == QMediaPlayer.PlayingState
        secs = self.player.position() / 1000
        scroll = playing and self.follow.isChecked()
        self.bn.set_audio_line(self.bn.block_at_time(secs), scroll and not self.bn.hasFocus())
        if (not self.en_panel.isHidden()):
            self.en.set_audio_line(self.en.block_at_time(secs), scroll and not self.en.hasFocus())

    def toggle_play(self):
        if not self.player:
            return
        from PySide6.QtMultimedia import QMediaPlayer
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def skip(self, secs):
        if self.player:
            self.player.setPosition(max(0, self.player.position() + int(secs * 1000)))

    def play_from(self, secs):
        if self.player:
            self.player.setPosition(int(max(0, secs - 0.5) * 1000))
            self.player.play()

    def _set_speed(self, i):
        if self.player:
            self.player.setPlaybackRate(SPEEDS[i])

    def _step_speed(self, d):
        self.speed.setCurrentIndex(min(max(0, self.speed.currentIndex() + d), len(SPEEDS) - 1))

    def insert_time(self):
        ed = self.en if self.en.hasFocus() else self.bn
        pos = self.player.position() / 1000 if self.player else 0
        ed.insertPlainText(f"[{fmt_ts(pos)}] ")

    # ------------------------------------------------------------ editing
    def _sync_pair(self, src, dst):
        if not (not self.en_panel.isHidden()):
            return
        ts = parse_line(src.textCursor().block().text())[0]
        dst.set_pair_line(dst.block_for_timestamp(ts) if ts else None)

    def _edited(self):
        if self.job.is_final and (self.bn.document().isModified() or self.en.document().isModified()):
            self.chk_final.blockSignals(True)
            self.chk_final.setChecked(False)
            self.chk_final.blockSignals(False)
            self.job.set_final(False)
            self.status.setText("Edited - marked as draft again. Tick 'Final' when you have finished checking.")
        else:
            self.status.setText("Unsaved changes")

    def modified(self):
        return self.bn.document().isModified() or ((not self.en_panel.isHidden()) and self.en.document().isModified())

    def save(self):
        self.job.save_bangla(self.bn.toPlainText())
        if (not self.en_panel.isHidden()):
            self.job.save_english(self.en.toPlainText())
        self.job.build_outputs()
        for ed in (self.bn, self.en):
            ed.document().setModified(False)
        self.status.setText("Saved.")

    def _final_toggled(self, on):
        if self.modified():
            self.save()
        self.job.set_final(on)
        self.job.build_outputs()
        self.status.setText("Marked as final." if on else "Marked as draft.")

    def _refresh_actions(self):
        has_en = (not self.en_panel.isHidden())
        self.act_en.setEnabled(has_en)
        self.act_bi.setEnabled(has_en)
        self.btn_translate.setText("Translate again" if has_en else "Translate to English")

    def download(self, which):
        if self.modified():
            self.save()
        self.job.build_outputs()
        src = {"bn": self.job.docx_path, "en": self.job.english_docx_path, "bi": self.job.bilingual_docx_path}[which]
        if not src.exists():
            QMessageBox.information(self, "Download", "Translate the transcript to English first.")
            return
        dest, _ = QFileDialog.getSaveFileName(self, "Save Word file", str(Path.home() / src.name), "Word (*.docx)")
        if dest:
            shutil.copy2(src, dest)
            self.status.setText(f"Saved to {dest}")

    # ------------------------------------------------------------ translation
    def translate(self):
        if self.tthread is not None:  # acts as Cancel while running
            self.tworker._stop = True
            self.btn_translate.setEnabled(False)
            self.status.setText("Stopping translation...")
            return
        if (not self.en_panel.isHidden()) and QMessageBox.question(
                self, "Translate", "Replace the current English translation (including your edits) with a new one?") != QMessageBox.Yes:
            return
        try:
            engine = self.engine_factory()
        except EngineError as e:
            QMessageBox.warning(self, "Translate", str(e))
            return
        if self.modified():
            self.save()
        self.tworker = TranslateWorker(engine, self.bn.toPlainText())
        self.tthread = QThread()
        self.tworker.moveToThread(self.tthread)
        self.tthread.started.connect(self.tworker.run)
        self.tworker.log.connect(self.status.setText)
        self.tworker.progress.connect(lambda d, n: self.status.setText(f"Translating... {d}/{n} sections done"))
        self.tworker.done.connect(self._translated)
        self.tworker.done.connect(self.tthread.quit, Qt.DirectConnection)  # stop the thread right away
        self.btn_translate.setText("Cancel translation")
        self.tthread.start()

    def _translated(self, text, error):
        self.tthread.wait()
        self.tthread = self.tworker = None
        self.btn_translate.setEnabled(True)
        if text:
            self.en.setPlainText(text)
            self.en_panel.setVisible(True)
            self.split.setSizes([1, 1])
            self.job.save_english(text)
            self.job.build_outputs()
            self.en.document().setModified(False)
            self.status.setText("Translation ready. Check it against the Bangla - click a line to see its pair.")
        elif error:
            QMessageBox.warning(self, "Translate", error)
            self.status.setText("Translation failed.")
        else:
            self.status.setText("Translation cancelled.")
        self._refresh_actions()

    def closeEvent(self, e):
        if self.tthread is not None:
            QMessageBox.information(self, "Translate", "Please wait for the translation to finish or cancel it first.")
            e.ignore()
            return
        if self.modified():
            r = QMessageBox.question(self, "Unsaved changes", "Save your changes before closing?",
                                     QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
            if r == QMessageBox.Cancel:
                e.ignore()
                return
            if r == QMessageBox.Save:
                self.save()
        if self.player:
            self.player.stop()
        self.closed.emit()
        e.accept()

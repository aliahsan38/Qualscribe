"""Audio splitting, transcript assembly and job bookkeeping (no GUI code here)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

DEFAULT_MODEL = "gemini-4-hydrogen"

DEFAULT_PROMPT = """Transcribe this audio clip, which is one part of a Bangla in-depth interview (IDI) for a public health study.

Rules:
- Transcribe verbatim in Bangla script. Do not summarise, translate, paraphrase or correct grammar.
- Keep English words exactly as spoken (code-mixing is normal), written in English letters.
- Start every speaker turn on a new line as:  [mm:ss] Speaker: text
  where mm:ss is the time from the START OF THIS CLIP, and Speaker is "Interviewer" or "Respondent".
  If there are other people, use "Other 1", "Other 2".
- Mark unclear speech as [অস্পষ্ট], overlapping speech as [একসাথে কথা], and long pauses as [বিরতি].
- If the clip starts or ends in the middle of a sentence, transcribe only what is audible.
- Output ONLY the transcript lines, nothing else."""

AUDIO_EXTENSIONS = ["m4a", "mp3", "wav", "aac", "ogg", "flac", "wma", "mp4", "amr", "3gp", "opus", "webm"]

# ---------------------------------------------------------------- ffmpeg

_FFMPEG: str | None = None


def ffmpeg_exe() -> str:
    global _FFMPEG
    if _FFMPEG is None:
        import imageio_ffmpeg
        _FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
    return _FFMPEG


def run_ffmpeg(args):
    kwargs = {}
    if sys.platform == "win32":  # don't flash a console window
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.run([ffmpeg_exe(), "-hide_banner", *args], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", **kwargs)


def get_duration(path) -> float:
    r = run_ffmpeg(["-i", str(path)])
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr)
    if not m:
        raise ValueError("Could not read the audio length. Is this a valid audio file?")
    h, mnt, s = m.groups()
    return int(h) * 3600 + int(mnt) * 60 + float(s)


def find_silences(path, noise_db=-35, min_dur=0.4):
    """Mid-points (seconds) of silent stretches - good places to cut."""
    r = run_ffmpeg(["-nostats", "-i", str(path), "-vn",
                    "-af", f"silencedetect=noise={noise_db}dB:d={min_dur}", "-f", "null", "-"])
    starts = [float(x) for x in re.findall(r"silence_start:\s*(-?[\d.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([\d.]+)", r.stderr)]
    return [(max(s, 0) + e) / 2 for s, e in zip(starts, ends)]


def plan_chunks(duration, silences, chunk_sec, window=60):
    """Cut roughly every chunk_sec seconds, moving each cut to the nearest pause."""
    cuts = [0.0]
    while duration - cuts[-1] > chunk_sec * 1.25:
        target = cuts[-1] + chunk_sec
        near = [s for s in silences if abs(s - target) <= window and s > cuts[-1] + chunk_sec / 2]
        cuts.append(min(near, key=lambda s: abs(s - target)) if near else target)
    cuts.append(duration)
    return [(round(a, 3), round(b, 3)) for a, b in zip(cuts[:-1], cuts[1:])]


def export_chunk(src, start, end, out):
    r = run_ffmpeg(["-loglevel", "error", "-y", "-ss", f"{start:.3f}", "-i", str(src),
                    "-t", f"{end - start:.3f}", "-vn", "-ac", "1", "-ar", "16000",
                    "-c:a", "libmp3lame", "-b:a", "64k", str(out)])
    if r.returncode != 0:
        raise RuntimeError(f"Could not cut the audio: {r.stderr[-400:]}")


# ---------------------------------------------------------------- text

TS_RE = re.compile(r"\[(\d{1,2}):(\d{2})(?::(\d{2}))?\]")


def fmt_ts(sec) -> str:
    sec = int(round(sec))
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def shift_timestamps(text, offset):
    """Clip-relative [mm:ss] -> whole-interview [hh:mm:ss]."""
    def rep(m):
        a, b, c = m.groups()
        secs = int(a) * 3600 + int(b) * 60 + int(c) if c else int(a) * 60 + int(b)
        return f"[{fmt_ts(secs + offset)}]"
    return TS_RE.sub(rep, text)


def clean_output(text):
    text = (text or "").strip()
    text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text)
    return text.strip()


def continuity_prompt(prompt, previous_text):
    if not previous_text:
        return prompt
    tail = "\n".join(previous_text.strip().splitlines()[-6:])
    return (prompt + "\n\nFor continuity: this clip follows directly after the part below. "
            "Use the same speaker labels. Do NOT repeat this text:\n" + tail)


def safe_name(s, maxlen=60):
    s = re.sub(r"[^\w\-. ]+", "_", s, flags=re.UNICODE).strip(" ._")
    return (s or "file")[:maxlen]


def file_fingerprint(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()[:16]


# ---------------------------------------------------------------- jobs

class Job:
    """One interview being transcribed. Lives in its own folder, so it can be resumed."""

    def __init__(self, job_dir):
        self.dir = Path(job_dir)
        self.manifest = json.loads((self.dir / "manifest.json").read_text(encoding="utf-8"))

    # -- creation / listing
    @classmethod
    def create(cls, jobs_root, source_path, chunk_min) -> "Job":
        source_path = Path(source_path)
        fp = file_fingerprint(source_path)
        job_dir = Path(jobs_root) / f"{safe_name(source_path.stem)}_{fp}_{chunk_min}min"
        if (job_dir / "manifest.json").exists():
            return cls(job_dir)
        job_dir.mkdir(parents=True, exist_ok=True)
        src_copy = job_dir / ("source" + source_path.suffix.lower())
        if not src_copy.exists():
            shutil.copy2(source_path, src_copy)
        duration = get_duration(src_copy)
        chunks = plan_chunks(duration, find_silences(src_copy), chunk_min * 60)
        manifest = {
            "source_name": source_path.name,
            "source_file": src_copy.name,
            "duration": duration,
            "chunk_min": chunk_min,
            "chunks": [{"start": a, "end": b} for a, b in chunks],
            "created": datetime.now().isoformat(timespec="seconds"),
            "updated": datetime.now().isoformat(timespec="seconds"),
            "model": None,
            "cost_usd": 0.0,
        }
        (job_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return cls(job_dir)

    @staticmethod
    def list_jobs(jobs_root):
        root = Path(jobs_root)
        if not root.exists():
            return []
        jobs = []
        for d in root.iterdir():
            if (d / "manifest.json").exists():
                try:
                    jobs.append(Job(d))
                except Exception:
                    pass
        return sorted(jobs, key=lambda j: j.manifest.get("updated", ""), reverse=True)

    # -- state
    def save(self):
        self.manifest["updated"] = datetime.now().isoformat(timespec="seconds")
        (self.dir / "manifest.json").write_text(json.dumps(self.manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    @property
    def n_parts(self):
        return len(self.manifest["chunks"])

    @property
    def source(self):
        return self.dir / self.manifest["source_file"]

    def part_txt(self, i):
        return self.dir / f"part_{i + 1:02d}.txt"

    def part_audio(self, i):
        return self.dir / f"part_{i + 1:02d}.mp3"

    def done_parts(self):
        return [i for i in range(self.n_parts) if self.part_txt(i).exists()]

    @property
    def complete(self):
        return len(self.done_parts()) == self.n_parts

    def ensure_part_audio(self, i):
        p = self.part_audio(i)
        if not p.exists():
            ch = self.manifest["chunks"][i]
            export_chunk(self.source, ch["start"], ch["end"], p)
        return p

    def previous_text(self, i):
        if i > 0 and self.part_txt(i - 1).exists():
            return self.part_txt(i - 1).read_text(encoding="utf-8")
        return ""

    def save_part(self, i, text, cost_usd=0.0, model=None):
        self.part_txt(i).write_text(text, encoding="utf-8")
        self.manifest["cost_usd"] = round(self.manifest.get("cost_usd", 0.0) + (cost_usd or 0.0), 6)
        if model:
            self.manifest["model"] = model
        self.save()
        try:
            self.part_audio(i).unlink()  # no longer needed
        except OSError:
            pass

    def delete(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    # -- texts (edited versions win over the raw parts)
    @property
    def bangla_edit_path(self):
        return self.dir / "transcript_edited.txt"

    @property
    def english_path(self):
        return self.dir / "translation_english.txt"

    def assembled_text(self):
        parts = []
        for i, ch in enumerate(self.manifest["chunks"]):
            if self.part_txt(i).exists():
                parts.append(shift_timestamps(self.part_txt(i).read_text(encoding="utf-8"), ch["start"]))
            else:
                parts.append(f"[{fmt_ts(ch['start'])} - {fmt_ts(ch['end'])}: NOT YET TRANSCRIBED]")
        return "\n".join(p.strip() for p in parts if p.strip())

    def bangla_text(self):
        if self.bangla_edit_path.exists():
            return self.bangla_edit_path.read_text(encoding="utf-8")
        return self.assembled_text()

    def save_bangla(self, text):
        self.bangla_edit_path.write_text(text.rstrip() + "\n", encoding="utf-8")
        self.manifest["edited"] = True
        self.save()

    def english_text(self):
        return self.english_path.read_text(encoding="utf-8") if self.english_path.exists() else ""

    def save_english(self, text):
        self.english_path.write_text(text.rstrip() + "\n", encoding="utf-8")
        self.manifest["translated"] = True
        self.save()

    @property
    def is_final(self):
        return bool(self.manifest.get("final"))

    def set_final(self, final=True):
        self.manifest["final"] = bool(final)
        self.save()

    @property
    def status_label(self):
        done = len(self.done_parts())
        if done < self.n_parts:
            return f"{done}/{self.n_parts} parts"
        s = "Final" if self.is_final else ("Edited" if self.manifest.get("edited") else "Transcribed")
        return s + (" + English" if self.manifest.get("translated") else "")

    # -- audio for the review player
    @property
    def playback_path(self):
        return self.dir / "playback.mp3"

    def ensure_playback_audio(self):
        p = self.playback_path
        if not p.exists():
            tmp = self.dir / "playback.tmp.mp3"
            r = run_ffmpeg(["-loglevel", "error", "-y", "-i", str(self.source), "-vn", "-ac", "1",
                            "-ar", "22050", "-c:a", "libmp3lame", "-b:a", "64k", str(tmp)])
            if r.returncode != 0:
                raise RuntimeError(f"Could not prepare the audio for playback: {r.stderr[-300:]}")
            tmp.replace(p)
        return p

    # -- outputs
    @property
    def stem(self):
        return safe_name(Path(self.manifest["source_name"]).stem, 80)

    @property
    def docx_path(self):
        return self.dir / f"{self.stem}_transcript.docx"

    @property
    def txt_path(self):
        return self.dir / f"{self.stem}_transcript.txt"

    @property
    def english_docx_path(self):
        return self.dir / f"{self.stem}_English.docx"

    @property
    def bilingual_docx_path(self):
        return self.dir / f"{self.stem}_Bangla-English.docx"

    def _header(self, title_note=""):
        return [
            f"File: {self.manifest['source_name']}" + (f" ({title_note})" if title_note else ""),
            f"Duration: {fmt_ts(self.manifest['duration'])}",
            f"Model: {self.manifest.get('model') or '-'}",
            f"Exported: {datetime.now():%Y-%m-%d %H:%M}",
            "Status: " + ("final - checked against the audio" if self.is_final
                          else "draft - check against the audio before analysis"),
        ]

    def build_outputs(self):
        """Write the Bangla .txt and .docx (and English/bilingual Word files if a translation exists)."""
        header = self._header()
        body = self.bangla_text().strip()
        self.txt_path.write_text("\n".join(header) + "\n\n" + body + "\n", encoding="utf-8")
        write_docx(self.docx_path, Path(self.manifest["source_name"]).stem, header, body.splitlines())
        if self.english_path.exists():
            eng = self.english_text().strip()
            write_docx(self.english_docx_path, Path(self.manifest["source_name"]).stem + " (English translation)",
                       self._header("English translation"), eng.splitlines(), font="Calibri")
            write_bilingual_docx(self.bilingual_docx_path, Path(self.manifest["source_name"]).stem,
                                 self._header("Bangla-English"), body.splitlines(), eng.splitlines())
        return self.txt_path, self.docx_path


# ---------------------------------------------------------------- Word export

LINE_RE = re.compile(r"^\s*\[(\d{1,2}:\d{2}(?::\d{2})?)\]\s*(?:([^:\[\]]{1,40}):\s*)?(.*)$")


def parse_line(line):
    """'[00:01:05] Interviewer: text' -> ('00:01:05', 'Interviewer', 'text'); no timestamp -> ('', '', line)."""
    m = LINE_RE.match(line)
    if not m:
        return "", "", line.strip()
    return m.group(1), (m.group(2) or "").strip(), m.group(3).strip()


def line_seconds(line):
    ts = parse_line(line)[0]
    if not ts:
        return None
    nums = [int(x) for x in ts.split(":")]
    return nums[0] * 60 + nums[1] if len(nums) == 2 else nums[0] * 3600 + nums[1] * 60 + nums[2]


def _base_doc(font):
    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import Pt
    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = font
    st.font.size = Pt(11)
    rpr = st.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(rfonts)
    rfonts.set(qn("w:cs"), "Nirmala UI")  # complex-script (Bangla) font
    return doc


def write_docx(path, title, header, lines, font="Nirmala UI"):
    from docx.shared import Pt, RGBColor
    doc = _base_doc(font)
    doc.add_heading(title, level=1)
    for h in header:
        p = doc.add_paragraph(h)
        p.runs[0].font.size = Pt(9)
        p.runs[0].font.color.rgb = RGBColor(0x55, 0x55, 0x55)
    for line in lines:
        if not line.strip():
            continue
        ts, spk, txt = parse_line(line)
        p = doc.add_paragraph()
        if ts:
            r = p.add_run(f"[{ts}] ")
            r.font.color.rgb = RGBColor(0x88, 0x88, 0x88)
        if spk:
            p.add_run(spk + ": ").bold = True
        p.add_run(txt)
    doc.save(path)


def write_bilingual_docx(path, title, header, bn_lines, en_lines):
    from docx.enum.section import WD_ORIENT
    from docx.shared import Cm, Pt
    doc = _base_doc("Nirmala UI")
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = sec.page_height, sec.page_width
    for side in ("left_margin", "right_margin"):
        setattr(sec, side, Cm(1.8))
    doc.add_heading(title + " - Bangla / English", level=1)
    for h in header:
        doc.add_paragraph(h).runs[0].font.size = Pt(9)
    en_by_ts = {}
    for l in en_lines:
        ts = parse_line(l)[0]
        if ts:
            en_by_ts.setdefault(ts, []).append(l)
    bn = [l for l in bn_lines if l.strip()]
    en = [l for l in en_lines if l.strip()]
    table = doc.add_table(rows=1, cols=4)
    table.style = "Table Grid"
    for cell, text in zip(table.rows[0].cells, ["Time", "Speaker", "Bangla", "English"]):
        cell.text = text
        cell.paragraphs[0].runs[0].bold = True
    same_shape = len(bn) == len(en)
    for i, line in enumerate(bn):
        ts, spk, txt = parse_line(line)
        if same_shape:
            etxt = parse_line(en[i])[2]
        elif ts and en_by_ts.get(ts):
            etxt = parse_line(en_by_ts[ts].pop(0))[2]
        else:
            etxt = ""
        row = table.add_row().cells
        row[0].text, row[1].text, row[2].text, row[3].text = ts, spk, txt, etxt
    widths = [Cm(2.0), Cm(2.6), Cm(11.5), Cm(11.5)]
    for row in table.rows:
        for c, w in zip(row.cells, widths):
            c.width = w
    doc.save(path)

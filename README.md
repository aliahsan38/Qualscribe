# Qualscribe

Desktop app (Windows, Mac, Linux) for transcribing long research interviews – e.g. Bangla IDIs – with Google Gemini.

* Splits the audio at pauses, transcribes each part, joins everything with speaker labels and continuous timestamps.
* **Review window:** audio player beside the transcript – double-click a line to hear it, edit, mark as final.
* **English translation** aligned line by line with the Bangla; download Bangla, English or a bilingual Word table.
* **Accounts on free Firebase:** users request team access; the admin approves in the app and assigns a personal
  Gemini key that is delivered only to that person, never displayed, and usable on one computer at a time.
* **Free distribution and updates** through GitHub Releases; the app tells users when a new version is out.

Guides: [User guide](docs/USER_GUIDE.md) · [Administrator guide](docs/ADMIN_GUIDE.md)

Tests: `pip install -r desktop/requirements.txt pytest && QT_QPA_PLATFORM=offscreen python -m pytest tests -q`
· Security rules: `cd firebase && npm install && npm test` (needs Java)

Icons: `desktop/qualscribe/assets/` (made by `python tools/make_icons.py` from the logo's geometry).

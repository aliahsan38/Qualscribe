# Qualscribe – User guide

Qualscribe turns long interview recordings (e.g. Bangla IDIs) into a transcript with speaker labels and
timestamps, lets you check it against the audio, translate it to English, and download Word files.

> Automatic transcripts contain mistakes, especially with dialect, names and overlapping speech.
> **Always check the transcript against the audio** before analysis – the review window is built for that.

## 1. Install

Download the file for your computer from the link your administrator gave you.

| Computer | File | How to install |
|---|---|---|
| Windows | `Qualscribe-Windows.zip` | Right-click → *Extract All*. Open the folder, double-click **Qualscribe.exe**. If you see *"Windows protected your PC"*: **More info → Run anyway**. Tip: right-click the .exe → *Send to → Desktop (create shortcut)*. |
| Mac | `Qualscribe-Mac.zip` | Unzip, drag **Qualscribe** into *Applications*. First time: right-click → **Open** → **Open**. If still blocked: *System Settings → Privacy & Security → Open Anyway*. |
| Linux | `Qualscribe-Linux.tar.gz` | Extract and run `Qualscribe/Qualscribe`. |

When a new version is available, a yellow bar at the top of the app links to it.

## 2. Create your account and get a key

1. Open the app → **Create account** (your email and a password).
2. Click **Request team access**, fill in your name, affiliation and what you will transcribe, and send.
3. When the administrator approves you, click **Check status** – the top bar shows *team access active*.
   Your key is added automatically; you never need to see or copy it.

Your account works on **one computer at a time**. If you sign in on another computer, the first one is signed out.

*Not in the team?* You can use your own Gemini key instead: **Settings → My own Gemini key**
(get one at <https://aistudio.google.com> → *Get API key*).

## 3. Transcribe

1. **Choose audio file…** (or drag it onto the window). M4A, MP3, WAV and most formats work.
2. **Start transcription**. Each part appears in the log as it finishes (a 1-hour interview usually takes 10–30 minutes).
3. **Stop** whenever you like – finished parts are kept. **Continue transcription** later (or choose the same file again).

## 4. Check and edit against the audio

When transcription finishes, click **Review & edit transcript** (or double-click it in **My transcripts**).

* The audio player is at the top; the transcript is below. The line being played is highlighted in yellow.
* **Double-click any line** to play from its timestamp.
* Keyboard: **Esc** play/pause · **F1 / F2** back/forward 5 seconds · **F3 / F4** slower/faster ·
  **Ctrl+J** insert the current time · **Ctrl+S** save.
* Type corrections directly in the text. Keep each line as `[hh:mm:ss] Speaker: text`.
* When you have checked everything, tick **Final (checked against the audio)**.

## 5. Translate to English

In the review window click **Translate to English**. The English appears next to the Bangla, line by line with the
same timestamps. Click a Bangla line and its English line is highlighted in blue. Edit the English the same way,
then **Save**.

## 6. Download Word files

**Download Word file ▾** in the review window (or **Download Word file** in *My transcripts*):

* **Bangla transcript** – the checked transcript
* **English translation**
* **Bangla + English table** – Time | Speaker | Bangla | English, landscape – handy for coding

Word files show whether the transcript is *final* or still a *draft*.

## 7. My transcripts

Lists everything you transcribed on this computer under your account (other people's work is not shown).
Transcripts are stored only on your computer – back up the Word files you need.

## 8. Problems

| Message | What to do |
|---|---|
| *Server busy / waiting…* | Nothing – it retries automatically. |
| *No Gemini key available* | Request team access and wait for approval, or add your own key in Settings. |
| *Your account is now in use on another computer* | Sign in again here (the other computer will be signed out). |
| *Google rejected the API key* / *team access is no longer active* | Contact your administrator. |
| *Daily free limit used up* (own key) | Continue tomorrow, or enable billing on your key. |

## 9. Research ethics

Recordings are sent to Google's Gemini service for transcription and translation. Make sure your consent forms
and ethics approval allow this before transcribing participant data.

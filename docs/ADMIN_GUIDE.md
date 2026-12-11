# Qualscribe – Administrator guide

Everything runs on free services:

| Part | Service | Cost |
|---|---|---|
| Accounts, access requests, key delivery | Firebase (Spark plan) | Free |
| App downloads and updates | GitHub Releases + Actions | Free |
| Transcription and translation | Google Gemini API | Pay per use, on each key |

There is no server to rent or maintain.

---

## Part 1 – Set up Firebase (one time, ~15 minutes)

1. Go to <https://console.firebase.google.com> → **Add project** (e.g. `qualscribe`).
   Google Analytics is not needed. Stay on the free **Spark** plan.
2. **Build → Authentication → Get started → Email/Password → Enable → Save.**
3. **Build → Firestore Database → Create database** → *Production mode* → location **asia-south1 (Mumbai)** → Enable.
4. In Firestore open the **Rules** tab, delete what is there, paste the contents of `firebase/firestore.rules`,
   and click **Publish**. These rules are what keeps each person's key private – don't skip this.
5. **Project settings** (gear icon) → **General** → *Your apps* → click the **Web** icon `</>` →
   give it a nickname → **Register app**. You will see a block with `apiKey: "..."` and `projectId: "..."`.
6. Open `desktop/qualscribe/__init__.py` and paste them:
   ```python
   FIREBASE_API_KEY = "AIza...the apiKey value..."
   FIREBASE_PROJECT_ID = "qualscribe-xxxxx"
   ```
   These two values are not secret – it is normal for them to be inside the app.

### Make yourself the administrator

1. Run the app (Part 2 builds it; to try it before that, see *Running from source* at the end) and
   **create an account** with your own email.
2. In the Firebase console: **Authentication → Users** → copy your **User UID**.
3. **Firestore Database → Start collection** → Collection ID `admins` → Document ID: *paste your UID* →
   add a field `email` (string) = your email → **Save**.
4. Restart the app. An **Admin** tab appears. Approve yourself there to give yourself a team key.

To add another administrator later, repeat steps 2–3 with their UID.

---

## Part 2 – Publish the app on GitHub (one time)

1. Create a free GitHub account and a new repository, e.g. `qualscribe`
   (*Public* is simplest – no secrets are in the code).
2. In `desktop/qualscribe/__init__.py` set `UPDATE_REPO = "your-github-username/qualscribe"`.
3. Upload the whole project folder (GitHub Desktop: *File → Add local repository → Publish repository*).
4. On GitHub: **Releases → Draft a new release → Choose a tag** → type `v2.1.0` (must match
   `__version__` in `__init__.py`, with a `v`) → *Create new tag* → **Publish release**.
5. Open the **Actions** tab. GitHub runs the tests (including the security-rule tests on a real
   Firebase emulator), builds Windows, Mac and Linux versions, checks that each one starts, and attaches
   them to the release (~15–20 minutes).

Give people this link: `https://github.com/your-github-username/qualscribe/releases/latest`

### Releasing an update

1. Make the change (or ask Claude to).
2. Raise `__version__` in `desktop/qualscribe/__init__.py` (e.g. `2.1.1`).
3. Commit and push, then publish a new release with tag `v2.1.1` as above.
4. Everyone's app shows *"A new version is available"* the next time it starts.

**Security warnings when opening the app:** the app isn't code-signed, so Windows shows *"Windows protected your PC"*
and macOS says it is from an unidentified developer. The user guide explains how to open it anyway.
Removing these needs paid certificates (Apple Developer Program US$99/year; a Windows code-signing certificate).

---

## Part 3 – Approving people and giving keys

When someone creates an account and clicks **Request team access**, they appear in your **Admin** tab
with status *requested* (the tab shows the number waiting, e.g. *Admin (2)*).

To approve:

1. Select the person → **Approve / give new key…** → **Open AI Studio API keys page**.
2. In AI Studio click **Create API key**. Name it after the person (e.g. `IDI – Rahim`).
   Use **one key per person**.
3. Copy the key, paste it into the dialog, click **Test key**, then **Approve and assign key**.

The person clicks **Check status** (or restarts the app) and can start transcribing.

To remove access: select the person → **Revoke access**. Their app stops being able to read the key straight away.
Then **delete their key in AI Studio** as well – that makes the key useless everywhere, immediately.

**Seeing each person's spending:** Google bills per project, not per key. If you want a separate cost figure per
person, create each person's key in its own Google Cloud project (*Create API key → Create API key in new project*),
link those projects to your billing account, and use **Cloud Billing → Reports** grouped by project.
In any case, set a **budget alert** in Cloud Billing (e.g. US$10/month) so you get an email if spending rises.

### How "one key, one person" is protected

* The key is only readable by the person it was given to, and only while their status is *approved* –
  enforced by the Firestore rules, so another user cannot read it even with technical tricks.
* The app never displays the key and never saves it on disk; it is held in memory while the app runs.
* An account works on **one computer at a time**. Signing in on a second computer signs the first one out.
  The Admin tab shows which computer each person uses.
* You can revoke instantly, and deleting the key in AI Studio kills it completely.

What it cannot do without a paid server in the middle: stop a technically skilled user from extracting
a key from their own computer's memory or network traffic. Per-person keys mean that if this ever happens, you
can see which key is being misused and delete just that one.

---

## Free-tier limits (more than enough for a team)

* Firebase Spark: Authentication is free for email/password accounts; Firestore allows 50,000 reads and
  20,000 writes per day. The app uses a handful per session.
* GitHub: public repositories get unlimited Actions minutes and release downloads.

---

## Project layout

```
desktop/                    the app (Python + PySide6)
  qualscribe/__init__.py   version, GitHub repo and Firebase settings  <- you edit this
  qualscribe/core.py       splitting, joining, timestamps, Word export
  qualscribe/engines.py    Gemini transcription + translation, retries
  qualscribe/cloud.py      accounts, requests, key delivery (Firebase)
  qualscribe/gui.py        main window, sign-in, admin tab
  qualscribe/review.py     review window: audio player, editor, translation
  main.py                       entry point (main.py --selftest checks a build)
firebase/                   Firestore security rules + their tests
tests/                      automated tests (Gemini and Firebase simulated)
.github/workflows/release.yml   tests, builds and publishes on each release
```

### Running from source (for testing before your first release)

```bash
pip install -r desktop/requirements.txt
python desktop/main.py
```

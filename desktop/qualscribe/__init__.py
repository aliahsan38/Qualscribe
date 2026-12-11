"""Qualscribe desktop app."""

__version__ = "2.1.0"

APP_NAME = "Qualscribe"

# ---- Settings to fill in once (see docs/ADMIN_GUIDE.md) ----------------------------

# GitHub repository that publishes releases, as "owner/repo".
UPDATE_REPO = "aliahsan38/qualscribe"

# Firebase project (Project settings -> General -> Your apps -> Web app config).
# These two values are not secret: security comes from firebase/firestore.rules.
# Leave as they are to run without accounts (everyone uses their own key).
FIREBASE_API_KEY = "AIzaSyC9g_1v_KaSqFv93auyfiRJpdhwrmQT5B0"
FIREBASE_PROJECT_ID = "qualscribe-38"

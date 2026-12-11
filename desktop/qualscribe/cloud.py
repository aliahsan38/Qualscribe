"""Accounts, access requests and API-key delivery through Firebase (free Spark plan).

Uses the Firebase Auth and Cloud Firestore REST APIs directly. Access is enforced by the
Firestore security rules in firebase/firestore.rules - this file is only the client.

Firestore layout
  users/{uid}    profile + status: new | requested | approved | rejected | revoked
                 + the one computer currently allowed (device_id)
  apiKeys/{uid}  the Gemini key assigned to that user (readable only by that user while approved, and admins)
  admins/{uid}   exists => that user is an administrator (created by hand in the Firebase console)
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

import requests

from . import FIREBASE_API_KEY, FIREBASE_PROJECT_ID

AUTH_URL = "https://identitytoolkit.googleapis.com/v1/accounts:{}?key={}"
TOKEN_URL = "https://securetoken.googleapis.com/v1/token?key={}"
FS_URL = "https://firestore.googleapis.com/v1/projects/{}/databases/(default)/documents"


def configured() -> bool:
    return bool(FIREBASE_API_KEY) and bool(FIREBASE_PROJECT_ID) and "REPLACE" not in FIREBASE_API_KEY


class CloudError(Exception):
    pass


class NotSignedIn(CloudError):
    pass


class PermissionDenied(CloudError):
    pass


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------- Firestore value encoding

def _enc(v):
    if v is None:
        return {"nullValue": None}
    if isinstance(v, bool):
        return {"booleanValue": v}
    if isinstance(v, int):
        return {"integerValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    return {"stringValue": str(v)}


def _dec(v):
    if "stringValue" in v:
        return v["stringValue"]
    if "booleanValue" in v:
        return v["booleanValue"]
    if "integerValue" in v:
        return int(v["integerValue"])
    if "doubleValue" in v:
        return float(v["doubleValue"])
    if "timestampValue" in v:
        return v["timestampValue"]
    if "mapValue" in v:
        return {k: _dec(x) for k, x in v["mapValue"].get("fields", {}).items()}
    if "arrayValue" in v:
        return [_dec(x) for x in v["arrayValue"].get("values", [])]
    return None


def _doc_to_dict(doc):
    d = {k: _dec(v) for k, v in doc.get("fields", {}).items()}
    d["_id"] = doc["name"].rsplit("/", 1)[-1]
    return d


AUTH_MESSAGES = {
    "EMAIL_EXISTS": "An account with this email already exists. Use 'Sign in' instead.",
    "EMAIL_NOT_FOUND": "Wrong email or password.",
    "INVALID_PASSWORD": "Wrong email or password.",
    "INVALID_LOGIN_CREDENTIALS": "Wrong email or password.",
    "USER_DISABLED": "This account has been disabled.",
    "INVALID_EMAIL": "That email address doesn't look right.",
    "TOO_MANY_ATTEMPTS_TRY_LATER": "Too many attempts. Wait a few minutes and try again.",
    "OPERATION_NOT_ALLOWED": "Email sign-in is not enabled in Firebase (administrator: enable Email/Password).",
    "CREDENTIAL_TOO_OLD_LOGIN_AGAIN": "Please sign out and sign in again, then retry.",
}


class Cloud:
    def __init__(self, api_key=FIREBASE_API_KEY, project_id=FIREBASE_PROJECT_ID, http=None):
        self.api_key = api_key
        self.project_id = project_id
        self.http = http or requests.Session()
        self.uid = self.email = self.id_token = self.refresh_token = None
        self.expires_at = 0.0

    # ---------------------------------------------------------- auth
    def _auth_call(self, action, payload):
        try:
            r = self.http.post(AUTH_URL.format(action, self.api_key), json=payload, timeout=30)
        except requests.exceptions.RequestException as e:
            raise CloudError(f"No internet connection to the sign-in service ({e.__class__.__name__}).")
        if not r.ok:
            msg = (r.json().get("error", {}).get("message", "") if r.headers.get("content-type", "").startswith("application/json") else r.text)
            code = msg.split(" ")[0].split(":")[0]
            if code.startswith("WEAK_PASSWORD"):
                raise CloudError("Password must be at least 6 characters.")
            raise CloudError(AUTH_MESSAGES.get(code, f"Sign-in error: {msg}"))
        return r.json()

    def _set_session(self, data):
        self.uid = data.get("localId") or data.get("user_id")
        self.email = data.get("email", self.email)
        self.id_token = data.get("idToken") or data.get("id_token")
        self.refresh_token = data.get("refreshToken") or data.get("refresh_token")
        self.expires_at = time.time() + int(data.get("expiresIn") or data.get("expires_in") or 3600) - 120

    def sign_up(self, email, password):
        self._set_session(self._auth_call("signUp", {"email": email, "password": password, "returnSecureToken": True}))
        self.email = email.strip().lower()

    def sign_in(self, email, password):
        self._set_session(self._auth_call("signInWithPassword",
                                          {"email": email, "password": password, "returnSecureToken": True}))
        self.email = email.strip().lower()

    def restore(self, uid, email, refresh_token):
        self.uid, self.email, self.refresh_token = uid, email, refresh_token
        self.id_token, self.expires_at = None, 0
        self._refresh()

    def _refresh(self):
        if not self.refresh_token:
            raise NotSignedIn("Please sign in.")
        try:
            r = self.http.post(TOKEN_URL.format(self.api_key),
                               data={"grant_type": "refresh_token", "refresh_token": self.refresh_token}, timeout=30)
        except requests.exceptions.RequestException:
            raise CloudError("No internet connection.")
        if not r.ok:
            self.refresh_token = None
            raise NotSignedIn("Your sign-in has expired. Please sign in again.")
        self._set_session(r.json())

    def token(self):
        if not self.id_token or time.time() > self.expires_at:
            self._refresh()
        return self.id_token

    def send_password_reset(self, email):
        self._auth_call("sendOobCode", {"requestType": "PASSWORD_RESET", "email": email})

    def change_password(self, new_password):
        self._set_session(self._auth_call("update", {"idToken": self.token(), "password": new_password,
                                                     "returnSecureToken": True}))

    def sign_out(self):
        self.uid = self.email = self.id_token = self.refresh_token = None

    # ---------------------------------------------------------- firestore
    def _fs(self, method, path, **kw):
        url = FS_URL.format(self.project_id) + "/" + path
        try:
            r = self.http.request(method, url, headers={"Authorization": f"Bearer {self.token()}"}, timeout=30, **kw)
        except requests.exceptions.RequestException:
            raise CloudError("No internet connection to the database.")
        if r.status_code == 404:
            return None
        if r.status_code in (401, 403):
            raise PermissionDenied("Not allowed.")
        if not r.ok:
            raise CloudError(f"Database error {r.status_code}: {r.text[:200]}")
        return r.json() if r.content else {}

    def get_doc(self, path):
        d = self._fs("GET", path)
        return _doc_to_dict(d) if d else None

    def set_fields(self, path, fields: dict):
        """Create the document or update just these fields."""
        params = [("updateMask.fieldPaths", k) for k in fields]
        self._fs("PATCH", path, params=params, json={"fields": {k: _enc(v) for k, v in fields.items()}})

    def delete_doc(self, path):
        self._fs("DELETE", path)

    def list_docs(self, collection):
        out, token = [], None
        while True:
            params = {"pageSize": 300}
            if token:
                params["pageToken"] = token
            d = self._fs("GET", collection, params=params) or {}
            out += [_doc_to_dict(x) for x in d.get("documents", [])]
            token = d.get("nextPageToken")
            if not token:
                return out

    # ---------------------------------------------------------- app logic
    def is_admin(self):
        try:
            return self.get_doc(f"admins/{self.uid}") is not None
        except PermissionDenied:
            return False

    def profile(self):
        return self.get_doc(f"users/{self.uid}")

    def ensure_profile(self):
        p = self.profile()
        if p is None:
            self.set_fields(f"users/{self.uid}", {"email": self.email, "status": "new", "created_at": now_iso()})
            p = self.profile()
        return p

    def request_access(self, name, affiliation, note):
        self.set_fields(f"users/{self.uid}", {"name": name, "affiliation": affiliation, "note": note,
                                              "status": "requested", "requested_at": now_iso()})

    def claim_device(self, device_id, device_name):
        """Make this computer the one allowed computer for the account."""
        self.set_fields(f"users/{self.uid}", {"device_id": device_id, "device_name": device_name,
                                              "last_seen": now_iso()})

    def fetch_key(self):
        try:
            d = self.get_doc(f"apiKeys/{self.uid}")
        except PermissionDenied:
            return None
        return (d or {}).get("key") or None

    # admin
    def admin_users(self):
        return sorted(self.list_docs("users"), key=lambda u: (u.get("status") != "requested", u.get("email", "")))

    def admin_approve(self, uid, key):
        self.set_fields(f"apiKeys/{uid}", {"key": key.strip(), "assigned_at": now_iso(), "assigned_by": self.email})
        self.set_fields(f"users/{uid}", {"status": "approved", "decided_at": now_iso()})

    def admin_set_status(self, uid, status):
        self.set_fields(f"users/{uid}", {"status": status, "decided_at": now_iso()})
        if status in ("revoked", "rejected"):
            self.delete_doc(f"apiKeys/{uid}")

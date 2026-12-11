"""In-memory stand-in for the Firebase Auth + Firestore REST APIs, enforcing the same access
rules as firebase/firestore.rules (simplified). Used by the tests only."""

import json
import re
import uuid


class Resp:
    def __init__(self, status, data=None):
        self.status_code, self._data = status, data
        self.ok = 200 <= status < 300
        self.headers = {"content-type": "application/json"}
        self.content = b"" if data is None else json.dumps(data).encode()
        self.text = self.content.decode()

    def json(self):
        return self._data


def _enc(v):
    if isinstance(v, bool):
        return {"booleanValue": v}
    return {"stringValue": str(v)}


class FakeFirebase:
    def __init__(self):
        self.accounts = {}   # email -> {uid, pw}
        self.tokens = {}     # token -> uid
        self.emails = {}     # uid -> email
        self.docs = {}       # "users/uid" -> dict
        self.resets = []

    # --- helpers
    def add_admin(self, email, pw):
        uid = self._create(email, pw)
        self.docs[f"admins/{uid}"] = {"email": email}
        return uid

    def _create(self, email, pw):
        uid = uuid.uuid4().hex[:12]
        self.accounts[email] = {"uid": uid, "pw": pw}
        self.emails[uid] = email
        return uid

    def _session(self, uid):
        tok, ref = "id-" + uuid.uuid4().hex, "rf-" + uid
        self.tokens[tok] = uid
        return {"localId": uid, "email": self.emails[uid], "idToken": tok, "refreshToken": ref, "expiresIn": "3600"}

    def _is_admin(self, uid):
        return f"admins/{uid}" in self.docs

    # --- requests.Session interface
    def post(self, url, json=None, data=None, timeout=None):
        if "accounts:signUp" in url:
            if json["email"] in self.accounts:
                return Resp(400, {"error": {"message": "EMAIL_EXISTS"}})
            return Resp(200, self._session(self._create(json["email"], json["password"])))
        if "accounts:signInWithPassword" in url:
            a = self.accounts.get(json["email"])
            if not a or a["pw"] != json["password"]:
                return Resp(400, {"error": {"message": "INVALID_LOGIN_CREDENTIALS"}})
            return Resp(200, self._session(a["uid"]))
        if "accounts:sendOobCode" in url:
            self.resets.append(json["email"])
            return Resp(200, {})
        if "accounts:update" in url:
            uid = self.tokens.get(json["idToken"])
            self.accounts[self.emails[uid]]["pw"] = json["password"]
            return Resp(200, self._session(uid))
        if "securetoken" in url:
            uid = data["refresh_token"].removeprefix("rf-")
            if uid not in self.emails:
                return Resp(400, {"error": {"message": "INVALID_REFRESH_TOKEN"}})
            s = self._session(uid)
            return Resp(200, {"user_id": uid, "id_token": s["idToken"], "refresh_token": s["refreshToken"], "expires_in": "3600"})
        return Resp(404, {})

    def request(self, method, url, headers=None, params=None, json=None, timeout=None):
        uid = self.tokens.get((headers or {}).get("Authorization", "").removeprefix("Bearer "))
        if not uid:
            return Resp(401, {})
        path = re.sub(r"^.*/documents/", "", url)
        parts = path.split("/")
        admin = self._is_admin(uid)
        if len(parts) == 1:  # list collection
            if not admin:
                return Resp(403, {})
            docs = [{"name": f"x/documents/{k}", "fields": {f: _enc(v) for f, v in d.items()}}
                    for k, d in self.docs.items() if k.startswith(parts[0] + "/")]
            return Resp(200, {"documents": docs})
        coll, doc_id = parts
        existing = self.docs.get(path)
        if method == "GET":
            if coll == "admins":
                ok = doc_id == uid or admin
            elif coll == "users":
                ok = doc_id == uid or admin
            elif coll == "apiKeys":
                ok = admin or (doc_id == uid and self.docs.get(f"users/{uid}", {}).get("status") == "approved")
            else:
                ok = False
            if not ok:
                return Resp(403, {})
            if existing is None:
                return Resp(404, {})
            return Resp(200, {"name": f"x/documents/{path}", "fields": {f: _enc(v) for f, v in existing.items()}})
        if method == "PATCH":
            fields = {k: list(v.values())[0] for k, v in json["fields"].items()}
            new = dict(existing or {}, **fields)
            if not admin:
                if coll != "users" or doc_id != uid:
                    return Resp(403, {})
                if existing is None:
                    if new.get("status") not in ("new", "requested") or new.get("email") != self.emails[uid]:
                        return Resp(403, {})
                else:
                    allowed = {"name", "affiliation", "note", "status", "requested_at", "device_id", "device_name", "last_seen"}
                    if set(fields) - allowed:
                        return Resp(403, {})
                    if new.get("status") != existing.get("status") and not (
                            new.get("status") == "requested" and existing.get("status") in ("new", "rejected")):
                        return Resp(403, {})
            self.docs[path] = new
            return Resp(200, {"name": path})
        if method == "DELETE":
            if not admin:
                return Resp(403, {})
            self.docs.pop(path, None)
            return Resp(200, {})
        return Resp(405, {})

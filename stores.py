"""Keys, tokens and HTTP for App Store Connect and Google Play, shared by the store commands.

Only GET requests leave this module until allow_writes() is called, which the commands do for --yes.
"""
import base64, json, os, struct, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

KEYS = Path(os.environ.get("APP_PUBLISH_KEYS", Path.home() / ".config/app-publish"))
SHARED = KEYS / "shared"
# The tests point these at a fake.
APPLE = os.environ.get("APP_PUBLISH_APPLE_URL", "https://api.appstoreconnect.apple.com")
GOOGLE = os.environ.get("APP_PUBLISH_GOOGLE_URL", "https://androidpublisher.googleapis.com")
GOOGLE_TOKEN = os.environ.get("APP_PUBLISH_GOOGLE_TOKEN_URL", "https://oauth2.googleapis.com/token")
TIMEOUT = 60
_writes = False


class Stop(Exception):
    """Something is unclear or failed. The message says what to do."""


def allow_writes():
    global _writes
    _writes = True


def run(main):
    """Runs a command. Problems end it with a plain message and exit code 1."""
    try:
        main()
    except Stop as stop:
        sys.exit(str(stop))
    except KeyboardInterrupt:
        sys.exit(130)


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


def _jwt(head, body, sign):
    text = b".".join(_b64(json.dumps(part).encode()) for part in (head, body))
    return (text + b"." + _b64(sign(text))).decode()


def _key(file):
    if not file.is_file() or not file.stat().st_size:
        raise Stop(f"Missing key: {file}. See README.md, Prepare once.")
    return file.read_bytes()


def request(method, url, data=None, headers=None, reads=False, timeout=None):
    """One HTTP call. reads=True marks a POST that changes nothing, such as a price conversion."""
    if method != "GET" and not (_writes or reads):
        raise Stop(f"Refused to send {method} {url.split('?')[0]} without --yes")
    if isinstance(data, (dict, list)):
        data, headers = json.dumps(data).encode(), {"Content-Type": "application/json", **(headers or {})}
    where = f"{method} {url.split('?')[0]}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, headers or {}, method=method), timeout=timeout or TIMEOUT) as r:
            body = r.read()
            return json.loads(body) if body[:1] in (b"{", b"[") else {}
    except urllib.error.HTTPError as error:
        text = error.read().decode(errors="replace")
        try:
            found = json.loads(text)
            if isinstance(found.get("errors"), list):  # Apple
                errors = found["errors"] + [e for x in found["errors"] for group in ((x.get("meta") or {}).get("associatedErrors") or {}).values() for e in group]
                text = "; ".join(f"{e.get('code', '')} {e.get('detail') or e.get('title', '')}".strip() for e in errors)
            elif isinstance(found.get("error"), dict):  # Google
                text = found["error"].get("message", text)
        except ValueError:
            pass
        failure = Stop(f"{where} answered {error.code}: {text[:700]}")
        failure.code = error.code
        raise failure from None
    except (urllib.error.URLError, OSError) as error:
        raise Stop(f"{where} failed: {getattr(error, 'reason', error)}") from None


class Apple:
    """App Store Connect API with the shared team key, or another key saved beside it."""

    def __init__(self, name="apple-key"):
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec, utils
        private = serialization.load_pem_private_key(_key(SHARED / f"{name}.p8"), None)

        def sign(text):
            r, s = utils.decode_dss_signature(private.sign(text, ec.ECDSA(hashes.SHA256())))
            return r.to_bytes(32, "big") + s.to_bytes(32, "big")

        self.head = {"alg": "ES256", "kid": _key(SHARED / f"{name}-id.txt").decode().strip(), "typ": "JWT"}
        self.issuer, self.sign, self.expires = _key(SHARED / "apple-issuer.txt").decode().strip(), sign, 0

    def auth(self):
        now = int(time.time())
        if now > self.expires - 60:  # Apple allows 20 minutes; long jobs get a new token.
            self.expires = now + 900
            self.token = _jwt(self.head, {"iss": self.issuer, "iat": now, "exp": self.expires, "aud": "appstoreconnect-v1"}, self.sign)
        return {"Authorization": "Bearer " + self.token}

    def call(self, method, path, body=None, **query):
        url = path if path.startswith("http") else f"{APPLE}/{path.lstrip('/')}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        return request(method, url, body, self.auth())

    def pages(self, path, **query):
        """Every item of a list, following pages, and the items included with them."""
        found = self.call("GET", path, **query)
        data, included = found.get("data"), found.get("included", [])
        while isinstance(data, list) and found.get("links", {}).get("next"):
            found = self.call("GET", found["links"]["next"])
            data += found["data"]
            included += found.get("included", [])
        return data, included

    def get(self, path, **query):
        return self.pages(path, **query)[0]

    def first(self, path, **query):
        """The single item at a path, or None when Apple has none."""
        try:
            return self.call("GET", path, **query).get("data")
        except Stop as stop:
            if getattr(stop, "code", 0) == 404:
                return None
            raise

    def send(self, method, path, kind=None, id=None, attributes=None, included=None, **relations):
        """Creates, changes or deletes one item. A relation is (type, id) or a list of them."""
        if not kind:
            return self.call(method, path)
        data = {"type": kind}
        if id:
            data["id"] = id
        if attributes is not None:
            data["attributes"] = attributes
        if relations:
            data["relationships"] = {name: {"data": [{"type": t, "id": i} for t, i in value] if isinstance(value, list)
                                            else {"type": value[0], "id": value[1]}} for name, value in relations.items()}
        body = {"data": data}
        if included:
            body["included"] = included
        return self.call(method, path, body).get("data")

    def app(self, bundle_id):
        # The filter also matches longer IDs, so compare exactly.
        apps = [a for a in self.get("v1/apps", **{"filter[bundleId]": bundle_id}) if a["attributes"]["bundleId"] == bundle_id]
        if len(apps) != 1:
            raise Stop(f"App Store Connect has {len(apps)} apps with the ID {bundle_id}. Create its app page first.")
        return apps[0]

    def version(self, app, version):
        """The iPhone version with exactly this number, or None."""
        found = [v for v in self.get(f"v1/apps/{app['id']}/appStoreVersions", **{"filter[versionString]": version, "filter[platform]": "IOS"})
                 if v["attributes"]["versionString"] == version]
        if len(found) > 1:
            raise Stop(f"App Store Connect has {len(found)} iPhone versions numbered {version}")
        return found[0] if found else None

    def build(self, app, version, build):
        """The one usable build with this version and build number. Never picks for you."""
        builds = self.get("v1/builds", **{"filter[app]": app["id"], "filter[preReleaseVersion.version]": version,
                                         "filter[preReleaseVersion.platform]": "IOS", "limit": 200})
        found = [b for b in builds if b["attributes"]["version"] == build]
        if len(found) != 1:
            have = ", ".join(sorted(b["attributes"]["version"] for b in builds)) or "none"
            raise Stop(f"Found {len(found)} builds numbered {build} for version {version}. Uploaded for {version}: {have}")
        state = found[0]["attributes"]
        if state["processingState"] != "VALID" or state.get("expired"):
            raise Stop(f"Build {build} can't be used: {state['processingState']}{', expired' if state.get('expired') else ''}")
        return found[0]

    def upload(self, operations, data):
        """Sends a file in the parts Apple asked for."""
        for part in operations:
            request(part["method"], part["url"], data[part["offset"]:part["offset"] + part["length"]],
                    {h["name"]: h["value"] for h in part["requestHeaders"]}, timeout=300)


class Google:
    """Google Play Developer API for one app with the shared service account."""

    def __init__(self, app_id):
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding
        key, now = json.loads(_key(SHARED / "play.json")), int(time.time())
        private = serialization.load_pem_private_key(key["private_key"].encode(), None)
        assertion = _jwt({"alg": "RS256", "typ": "JWT"}, {
            "iss": key["client_email"], "scope": "https://www.googleapis.com/auth/androidpublisher",
            "aud": "https://oauth2.googleapis.com/token", "iat": now, "exp": now + 3000,
        }, lambda text: private.sign(text, padding.PKCS1v15(), hashes.SHA256()))
        form = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion})
        self.headers = {"Authorization": "Bearer " + request("POST", GOOGLE_TOKEN, form.encode(), reads=True)["access_token"]}
        self.app_id, self.root = app_id, f"androidpublisher/v3/applications/{app_id}"

    def call(self, method, path, body=None, upload=None, reads=False, **query):
        url = f"{GOOGLE}/{'upload/' if upload else ''}{self.root}/{path}".rstrip("/")
        if upload:
            query["uploadType"] = "media"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        headers = {**self.headers, "Content-Type": upload} if upload else self.headers
        return request(method, url, body, headers, reads, 300 if upload else None)

    def get(self, path, **query):
        return self.call("GET", path, **query)

    def edit(self, change):
        """Runs change(edit path) in an edit and saves it. The edit is dropped when anything fails."""
        edit = "edits/" + self.call("POST", "edits", {})["id"]
        try:
            change(edit)
            # Never pull another change out of review without anyone asking for it.
            self.call("POST", edit + ":commit", changesInReviewBehavior="ERROR_IF_IN_REVIEW")
        except Stop:
            try:
                self.call("DELETE", edit)
            except Stop:
                pass
            raise


def state_of(version):
    """Apple's state of a version, in the newer wording when it is there."""
    return version["attributes"].get("appVersionState") or version["attributes"]["appStoreState"]


def png(file):
    """Width, height and whether a PNG file has transparency information."""
    with open(file, "rb") as stream:
        head = stream.read(26)
    if len(head) < 26 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        raise Stop(f"{file} is not a PNG picture")
    width, height, _, kind = struct.unpack(">IIBB", head[16:26])
    return width, height, kind in (4, 6)


def confirm(yes, plan, done="Done."):
    """Prints what will change. Returns True when the caller may go on and change it."""
    if not plan:
        print("Nothing to change.")
        return False
    print("Will change:" if yes else "Would change:")
    for line in plan:
        print("  " + line)
    if not yes:
        print("Nothing was changed. Add --yes to do it.")
        return False
    allow_writes()
    return True

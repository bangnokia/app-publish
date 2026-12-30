"""A small stand-in for App Store Connect, Google Play and the other services, for the tests.

It keeps just enough state to show that running a command twice changes nothing the second time.
Every request is recorded in .calls as (method, path with query, body).
"""
import copy, json, re, threading, urllib.parse
import socketserver
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Server(ThreadingHTTPServer):
    def server_bind(self):  # The usual one looks up this computer's name, which can take seconds.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address

TERRITORIES = ["USA", "CAN", "VNM", "DEU"]
PRICES = ["0.99", "4.99", "39.99"]


def item(kind, id, attributes=None, **relations):
    found = {"type": kind, "id": id, "attributes": attributes or {}}
    if relations:
        found["relationships"] = {name: {"data": [{"type": t, "id": i} for t, i in value] if isinstance(value, list)
                                         else {"type": value[0], "id": value[1]}} for name, value in relations.items()}
    return found


class Fake:
    def __init__(self):
        self.calls, self.fail, self.count = [], {}, 0
        self.app = {"id": "100", "bundleId": "app.example"}
        self.versions = [{"id": "ver1", "versionString": "1.0", "state": "PREPARE_FOR_SUBMISSION", "build": None}]
        self.builds = [{"id": "b7", "version": "7", "marketing": "1.0", "processingState": "VALID", "expired": False},
                       {"id": "b8", "version": "8", "marketing": "1.0", "processingState": "VALID", "expired": False}]
        self.groups, self.subs, self.submissions = [], [], []
        self.screens = {"APP_IPHONE_67": ["old1", "old2"]}
        self.tracks = {"internal": [{"name": "1.0", "codes": [7], "state": "PUBLISHED", "status": "completed", "notes": [{"language": "en-US", "text": "First"}]}]}
        self.bundles, self.play_subs, self.edits, self.safety = [7, 8], {}, {}, None
        self.services = {"revenuecat": 200}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self):
                size = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(size) if size else b""
                kind = self.headers.get("Content-Type", "")
                body = json.loads(raw) if raw and "json" in kind else (raw or None)
                parts = urllib.parse.urlsplit(self.path)
                query = dict(urllib.parse.parse_qsl(parts.query))
                with fake.lock:
                    fake.calls.append((self.command, self.path, body))
                    status, found = fake.route(self.command, parts.path, query, body, self.headers)
                data = b"" if status == 204 else json.dumps(found).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = answer

        self.lock = threading.Lock()
        self.server = Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def writes(self):
        """Calls that would change a store. Signing in and converting prices change nothing."""
        return [(m, p) for m, p, _ in self.calls if m != "GET" and p != "/token" and "convertRegionPrices" not in p]

    def new(self, prefix):
        self.count += 1
        return f"{prefix}{self.count}"

    def route(self, method, path, query, body, headers):
        for (verb, pattern), status in self.fail.items():
            if verb == method and re.search(pattern, path):
                return status, {"errors": [{"code": "FAKE", "detail": "the fake refused"}], "error": {"message": "the fake refused"}}
        if path == "/token":
            return 200, {"access_token": "fake-token"}
        if path.startswith("/upload/apple/"):
            return 200, {}
        if path.startswith(("/v1/", "/v2/")):
            if not headers.get("Authorization", "").startswith("Bearer "):
                return 401, {"errors": [{"code": "NOT_AUTHORIZED", "detail": "no token"}]}
            return self.apple(method, path, query, body)
        if "androidpublisher" in path:
            return self.google(method, path.split("/applications/", 1)[1].split("/", 1)[-1], query, body)
        return self.other(path, headers, body)

    # ---------- Apple ----------

    def version(self, v):
        return item("appStoreVersions", v["id"], {"versionString": v["versionString"], "appStoreState": v["state"], "appVersionState": v["state"], "platform": "IOS"})

    def build(self, b):
        return item("builds", b["id"], {"version": b["version"], "processingState": b["processingState"], "expired": b["expired"], "uploadedDate": "2026-12-01"})

    def sub(self, s):
        return item("subscriptions", s["id"], {"productId": s["productId"], "name": s["productId"], "state": s["state"], "subscriptionPeriod": s["period"]})

    def apple(self, method, path, query, body):
        data = (body or {}).get("data", {}) if isinstance(body, dict) else {}
        attributes, relations = data.get("attributes", {}), data.get("relationships", {})
        link = lambda name: relations[name]["data"]["id"]
        match = lambda pattern: re.fullmatch(pattern, path)
        by = lambda items, id: next(i for i in items if i["id"] == id)
        ok = lambda found, **more: (200, {"data": found, **more})
        if method == "GET":
            if path == "/v1/apps":
                wanted = query.get("filter[bundleId]")
                if "filter[appStoreVersions.appStoreState]" in query:
                    return ok([])
                return ok([item("apps", self.app["id"], {"bundleId": self.app["bundleId"]})] if wanted in (None, self.app["bundleId"]) else [])
            if path in ("/v1/users", "/v1/certificates"):
                return ok([item("certificates", "c1", {"serialNumber": getattr(self, "serial", "0")})])
            if match(r"/v1/apps/\w+/appStoreVersions"):
                wanted = query.get("filter[versionString]")
                return ok([self.version(v) for v in self.versions if wanted in (None, v["versionString"])])
            if m := match(r"/v1/appStoreVersions/(\w+)/build"):
                build = by(self.versions, m[1])["build"]
                return ok(self.build(by(self.builds, build))) if build else (404, {"errors": [{"code": "NOT_FOUND", "detail": "no build"}]})
            if path == "/v1/builds":
                return ok([self.build(b) for b in self.builds if b["marketing"] == query.get("filter[preReleaseVersion.version]")])
            if match(r"/v1/apps/\w+/subscriptionGroups"):
                groups = [item("subscriptionGroups", g["id"], {"referenceName": g["referenceName"]},
                               subscriptions=[("subscriptions", s["id"]) for s in self.subs if s["group"] == g["id"]]) for g in self.groups]
                return ok(groups, included=[self.sub(s) for s in self.subs])
            if m := match(r"/v1/subscriptions/(\w+)/versions"):
                return ok([item("subscriptionVersions", v["id"], {"version": 1, "state": v["state"]}) for v in by(self.subs, m[1])["versions"]])
            if m := match(r"/v1/subscriptionGroups/(\w+)/versions"):
                return ok([item("subscriptionGroupVersions", v["id"], {"version": 1, "state": v["state"]}) for v in by(self.groups, m[1])["versions"]])
            if path == "/v1/reviewSubmissions":
                states = query.get("filter[state]", "").split(",") if query.get("filter[state]") else None
                return ok([item("reviewSubmissions", s["id"], {"state": s["state"], "platform": "IOS", "submittedDate": s.get("sent")})
                           for s in self.submissions if not states or s["state"] in states])
            if m := match(r"/v1/reviewSubmissions/(\w+)/items"):
                return ok([item("reviewSubmissionItems", f"i{n}", {"state": "READY_FOR_REVIEW"}, **{name: (kind, id)})
                           for n, (name, kind, id) in enumerate(by(self.submissions, m[1])["items"])])
            if m := match(r"/v1/subscriptions/(\w+)/subscriptionLocalizations"):
                return ok([item("subscriptionLocalizations", f"w{n}", {"locale": w}) for n, w in enumerate(by(self.subs, m[1])["words"])])
            if m := match(r"/v1/subscriptions/(\w+)/prices"):
                prices = by(self.subs, m[1])["prices"]
                return ok([item("subscriptionPrices", f"p{t}", {}, territory=("territories", t), subscriptionPricePoint=("subscriptionPricePoints", p))
                           for t, p in prices.items()],
                          included=[item("subscriptionPricePoints", p, {"customerPrice": p.split("-")[-1]}) for p in prices.values()])
            if m := match(r"/v1/subscriptions/(\w+)/(subscriptionAvailability|appStoreReviewScreenshot)"):
                has = by(self.subs, m[1])["sold" if m[2] == "subscriptionAvailability" else "picture"]
                return ok(item(m[2], "x1", {})) if has else (404, {"errors": [{"code": "NOT_FOUND", "detail": "none"}]})
            if m := match(r"/v1/subscriptions/(\w+)/pricePoints"):
                # Two pages, so paging is exercised.
                half = PRICES[:2] if "cursor" not in query else PRICES[2:]
                more = {} if "cursor" in query else {"links": {"next": f"{self.url}{path}?cursor=2&filter[territory]=USA"}}
                return ok([item("subscriptionPricePoints", f"pp-{m[1]}-USA-{p}", {"customerPrice": p}) for p in half], **more)
            if m := match(r"/v1/subscriptionPricePoints/([\w.-]+)/equalizations"):
                _, sub, _, price = m[1].split("-")
                return ok([item("subscriptionPricePoints", f"pp-{sub}-{t}-{price}", {"customerPrice": price}, territory=("territories", t)) for t in TERRITORIES[1:]])
            if path == "/v1/territories":
                return ok([item("territories", t, {"currency": "USD"}) for t in TERRITORIES])
            if match(r"/v1/appStoreVersions/\w+/appStoreVersionLocalizations"):
                return ok([item("appStoreVersionLocalizations", "loc1", {"locale": "en-US"})])
            if match(r"/v1/apps/\w+/appInfos"):
                return ok([item("appInfos", "info1", {"appStoreState": "PREPARE_FOR_SUBMISSION", "state": "PREPARE_FOR_SUBMISSION"})])
            if match(r"/v1/appInfos/\w+/appInfoLocalizations"):
                return ok([item("appInfoLocalizations", "name1", {"locale": "en-US"})])
            if match(r"/v1/appStoreVersionLocalizations/\w+/appScreenshotSets"):
                return ok([item("appScreenshotSets", kind, {"screenshotDisplayType": kind}) for kind in self.screens])
            if m := match(r"/v1/appScreenshotSets/(\w+)/appScreenshots"):
                return ok([item("appScreenshots", shot, {}) for shot in self.screens.get(m[1], [])])
            return 404, {"errors": [{"code": "NOT_FOUND", "detail": f"the fake has no {path}"}]}

        if m := match(r"/v1/appStoreVersions/(\w+)/relationships/build"):
            by(self.versions, m[1])["build"] = data["id"]
            return 204, {}
        if path == "/v1/appStoreVersions":
            self.versions.append({"id": self.new("ver"), "versionString": attributes["versionString"], "state": "PREPARE_FOR_SUBMISSION", "build": link("build")})
            return ok(self.version(self.versions[-1]))
        if m := match(r"/v1/appStoreVersions/(\w+)"):
            version = by(self.versions, m[1])
            version.update(versionString=attributes["versionString"], build=link("build"))
            return ok(self.version(version))
        if path == "/v1/reviewSubmissions":
            self.submissions.append({"id": self.new("r"), "state": "READY_FOR_REVIEW", "items": []})
            return ok(item("reviewSubmissions", self.submissions[-1]["id"], {"state": "READY_FOR_REVIEW"}))
        if path == "/v1/reviewSubmissionItems":
            name = next(n for n in relations if n != "reviewSubmission")
            by(self.submissions, link("reviewSubmission"))["items"].append((name, relations[name]["data"]["type"], link(name)))
            return ok(item("reviewSubmissionItems", self.new("i"), {"state": "READY_FOR_REVIEW"}))
        if m := match(r"/v1/reviewSubmissions/(\w+)"):
            submission = by(self.submissions, m[1])
            submission.update(state="WAITING_FOR_REVIEW", sent="2026-12-30T00:00:00Z")
            for name, _, id in submission["items"]:
                if name == "appStoreVersion":
                    by(self.versions, id)["state"] = "WAITING_FOR_REVIEW"
                for owner in self.subs + self.groups:
                    for version in owner["versions"]:
                        if version["id"] == id:
                            version["state"] = "WAITING_FOR_REVIEW"
                            owner["state"] = "WAITING_FOR_REVIEW"
            return ok(item("reviewSubmissions", m[1], {"state": "WAITING_FOR_REVIEW"}))
        if path == "/v1/appStoreVersionReleaseRequests":
            by(self.versions, link("appStoreVersion"))["state"] = "READY_FOR_DISTRIBUTION"
            return ok(item("appStoreVersionReleaseRequests", self.new("rr")))
        if path in ("/v1/subscriptionVersions", "/v1/subscriptionGroupVersions"):
            owner = by(self.subs, link("subscription")) if "subscription" in relations else by(self.groups, link("subscriptionGroup"))
            owner["versions"].append({"id": self.new("sv"), "state": "PREPARE_FOR_SUBMISSION"})
            return ok(item(path.split("/")[-1], owner["versions"][-1]["id"], {"version": 1, "state": "PREPARE_FOR_SUBMISSION"}))
        if path == "/v1/subscriptionGroups":
            self.groups.append({"id": self.new("g"), "referenceName": attributes["referenceName"], "versions": []})
            return ok(item("subscriptionGroups", self.groups[-1]["id"], attributes))
        if path == "/v1/subscriptions":
            self.subs.append({"id": self.new("s"), "group": link("group"), "productId": attributes["productId"], "state": "MISSING_METADATA",
                              "period": attributes["subscriptionPeriod"], "versions": [], "words": [], "prices": {}, "sold": False, "picture": False})
            return ok(self.sub(self.subs[-1]))
        if path == "/v1/subscriptionLocalizations":
            by(self.subs, link("subscription"))["words"].append(attributes["locale"])
        elif path == "/v1/subscriptionPrices":
            by(self.subs, link("subscription"))["prices"][link("territory")] = link("subscriptionPricePoint")
        elif path == "/v1/subscriptionAvailabilities":
            by(self.subs, link("subscription"))["sold"] = True
        elif path == "/v1/subscriptionAppStoreReviewScreenshots":
            by(self.subs, link("subscription"))["picture"] = True
        elif path == "/v1/appScreenshotSets":
            self.screens[attributes["screenshotDisplayType"]] = []
            return ok(item("appScreenshotSets", attributes["screenshotDisplayType"], attributes))
        elif path == "/v1/appScreenshots":
            self.screens[link("appScreenshotSet")].append(self.new("shot"))
        elif m := match(r"/v1/appScreenshots/(\w+)"):
            if method == "DELETE":
                for shots in self.screens.values():
                    if m[1] in shots:
                        shots.remove(m[1])
                return 204, {}
        elif not re.match(r"/v1/(subscriptionGroupLocalizations|appStoreVersionLocalizations|appInfos|appInfoLocalizations|subscriptionAppStoreReviewScreenshots)", path):
            return 404, {"errors": [{"code": "NOT_FOUND", "detail": f"the fake has no {method} {path}"}]}
        size = attributes.get("fileSize", 0)
        operations = [{"method": "PUT", "url": f"{self.url}/upload/apple/{self.count}", "offset": 0, "length": size, "requestHeaders": [{"name": "Content-Type", "value": "image/png"}]}]
        return ok(item(data.get("type", "x"), data.get("id") or self.new("n"), {**attributes, "uploadOperations": operations}))

    # ---------- Google ----------

    def google(self, method, path, query, body):
        match = lambda pattern: re.fullmatch(pattern, path)
        if m := match(r"tracks/(\w+)/releases"):
            return 200, {"releases": [{"releaseName": r["name"], "track": m[1], "releaseLifecycleState": "RELEASE_LIFECYCLE_STATE_" + r["state"],
                                       "activeArtifacts": [{"versionCode": c} for c in r["codes"]]} for r in self.tracks.get(m[1], [])]}
        if path == "subscriptions" and method == "GET":
            return 200, {"subscriptions": list(self.play_subs.values())}
        if path == "subscriptions":
            self.play_subs[query["productId"]] = copy.deepcopy(body)
            for plan in self.play_subs[query["productId"]]["basePlans"]:
                plan["state"] = "DRAFT"
            return 200, body
        if m := match(r"subscriptions/([\w.]+)/basePlans/(\w+):activate"):
            next(b for b in self.play_subs[m[1]]["basePlans"] if b["basePlanId"] == m[2])["state"] = "ACTIVE"
            return 200, self.play_subs[m[1]]
        if path == "pricing:convertRegionPrices":
            price = body["price"]
            return 200, {"convertedRegionPrices": {code: {"regionCode": code, "price": {**price, "currencyCode": "USD" if code == "US" else "EUR"}} for code in ("US", "DE", "VN")},
                         "convertedOtherRegionsPrice": {"usdPrice": price, "eurPrice": {**price, "currencyCode": "EUR"}}, "regionVersion": {"version": "2026/01"}}
        if path == "dataSafety":
            self.safety = body["safetyLabels"]
            return 200, {}
        if path == "edits":
            id = self.new("e")
            self.edits[id] = copy.deepcopy(self.tracks)
            return 200, {"id": id}
        if m := match(r"edits/(\w+)(:commit)?"):
            staged = self.edits.pop(m[1])
            if m[2]:
                self.tracks = staged
            return 200, {"id": m[1]}
        if match(r"edits/\w+/bundles"):
            return 200, {"bundles": [{"versionCode": c} for c in self.bundles]}
        if m := match(r"edits/(\w+)/tracks/(\w+)"):
            staged = self.edits[m[1]]
            if method == "PUT":
                staged[m[2]] = [{"name": r.get("name", ""), "codes": [int(c) for c in r["versionCodes"]], "status": r["status"], "notes": r.get("releaseNotes", []),
                                 "state": "PUBLISHED" if any(int(c) in old["codes"] and old["state"] == "PUBLISHED" for c in r["versionCodes"] for old in staged.get(m[2], []))
                                 else "IN_REVIEW"} for r in body["releases"]]
                return 200, body
            return 200, {"track": m[2], "releases": [{"name": r["name"], "versionCodes": [str(c) for c in r["codes"]], "status": r["status"], "releaseNotes": r["notes"],
                                                    **({"userFraction": r["share"]} if "share" in r else {})} for r in staged.get(m[2], [])]}
        if match(r"edits/\w+/(listings/[\w-]+(/\w+)?|details)"):
            return 200, {}
        return 404, {"error": {"message": f"the fake has no {method} {path}"}}

    # ---------- Cloudflare, RevenueCat, Polar and the MCP services ----------

    def other(self, path, headers, body):
        if not headers.get("Authorization"):
            return 401, {}
        if path.startswith("/cloudflare/zones"):
            return 200, {"result": [], "result_info": {"total_count": 2}}
        if path.startswith("/cloudflare/accounts/"):
            return 200, {"result": {"id": "acc"}}
        if path == "/revenuecat/projects":
            return self.services["revenuecat"], {"items": [{"name": "Example"}]}
        if path == "/polar/organizations/":
            return 200, {"items": [{"slug": "example", "status": "active"}]}
        if path.startswith("/mcp/"):
            answers = {"overview": {"domains": 1, "mailboxes": 2}, "projects_list": {"data": [{}]},
                       "postslop_accounts": {"accounts": [{"connected": True, "enabled": True}], "publishingEnabled": True}}
            text = json.dumps(answers[body["params"]["name"]])
            return 200, {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": text}]}}
        return 404, {}

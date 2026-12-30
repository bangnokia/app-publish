"""Tests for the store commands, against a fake of both stores. Run: python3 -m unittest discover tests

Every request a command sends is also checked against Apple's and Google's own API descriptions.
Nothing here reaches a real store or reads a real key.
"""
import json, os, shutil, site, stat, struct, subprocess, sys, tempfile, unittest, zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake, specs
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

KIT = Path(__file__).resolve().parent.parent
PEM = (serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
APPLE_KEY = ec.generate_private_key(ec.SECP256R1()).private_bytes(*PEM)
GOOGLE_KEY = rsa.generate_private_key(65537, 2048).private_bytes(*PEM).decode()


def png(file, width, height, alpha=False):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = zlib.compress(b"\0" * ((width * (4 if alpha else 3) + 1) * height), 1)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6 if alpha else 2, 0, 0, 0))
                     + chunk(b"IDAT", rows) + chunk(b"IEND", b""))


def script(file, text):
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("#!/usr/bin/env bash\n" + text)
    file.chmod(file.stat().st_mode | stat.S_IEXEC)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.fake = fake.Fake()
        self.addCleanup(self.fake.close)
        self.keys = self.tmp / "keys"
        shared = self.keys / "shared"
        (self.keys / "apps/app.example").mkdir(parents=True)
        shared.mkdir()
        (shared / "apple-key.p8").write_bytes(APPLE_KEY)
        (shared / "apple-key-id.txt").write_text("KEYID12345\n")
        (shared / "apple-issuer.txt").write_text("issuer\n")
        (shared / "play.json").write_text(json.dumps({"client_email": "bot@example.iam", "private_key": GOOGLE_KEY}))
        self.env = {"PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}", "HOME": str(self.tmp), "PYTHONUSERBASE": site.getuserbase(), "APP_PUBLISH_KEYS": str(self.keys),
                    "APP_PUBLISH_APPLE_URL": self.fake.url, "APP_PUBLISH_GOOGLE_URL": self.fake.url, "APP_PUBLISH_GOOGLE_TOKEN_URL": self.fake.url + "/token"}

    def tearDown(self):
        self.assertEqual(specs.check(self.fake.calls), [], "a request doesn't fit the store's own API description")

    def run_(self, *command, code=0, stdin=None):
        done = subprocess.run([str(KIT / command[0]), *map(str, command[1:])], env=self.env, capture_output=True, text=True, input=stdin, timeout=120)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def sent(self):
        return [f"{m} {p.split('?')[0]}" for m, p in self.fake.writes()]

    def subscription(self, name="plus_monthly", state="READY_TO_SUBMIT", versions=("PREPARE_FOR_SUBMISSION",), prices=None, group=True):
        if group and not self.fake.groups:
            self.fake.groups.append({"id": "g1", "referenceName": "Plus", "versions": [{"id": "gv1", "state": "PREPARE_FOR_SUBMISSION"}]})
        id = f"s{len(self.fake.subs) + 1}"
        self.fake.subs.append({"id": id, "group": "g1", "productId": name, "state": state, "period": "ONE_MONTH", "words": ["en-US"],
                               "versions": [{"id": f"{id}v{n}", "state": s} for n, s in enumerate(versions)],
                               "prices": prices if prices is not None else {"USA": f"pp-{id}-USA-4.99"}, "sold": True, "picture": True})

    def listing(self, **change):
        folder = self.tmp / "store"
        listing = {"locale": "en-US", "description": "A quiet place for notes.",
                   "google": {"title": "Example", "short": "Notes that open fast.", "contact": {"email": "hi@example.com", "website": "https://example.com"}},
                   "apple": {"id": "100", "subtitle": "Fast and tidy", "keywords": "notes,memo", "promo": "Write it down.", "category": "PRODUCTIVITY",
                             "copyright": "2026 Example", "support": "https://example.com/help", "marketing": "https://example.com",
                             "privacy": "https://example.com/privacy"}}
        for key, value in change.items():
            store, _, field = key.partition("_")
            listing[store][field] = value
        folder.mkdir(exist_ok=True)
        (folder / "listing.json").write_text(json.dumps(listing))
        png(folder / "google/icon.png", 512, 512, alpha=True)
        png(folder / "google/feature.png", 1024, 500)
        for name in ("1-list", "2-write"):
            png(folder / f"google/{name}.png", 1080, 2160)
            png(folder / f"apple/iphone/{name}.png", 1320, 2868)
        png(folder / "apple/ipad/1-list.png", 2064, 2752)
        return folder


class Guard(Case):
    def test_nothing_but_get_leaves_without_yes(self):
        code = "import stores\ntry:\n    stores.request('POST', 'http://127.0.0.1:9/x', {})\nexcept stores.Stop as stop:\n    print(stop)\n"
        out = subprocess.run([sys.executable, "-c", code], cwd=KIT, env=self.env, capture_output=True, text=True).stdout
        self.assertIn("Refused to send POST", out)


class AppleSubmit(Case):
    ARGS = ("store", "submit", "apple", "app.example", "--version", "1.0", "--build", "7")

    def test_without_yes_it_only_reads_and_shows_the_plan(self):
        self.subscription()
        out = self.run_(*self.ARGS, "--subscriptions", "plus_monthly")
        for line in ("attach build 7 to version 1.0", "open a review submission", "add version 1.0 with build 7",
                     "add subscription group Plus", "add subscription plus_monthly", "send it to App Review", "Nothing was changed"):
            self.assertIn(line, out)
        self.assertEqual(self.sent(), [])

    def test_yes_sends_exactly_the_named_build_with_its_subscriptions(self):
        self.subscription("plus_monthly")
        self.subscription("plus_yearly")
        self.run_(*self.ARGS, "--subscriptions", "plus_monthly,plus_yearly", "--yes")
        self.assertEqual(self.sent(), [
            "PATCH /v1/appStoreVersions/ver1/relationships/build", "POST /v1/reviewSubmissions", "POST /v1/reviewSubmissionItems",
            "POST /v1/reviewSubmissionItems", "POST /v1/reviewSubmissionItems", "POST /v1/reviewSubmissionItems", "PATCH /v1/reviewSubmissions/r1"])
        self.assertEqual(self.fake.versions[0]["build"], "b7")
        self.assertEqual(sorted(self.fake.submissions[0]["items"]), [
            ("appStoreVersion", "appStoreVersions", "ver1"), ("subscriptionGroupVersion", "subscriptionGroupVersions", "gv1"),
            ("subscriptionVersion", "subscriptionVersions", "s1v0"), ("subscriptionVersion", "subscriptionVersions", "s2v0")])
        self.assertEqual(self.fake.calls[-1][2]["data"]["attributes"], {"submitted": True})
        # A second run finds it in review and sends nothing.
        before = len(self.fake.writes())
        self.assertIn("already in review", self.run_(*self.ARGS, "--subscriptions", "plus_monthly,plus_yearly", "--yes"))
        self.assertEqual(len(self.fake.writes()), before)

    def test_a_subscription_without_a_version_gets_one(self):
        self.subscription(versions=())
        self.run_(*self.ARGS, "--subscriptions", "plus_monthly", "--yes")
        self.assertIn("POST /v1/subscriptionVersions", self.sent())
        self.assertIn(("subscriptionVersion", "subscriptionVersions", self.fake.subs[0]["versions"][0]["id"]), self.fake.submissions[0]["items"])

    def test_an_interrupted_run_is_picked_up(self):
        self.fake.fail[("PATCH", r"/v1/reviewSubmissions/")] = 409
        self.assertIn("the fake refused", self.run_(*self.ARGS, "--yes", code=1))
        self.fake.fail.clear()
        out = self.run_(*self.ARGS, "--yes")
        self.assertIn("use the open review submission", out)
        self.assertEqual(len(self.fake.submissions), 1)
        self.assertEqual(self.fake.submissions[0]["items"], [("appStoreVersion", "appStoreVersions", "ver1")])
        self.assertEqual(self.fake.submissions[0]["state"], "WAITING_FOR_REVIEW")

    def test_it_stops_when_the_build_is_unclear(self):
        self.assertIn("--build is needed", self.run_("store", "submit", "apple", "app.example", "--version", "1.0", "--yes", code=2))
        self.assertIn("Uploaded for 1.0: 7, 8", self.run_("store", "submit", "apple", "app.example", "--version", "1.0", "--build", "9", "--yes", code=1))
        self.fake.builds.append({**self.fake.builds[0], "id": "b7b"})
        self.assertIn("Found 2 builds numbered 7", self.run_(*self.ARGS, "--yes", code=1))
        self.fake.builds[1]["expired"] = True
        self.assertIn("expired", self.run_("store", "submit", "apple", "app.example", "--version", "1.0", "--build", "8", "--yes", code=1))
        self.assertIn("no iPhone version 2.0", self.run_("store", "submit", "apple", "app.example", "--version", "2.0", "--build", "7", "--yes", code=1))
        self.assertEqual(self.sent(), [])

    def test_it_stops_when_subscriptions_are_unclear_or_incomplete(self):
        self.subscription()
        self.assertIn("--subscriptions plus_monthly or --subscriptions none", self.run_(*self.ARGS, "--yes", code=1))
        self.assertIn("No subscription nope", self.run_(*self.ARGS, "--subscriptions", "nope", "--yes", code=1))
        self.fake.subs[0]["state"] = "MISSING_METADATA"
        self.assertIn("isn't complete", self.run_(*self.ARGS, "--subscriptions", "plus_monthly", "--yes", code=1))
        self.assertEqual(self.sent(), [])
        self.run_(*self.ARGS, "--subscriptions", "none", "--yes")
        self.assertEqual(self.fake.submissions[0]["items"], [("appStoreVersion", "appStoreVersions", "ver1")])

    def test_it_stops_while_another_submission_is_in_review(self):
        self.fake.submissions.append({"id": "r9", "state": "IN_REVIEW", "items": []})
        self.assertIn("Another submission", self.run_(*self.ARGS, "--yes", code=1))
        self.assertEqual(self.sent(), [])


class AppleWatchRelease(Case):
    def watch(self, state, code, build="7", extra=()):
        self.fake.versions[0].update(state=state, build="b7")
        return self.run_("store", "watch", "apple", "app.example", "--version", "1.0", "--build", build, *extra, code=code)

    def test_states_and_exit_codes(self):
        self.assertIn("uploaded", self.watch("PREPARE_FOR_SUBMISSION", 0))
        self.assertIn("in review", self.watch("WAITING_FOR_REVIEW", 2))
        self.assertIn("in review", self.watch("IN_REVIEW", 2))
        self.assertIn("app-publish release apple", self.watch("PENDING_DEVELOPER_RELEASE", 0))
        self.assertIn("refused", self.watch("REJECTED", 1))
        self.assertIn("released", self.watch("READY_FOR_DISTRIBUTION", 0))
        self.assertIn("carries build 7, not 8", self.watch("IN_REVIEW", 1, build="8"))
        self.assertEqual(self.sent(), [])

    def test_unresolved_issues_count_as_refused(self):
        self.fake.submissions.append({"id": "r1", "state": "UNRESOLVED_ISSUES", "items": []})
        self.assertIn("read Apple's reason", self.watch("PREPARE_FOR_SUBMISSION", 1))

    def test_release_only_after_approval(self):
        args = ("store", "release", "apple", "app.example", "--version", "1.0", "--build", "7")
        self.fake.versions[0].update(state="IN_REVIEW", build="b7")
        self.assertIn("not approved", self.run_(*args, "--yes", code=1))
        self.fake.versions[0]["state"] = "PENDING_DEVELOPER_RELEASE"
        self.assertIn("carries build 7, not 8", self.run_(*args[:-1], "8", "--yes", code=1))
        self.assertIn("Nothing was changed", self.run_(*args))
        self.assertEqual(self.sent(), [])
        self.run_(*args, "--yes")
        self.assertEqual(self.sent(), ["POST /v1/appStoreVersionReleaseRequests"])
        self.assertIn("already", self.run_(*args, "--yes"))
        self.assertEqual(len(self.sent()), 1)


class Google(Case):
    def test_submit_shows_then_sends_the_named_build(self):
        args = ("store", "submit", "google", "app.example", "--build", "7")
        self.assertIn("put version code 7 on the production track to everyone", self.run_(*args))
        self.assertEqual(self.sent(), [])
        self.run_(*args, "--yes")
        self.assertEqual([s.split("/app.example/")[1] for s in self.sent()], ["edits", "edits/e1/tracks/production", "edits/e1:commit"])
        put = next(body for method, path, body in self.fake.calls if method == "PUT")
        self.assertEqual(put, {"track": "production", "releases": [{"versionCodes": ["7"], "status": "completed", "name": "1.0",
                                                                   "releaseNotes": [{"language": "en-US", "text": "First"}]}]})
        self.assertIn("changesInReviewBehavior=ERROR_IF_IN_REVIEW", self.fake.calls[-1][1])
        self.assertEqual(self.fake.tracks["production"][0]["state"], "IN_REVIEW")
        self.assertIn("already in review", self.run_(*args, "--yes"))
        self.assertEqual(len(self.sent()), 3)

    def test_submit_stops_on_an_unknown_build_and_drops_a_failed_edit(self):
        self.assertIn("is in no release", self.run_("store", "submit", "google", "app.example", "--build", "99", "--yes", code=1))
        self.assertIn("a whole number", self.run_("store", "submit", "google", "app.example", "--build", "1.0", "--yes", code=2))
        self.assertEqual(self.sent(), [])
        self.fake.fail[("POST", ":commit")] = 400
        self.run_("store", "submit", "google", "app.example", "--build", "7", "--rollout", "0.2", "--yes", code=1)
        self.assertEqual(self.sent()[-1].split("/app.example/")[1], "edits/e1")
        self.assertEqual(self.fake.calls[-1][0], "DELETE")
        self.assertNotIn("production", self.fake.tracks)

    def test_watch_states_and_exit_codes(self):
        for state, word, code in (("DRAFT", "uploaded", 0), ("IN_REVIEW", "in review", 2), ("APPROVED_NOT_PUBLISHED", "approved", 0),
                                  ("NOT_APPROVED", "refused", 1), ("PUBLISHED", "released", 0)):
            self.fake.tracks["production"] = [{"name": "1.0", "codes": [7], "state": state, "status": "completed", "notes": []}]
            self.assertIn(word, self.run_("store", "watch", "google", "app.example", "--build", "7", code=code))
        del self.fake.tracks["production"]
        self.assertIn("found on internal instead", self.run_("store", "watch", "google", "app.example", "--build", "7"))
        self.assertEqual(self.sent(), [])

    def test_release_finishes_a_staged_rollout_and_explains_managed_publishing(self):
        args = ("store", "release", "google", "app.example", "--build", "7")
        self.fake.tracks["production"] = [{"name": "1.0", "codes": [7], "state": "APPROVED_NOT_PUBLISHED", "status": "completed", "notes": []}]
        self.assertIn("managed publishing", self.run_(*args, "--yes", code=1))
        self.fake.tracks["production"][0].update(state="PUBLISHED", status="inProgress", share=0.2)
        self.assertEqual(self.run_(*args).count("Nothing was changed"), 1)
        self.assertEqual(self.sent(), [])
        self.run_(*args, "--yes")
        self.assertEqual(self.fake.tracks["production"][0]["status"], "completed")
        self.assertIn("already with everyone", self.run_(*args, "--yes", code=1))

    def test_data_safety_is_checked_then_sent(self):
        file = self.tmp / "safety.csv"
        file.write_text("nothing,useful\n1,2\n")
        self.assertIn("isn't a data safety file", self.run_("store", "data-safety", "app.example", file, "--yes", code=1))
        self.assertEqual(self.fake.calls, [])
        text = "Question ID (machine readable),Response ID (machine readable),Response value,Answer requirement,Human-friendly question label\nPSL_DATA_COLLECTION,,false,REQUIRED,Collects data\n"
        file.write_text(text)
        self.assertIn("1 answers", self.run_("store", "data-safety", "app.example", file))
        self.assertEqual(self.sent(), [])
        self.run_("store", "data-safety", "app.example", file, "--yes")
        self.assertEqual(self.fake.safety, text)


class Plans(Case):
    def plans(self, usd="4.99", **more):
        file = self.tmp / "plans.json"
        png(self.tmp / "review.png", 1320, 2868)
        file.write_text(json.dumps({"locale": "en-US", "group": "Plus", "plans": [
            {"id": "plus_monthly", "period": "P1M", "usd": usd, "name": "Plus, monthly", "description": "5 GB on every device",
             "reviewNote": "See Settings.", "reviewPicture": "review.png", **more},
            {"id": "plus_yearly", "period": "P1Y", "usd": "39.99", "name": "Plus, yearly", "description": "5 GB on every device"}]}))
        return file

    def test_apple_adds_what_is_missing_and_nothing_twice(self):
        file = self.plans()
        out = self.run_("store", "plans", "apple", "app.example", file)
        self.assertIn("create the subscription group Plus", out)
        self.assertEqual(self.sent(), [])
        self.run_("store", "plans", "apple", "app.example", file, "--yes")
        monthly, yearly = self.fake.subs
        self.assertEqual((monthly["productId"], monthly["period"], yearly["period"]), ("plus_monthly", "ONE_MONTH", "ONE_YEAR"))
        self.assertEqual(monthly["prices"], {t: f"pp-{monthly['id']}-{t}-4.99" for t in fake.TERRITORIES})
        self.assertEqual(yearly["prices"], {t: f"pp-{yearly['id']}-{t}-39.99" for t in fake.TERRITORIES})  # found on the second page
        self.assertEqual((monthly["words"], monthly["sold"], monthly["picture"], yearly["picture"]), (["en-US"], True, True, False))
        before = len(self.fake.writes())
        self.assertIn("Nothing to change", self.run_("store", "plans", "apple", "app.example", file, "--yes"))
        self.assertEqual(len(self.fake.writes()), before)

    def test_apple_finishes_prices_left_half_done_and_never_changes_one(self):
        self.subscription("plus_monthly", prices={"USA": "pp-s1-USA-4.99", "CAN": "pp-s1-CAN-4.99"})
        self.subscription("plus_yearly", prices={"USA": "pp-s2-USA-39.99"})
        self.fake.subs[1]["period"] = "ONE_YEAR"
        self.run_("store", "plans", "apple", "app.example", self.plans(), "--yes")
        self.assertEqual(sorted(self.fake.subs[0]["prices"]), sorted(fake.TERRITORIES))
        self.assertTrue(all(p == "POST /v1/subscriptionPrices" for p in self.sent()))
        self.assertEqual(len(self.sent()), 2 + 3)
        before = len(self.fake.writes())
        out = self.run_("store", "plans", "apple", "app.example", self.plans(usd="0.99"), "--yes")
        self.assertIn("sells it for 4.99 USD, the file says 0.99. Prices are never changed", out)
        self.assertEqual(len(self.fake.writes()), before)

    def test_apple_stops_on_a_price_apple_does_not_have(self):
        out = self.run_("store", "plans", "apple", "app.example", self.plans(usd="4.50"), "--yes", code=1)
        self.assertIn("Apple has no 4.50 USD price. Nearest:", out)

    def test_a_wrong_file_stops_before_any_call(self):
        file = self.plans(usd="five", period="monthly", name="x" * 31)
        out = self.run_("store", "plans", "apple", "app.example", file, "--yes", code=1)
        for line in ("usd is a price", "period is one of", "name needs 1 to 30"):
            self.assertIn(line, out)
        self.assertEqual(self.fake.calls, [])

    def test_google_adds_what_is_missing_and_nothing_twice(self):
        file = self.plans()
        self.assertIn("create plus_monthly with the base plan standard", self.run_("store", "plans", "google", "app.example", file))
        self.assertEqual(self.sent(), [])
        self.run_("store", "plans", "google", "app.example", file, "--yes")
        plan = self.fake.play_subs["plus_yearly"]["basePlans"][0]
        self.assertEqual((plan["state"], plan["autoRenewingBasePlanType"]["billingPeriodDuration"]), ("ACTIVE", "P1Y"))
        self.assertEqual(plan["regionalConfigs"][1]["price"], {"currencyCode": "USD", "units": "39", "nanos": 990000000})
        before = len(self.fake.writes())
        self.assertIn("Nothing to change", self.run_("store", "plans", "google", "app.example", file, "--yes"))
        out = self.run_("store", "plans", "google", "app.example", self.plans(usd="0.99"), "--yes")
        self.assertIn("sells it for 4.99 USD, the file says 0.99. Prices are never changed", out)
        self.assertEqual(len(self.fake.writes()), before)
        self.assertIn("without the base plan other", self.run_("store", "plans", "google", "app.example", self.plans(google={"basePlan": "other"}), "--yes", code=1))


class Listing(Case):
    APPLE = ("store-listing", "apple", "app.example")

    def test_everything_is_checked_before_anything_is_sent(self):
        folder = self.listing(google_title="x" * 31, apple_keywords="k" * 101, apple_privacy="http://example.com")
        png(folder / "google/icon.png", 300, 300)
        png(folder / "google/feature.png", 1024, 500, alpha=True)
        png(folder / "apple/iphone/1-list.png", 1000, 2000)
        (folder / "apple/ipad/1-list.png").write_text("not a picture")
        out = self.run_("store-listing", "google", "app.example", folder, "--yes", code=1)
        for line in ("google.title has 31 characters", "icon.png is 300x300", "feature.png has transparency", "Nothing was sent"):
            self.assertIn(line, out)
        out = self.run_(*self.APPLE, folder, "--version", "1.0", "--build", "7", "--yes", code=1)
        for line in ("apple.keywords has 101 characters", "apple.privacy must start with https://", "1-list.png is 1000x2000", "is not a PNG picture"):
            self.assertIn(line, out)
        self.assertEqual(self.fake.calls, [])

    def test_apple_needs_the_version_and_build_named(self):
        folder = self.listing()
        self.assertIn("never taken for you", self.run_(*self.APPLE, folder, "--yes", code=1))
        self.assertIn("Uploaded for 1.0: 7, 8", self.run_(*self.APPLE, folder, "--version", "1.0", "--build", "5", "--yes", code=1))
        self.fake.versions.append({"id": "ver2", "versionString": "1.1", "state": "REJECTED", "build": None})
        self.fake.builds.append({"id": "b9", "version": "9", "marketing": "2.0", "processingState": "VALID", "expired": False})
        self.assertIn("2 versions are open", self.run_(*self.APPLE, folder, "--version", "2.0", "--build", "9", "--yes", code=1))
        self.fake.versions[0]["state"] = "IN_REVIEW"
        self.assertIn("can't be edited now", self.run_(*self.APPLE, folder, "--version", "1.0", "--build", "7", "--yes", code=1))
        self.assertEqual(self.sent(), [])

    def test_apple_shows_then_replaces(self):
        folder = self.listing()
        out = self.run_(*self.APPLE, folder, "--version", "1.0", "--build", "7")
        self.assertIn("attach build 7", out)
        self.assertIn("replace the iphone pictures with 2", out)
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.fake.screens["APP_IPHONE_67"], ["old1", "old2"])
        self.run_(*self.APPLE, folder, "--version", "1.0", "--build", "7", "--yes")
        self.assertEqual(self.fake.versions[0]["build"], "b7")
        self.assertEqual((len(self.fake.screens["APP_IPHONE_67"]), len(self.fake.screens["APP_IPAD_PRO_3GEN_129"])), (2, 1))
        self.assertNotIn("old1", self.fake.screens["APP_IPHONE_67"])
        self.assertEqual(sum(1 for m, p in self.fake.writes() if p.startswith("/upload/apple/")), 3)

    def test_apple_renames_the_one_open_version_or_creates_one(self):
        folder = self.listing()
        self.fake.builds.append({"id": "b9", "version": "9", "marketing": "2.0", "processingState": "VALID", "expired": False})
        self.assertIn("rename version 1.0 to 2.0", self.run_(*self.APPLE, folder, "--version", "2.0", "--build", "9", "--yes"))
        self.assertEqual((self.fake.versions[0]["versionString"], self.fake.versions[0]["build"]), ("2.0", "b9"))
        self.fake.versions[0]["state"] = "READY_FOR_DISTRIBUTION"
        self.fake.builds.append({"id": "b10", "version": "10", "marketing": "3.0", "processingState": "VALID", "expired": False})
        self.assertIn("create version 3.0", self.run_(*self.APPLE, folder, "--version", "3.0", "--build", "10", "--yes"))
        self.assertEqual([v["versionString"] for v in self.fake.versions], ["2.0", "3.0"])

    def test_google_shows_then_replaces(self):
        folder = self.listing()
        self.assertIn("replace phoneScreenshots with 2 pictures", self.run_("store-listing", "google", "app.example", folder))
        self.assertEqual(self.sent(), [])
        self.run_("store-listing", "google", "app.example", folder, "--yes")
        sent = [s.split("/app.example/")[1] for s in self.sent()]
        self.assertEqual(sent[:3], ["edits", "edits/e1/listings/en-US", "edits/e1/details"])
        self.assertEqual(sent.count("edits/e1/listings/en-US/phoneScreenshots"), 3)  # one clearing, two pictures
        self.assertEqual(sent[-1], "edits/e1:commit")


class Shell(Case):
    def test_check_fails_when_a_key_is_missing(self):
        out = self.run_("app-publish", "check", "app.example", code=1)
        self.assertIn("MISSING", out)
        self.assertIn("missing. See README.md", out)
        app = self.keys / "apps/app.example"
        for name in ("upload.jks", "upload-password.txt"):
            (app / name).write_text("x")
        self.assertNotIn("MISSING", self.run_("app-publish", "check", "app.example", "android"))
        self.assertIn("MISSING", self.run_("app-publish", "check", "app.example", "ios", code=1))
        for name in ("apple-distribution.p12", "apple-distribution-password.txt"):
            (self.keys / "shared" / name).write_text("x")
        (app / "apple.mobileprovision").write_text("x")
        self.assertIn("unused", self.run_("app-publish", "check", "app.example"))
        self.run_("app-publish", "check", "app.example", "windows", code=2)

    def test_new_pins_the_workflows_and_pin_moves_them(self):
        repo = self.tmp / "repo"
        repo.mkdir()
        first, second = "a" * 40, "b" * 40
        self.env["APP_PUBLISH_REF"] = first
        self.run_("app-publish", "new", "app.example", "flutter", repo)
        text = (repo / ".github/workflows/store.yml").read_text()
        self.assertEqual(text.count(f".yml@{first}"), 2)
        self.assertEqual(text.count(f"      kit_ref: {first}"), 2)
        self.assertNotIn("@main", text)
        self.run_("app-publish", "pin", repo, second)
        self.run_("app-publish", "pin", repo, second)
        text = (repo / ".github/workflows/store.yml").read_text()
        self.assertEqual((text.count(f".yml@{second}"), text.count(f"      kit_ref: {second}"), text.count(first)), (2, 2, 0))
        self.assertIn("Can't find the commit", self.run_("app-publish", "pin", repo, "main", code=1))
        # A file as Blink Note has it today, with @main and no kit_ref, is pinned the same way.
        old = text.replace(f"@{second}", "@main").replace(f"      kit_ref: {second}\n", "")
        (repo / ".github/workflows/store.yml").write_text(old)
        self.run_("app-publish", "pin", repo, second)
        self.assertEqual((repo / ".github/workflows/store.yml").read_text(), text)

    def test_secrets_prefers_the_upload_key_and_prints_no_key(self):
        script(self.tmp / "bin/gh", 'cat > "$HOME/secret-$3"\n')
        shared = self.keys / "shared"
        self.assertIn("gets the Admin Apple key", self.run_("app-publish", "secrets", "app.example", "owner/repo"))
        self.assertEqual((self.tmp / "secret-APP_STORE_CONNECT_KEY_P8").read_bytes(), APPLE_KEY)
        (shared / "apple-upload-key.p8").write_text("UPLOAD-KEY")
        (shared / "apple-upload-key-id.txt").write_text("UPLOADID\n")
        out = self.run_("app-publish", "secrets", "app.example", "owner/repo")
        self.assertNotIn("Admin", out)
        self.assertNotIn("UPLOAD-KEY", out)
        self.assertEqual((self.tmp / "secret-APP_STORE_CONNECT_KEY_P8").read_text(), "UPLOAD-KEY")
        self.assertEqual((self.tmp / "secret-APP_STORE_CONNECT_KEY_ID").read_text(), "UPLOADID")

    def mac(self, hc):
        script(self.tmp / "bin/ssh", 'for last; do :; done\nHOME="$FAKE_MAC" exec sh -c "$last"\n')
        script(self.tmp / "bin/hc", 'echo "$*" >> "$FAKE_MAC/hc.log"\n' + hc)
        (self.tmp / "mac").mkdir()
        (self.tmp / "prompt.txt").write_text("Open the page.")
        self.env.update(FAKE_MAC=str(self.tmp / "mac"), MAC_CODEX_POLL="0.2")

    def test_mac_codex_returns_the_report_and_sets_a_limit(self):
        self.mac('[ "$1" = run ] && { echo "All done" > "$FAKE_MAC/.cache/app-publish/$5.out"; rm "$FAKE_MAC/.cache/app-publish/$5.txt"; }\n')
        self.assertEqual(self.run_("mac-codex", "job-1", self.tmp / "prompt.txt", "45").strip(), "All done")
        log = (self.tmp / "mac/hc.log").read_text()
        self.assertIn("alarm shift; exec @ARGV or die' 2700 codex exec", log)
        self.assertIn("env DISABLE_AUTO_UPDATE=true", log)

    def test_mac_codex_stops_a_job_that_passes_its_limit(self):
        self.mac("")
        self.env["MAC_CODEX_SECONDS"] = "-29"
        out = self.run_("mac-codex", "job-2", self.tmp / "prompt.txt", "1", code=124)
        self.assertIn("passed its limit of 1 minutes and was stopped", out)
        self.assertIn("kill macbook/job-2", (self.tmp / "mac/hc.log").read_text())
        self.assertFalse((self.tmp / "mac/.cache/app-publish/job-2.txt").exists())

    def test_mac_codex_refuses_odd_names_and_limits(self):
        self.mac("")
        (self.tmp / "prompt.txt").write_text("x")
        self.run_("mac-codex", "a;rm -rf x", self.tmp / "prompt.txt", code=2)
        self.run_("mac-codex", "job", self.tmp / "prompt.txt", "soon", code=2)
        self.run_("mac-codex", "job", self.tmp / "missing.txt", code=2)
        self.assertFalse((self.tmp / "mac/hc.log").exists())


class Ready(Case):
    def setUp(self):
        super().setUp()
        shared, app = self.keys / "shared", self.keys / "apps/app.example"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", self.tmp / "k.pem", "-out", self.tmp / "c.pem",
                        "-days", "365", "-subj", "/CN=test"], check=True, capture_output=True)
        (shared / "apple-distribution-password.txt").write_text("pw")
        subprocess.run(["openssl", "pkcs12", "-export", "-inkey", self.tmp / "k.pem", "-in", self.tmp / "c.pem", "-out", shared / "apple-distribution.p12",
                        "-passout", "pass:pw"], check=True, capture_output=True)
        serial = subprocess.run(["openssl", "x509", "-noout", "-serial", "-in", self.tmp / "c.pem"], check=True, capture_output=True, text=True).stdout
        self.fake.serial = serial.strip().split("=")[1]
        (app / "rc-secret-v2.txt").write_text("rc-token")
        (app / "polar-production.txt").write_text("polar-token")
        servers = {name: {"url": f"{self.fake.url}/mcp/{name}", "headers": {"Authorization": "Bearer mcp-token"}} for name in ("crabox", "harbor", "postslop")}
        (self.tmp / "mcp.json").write_text(json.dumps({"mcpServers": servers}))
        usage = json.dumps({"usageItems": [{"product": "actions", "sku": "Actions macOS 3-core", "unitType": "Minutes", "quantity": 30, "netAmount": 0},
                                           {"product": "actions", "sku": "Actions Linux", "unitType": "Minutes", "quantity": 100, "netAmount": 0}]})
        script(self.tmp / "bin/gh", f"""case "$*" in
  "api user -q .login") echo tester ;;
  "api user -i --silent") echo "X-Oauth-Scopes: repo, workflow" ;;
  "api users/acme -q .type") echo Organization ;;
  "api orgs/acme -q .plan.name") echo free ;;
  *billing/usage*) echo '{usage}' ;;
  *) exit 1 ;;
esac
""")
        script(self.tmp / "bin/ssh", 'case "$*" in\n  *codex*) echo /usr/local/bin/codex; echo "$FAKE_LOCKED" ;;\n'
                                     '  *) echo "/dev/sda1 100 8 92 8% /"; echo "0.10 0.20 0.30 1/100 5" ;;\nesac\n')
        script(self.tmp / "bin/hc", 'echo \'{"machines":[{"name":"macbook"}]}\'\n')
        self.env.update(CLOUDFLARE_API_TOKEN="cf-token", CLOUDFLARE_ACCOUNT_ID="acc", APP_PUBLISH_CLOUDFLARE_URL=self.fake.url + "/cloudflare",
                        APP_PUBLISH_REVENUECAT_URL=self.fake.url + "/revenuecat", APP_PUBLISH_POLAR_URL=self.fake.url + "/polar",
                        APP_PUBLISH_MCP=str(self.tmp / "mcp.json"), FAKE_LOCKED="0")

    def test_everything_ready(self):
        out = self.run_("app-publish", "ready", "acme")
        states = {line.split(":")[0][8:]: line[:8].strip() for line in out.splitlines() if line[:8].strip() in ("ready", "blocked", "unknown")}
        self.assertEqual({name for name, state in states.items() if state != "ready"}, {"Apple paid agreement", "Apple keys for repositories"})
        self.assertEqual(len(states), 16)
        self.assertIn("about 1600 of 2000 minutes left", out)
        self.assertIn("Nothing is blocked", out)
        self.assertEqual([call for call in self.sent() if "/mcp/" not in call], [])  # MCP reads are POST by design
        for secret in ("rc-token", "polar-token", "cf-token", "mcp-token"):
            self.assertNotIn(secret, out)

    def test_a_blocked_account_fails_the_run_and_names_the_next_step(self):
        self.fake.services["revenuecat"] = 401
        (self.keys / "shared/play.json").unlink()
        self.env.update(FAKE_LOCKED="1", CLOUDFLARE_API_TOKEN="")
        out = self.run_("app-publish", "ready", code=1)
        for line in ("blocked RevenueCat", "blocked Google Play", "blocked Cloudflare", "unknown MacBook", "unknown GitHub minutes", "next: ", "3 blocked."):
            self.assertIn(line, out)


if __name__ == "__main__":
    unittest.main()

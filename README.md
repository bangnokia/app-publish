# App publishing

One place to sign and publish every app. Each app keeps a short `store.yml` that says how to build it. The shared workflows here sign the result and upload it to Google Play or TestFlight. The commands here check the shared accounts, send store texts and plans, submit a build for review, watch it and release it. Works with MyGo, Flutter, Capacitor and anything else that makes an `.aab` or `.ipa`.

## Is everything ready?

```sh
./app-publish ready blinknoteapp     # name the GitHub owners whose build minutes matter
```

It tests each shared account and tool for real, in a few seconds, and prints `ready`, `blocked` or `unknown` with the next step: Apple API, agreements and signing, Google Play, Cloudflare, RevenueCat, Polar, GitHub and build minutes, the server, mail, the MacBook, Harbor and Postslop. It only reads. It exits 1 when something is blocked.

`unknown` means it can't be read from here. Apple's Paid Apps Agreement, tax and bank, and Google's payments profile, are like that: look in the browser before selling.

## Prepare once, for all apps

Save these in `~/.config/app-publish/shared/`. Never put them in Git or a chat.

| File | What it is | Where to get it |
| --- | --- | --- |
| `play.json` | Google service account key | Google Cloud: enable the Google Play Android Developer API, create a service account, download its JSON key. Play Console → Users and permissions: invite its email with **account** permissions to release to testing and production and manage store presence, so new apps are covered |
| `apple-key.p8` | App Store Connect team API key, Admin role | App Store Connect → Users and Access → Integrations. Downloads once |
| `apple-key-id.txt` | Its Key ID | Same page |
| `apple-issuer.txt` | Issuer ID | Same page |
| `apple-upload-key.p8`, `apple-upload-key-id.txt` | A second team key, Developer role. See [Safer keys](#safer-keys) | Same page |
| `apple-distribution.p12` | Apple Distribution certificate with its private key | Apple Developer → Certificates. One serves every app of the team |
| `apple-distribution-password.txt` | Password of the `.p12` | Chosen when exporting it |

This is per developer account. Apps in another Google or Apple account need their own folder: set `APP_PUBLISH_KEYS`.

`ready` also uses what is already on this computer: `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID`, `gh`, `ssh oracle`, `hc`, the crabox, Harbor and Postslop servers in Claude's settings, and per app `apps/<app-id>/rc-secret-v2.txt` and `polar-production.txt`.

## Create for every app

| What | Who |
| --- | --- |
| Permanent app ID, such as `app.blinknote` | You choose |
| App page in Play Console and in App Store Connect | You, by hand |
| First Android upload | You, by hand. Google may refuse the first one from a key |
| Content rating and privacy forms | You submit |
| Data safety | `app-publish data-safety` |
| Store texts, screenshots, privacy policy | Written per app |
| Subscriptions and prices | `app-publish plans` |
| Android upload key | `app-publish new` makes it |
| Apple App Store profile, `apps/<app-id>/apple.mobileprovision` | `apple-profile` makes it and registers the app ID |
| `build.env`, only if the app needs build settings | `KEY=value` lines |

## Add an app

```sh
./app-publish new app.example flutter ~/Code/example   # writes store.yml, pinned to a commit, and the upload key
./apple-profile app.example "Example"                  # registers the app ID and saves its Apple profile
./app-publish check app.example                        # exits 1 when a key is missing. Add android or ios to check one
./app-publish secrets app.example owner/example        # copies the keys to that GitHub repository
```

Check the build commands in the new `.github/workflows/store.yml`. The version must go up before every upload. For Flutter and Capacitor on iPhone, add an `ExportOptions.plist` that names the profile.

## Publish

Every command below shows what it would change and changes nothing until you add `--yes`. Without `--yes` only read requests are sent. Running one twice is safe.

**1. Upload.** In the app's GitHub repository: **Actions → Publish to stores → Run workflow**. First Android release: choose track `none`, download `signed-aab` and upload it in Play Console. After that choose `internal`, `alpha`, `beta` or `production`. Once Google has approved the app, change `status: draft` to `completed` in its `store.yml`. iPhone builds go to TestFlight.

**2. Texts and pictures.**

```sh
./store-listing google app.example store/
./store-listing apple app.example store/ --version 1.2.0 --build 14
```

The folder has `listing.json`, `google/*.png` with `feature.png` and `icon.png`, `apple/iphone/*.png` and `apple/ipad/*.png`. Every text length and every picture's size is checked before anything is sent. Apple gets exactly the version and build you name: when it finds none or two, it stops. Nothing is submitted.

**3. Plans.** One `plans.json` for both stores:

```json
{
  "locale": "en-US",
  "group": "Example Plus",
  "plans": [
    { "id": "plus_monthly", "period": "P1M", "usd": "4.99", "name": "Plus, monthly", "description": "5 GB on every device",
      "reviewNote": "Settings, Account.", "reviewPicture": "review/monthly.png",
      "google": { "description": "5 GB on every device. Billed every month." } }
  ]
}
```

```sh
./app-publish plans apple app.example plans.json
./app-publish plans google app.example plans.json
```

It adds what is missing: the group, each plan, its name, the USD price with the store's matching price in every other country, and on Apple its review picture. **It never changes a price.** When the store's price differs from the file, it says so and leaves it. `period` is `P1W`, `P1M`, `P2M`, `P3M`, `P6M` or `P1Y`. On Google the plan is a subscription with one base plan, `standard`. Fields inside `apple` or `google` replace the shared ones for that store.

**4. Data safety, Google.** Export the form from Play Console → App content → Data safety, edit the file, then:

```sh
./app-publish data-safety app.example data-safety.csv
```

**5. Submit, watch, release.** Name the build you tested: version and build number on Apple, version code on Google.

```sh
./app-publish submit apple app.example --version 1.2.0 --build 14 --subscriptions plus_monthly,plus_yearly
./app-publish watch apple app.example --version 1.2.0 --build 14
./app-publish release apple app.example --version 1.2.0 --build 14

./app-publish submit google app.example --build 120 --track production    # --rollout 0.2 for a share of users
./app-publish watch google app.example --build 120
./app-publish release google app.example --build 120                      # ends a staged rollout
```

`watch` prints one of: uploaded, in review, approved, refused, released, and the next step. It exits 0, or 1 when refused, or 2 while in review. `--wait 60` keeps looking for up to an hour.

Good to know:

- Apple reviews new subscriptions together with an app version. `submit` stops when the app has some that were never reviewed, until you name them or say `--subscriptions none`.
- Neither store's API tells why a build was refused. `watch` says where to read it.
- With managed publishing on, Google holds an approved release until someone presses Publish in Play Console. The API can't do that.
- Google never interrupts a review for you: when another change is in review, saving fails and nothing changes.
- A first release to a Google app that was never reviewed has to be sent from Play Console.

## Safer keys

**Pin the workflows.** A new `store.yml` calls the shared workflows at one commit, and tells them to fetch this tool at the same commit (`kit_ref`). To move an app to a newer commit, or to pin an older `store.yml` that still says `@main`:

```sh
./app-publish pin ~/Code/example       # then commit the change in that repository
```

**Keep the Admin key at home.** Uploading a build needs only the Developer role. The owner does this once:

1. App Store Connect → Users and Access → Integrations → Team Keys → add a key with access **Developer**. Download it.
2. Save it as `shared/apple-upload-key.p8` and its Key ID as `shared/apple-upload-key-id.txt`.
3. Run `./app-publish secrets <app-id> <owner/repo>` again for each app. It now sends this key. Repositories that set their secrets by hand replace `APP_STORE_CONNECT_KEY_P8` and `APP_STORE_CONNECT_KEY_ID`.
4. Upload one build. If Apple refuses the Developer key, make the key App Manager instead. Not tried yet.
5. Then revoke the Admin key, which has been in repositories, and make a new one that stays on this computer.

Apple can't limit a team key to one app, so the upload key still reaches every app of the team, with fewer rights.

**Build without keys.** On Android the app's code builds in a job that is given no key, and a second job signs. On iPhone the same happens when `store.yml` names an unsigned build instead of an `.ipa`:

```yaml
      unsigned: build/App.xcarchive     # in place of "ipa". An .xcarchive, .app or .ipa built with CODE_SIGNING_ALLOWED=NO
```

The signing job gives the app what its profile allows. Apps with extensions, a watch app or associated domains keep signing in their build for now. Checked with a test certificate; not yet with a real upload.

**MacBook jobs end.** `./mac-codex <name> <prompt file> [minutes]` stops the job after 30 minutes, or the minutes you give, and exits 124.

## Tests

```sh
python3 -m unittest discover tests
```

The commands run against a fake of both stores, and each request they send is compared with Apple's and Google's own API descriptions, downloaded on first use. Pull requests also run both shared workflows with made-up keys, up to the upload.

## Notes

- Apps call these workflows from GitHub, so this repository must be there. Repositories of other owners can only use it if it is public. It holds no keys.
- Needs Python 3 with `cryptography`, `openssl`, `keytool`, `gh` and `ssh`.
- Back up `~/.config/app-publish`.

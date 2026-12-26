# App publishing

One place to sign and publish every app. Each app keeps a short `store.yml` that says how to build it. The shared workflows here sign the result and upload it to Google Play or TestFlight. Works with MyGo, Flutter, Capacitor and anything else that makes an `.aab` or `.ipa`.

## Prepare once, for all apps

Save these in `~/.config/app-publish/shared/`. Never put them in Git or a chat.

| File | What it is | Where to get it |
| --- | --- | --- |
| `play.json` | Google service account key | Google Cloud: enable the Google Play Android Developer API, create a service account, download its JSON key. Play Console → Users and permissions: invite its email with **account** permissions to release to testing and production and manage store presence, so new apps are covered |
| `apple-key.p8` | App Store Connect team API key, Admin role | App Store Connect → Users and Access → Integrations. Downloads once |
| `apple-key-id.txt` | Its Key ID | Same page |
| `apple-issuer.txt` | Issuer ID | Same page |
| `apple-distribution.p12` | Apple Distribution certificate with its private key | Apple Developer → Certificates. One serves every app of the team |
| `apple-distribution-password.txt` | Password of the `.p12` | Chosen when exporting it |

This is per developer account. Apps in another Google or Apple account need their own folder: set `APP_PUBLISH_KEYS`.

## Create for every app

| What | Who |
| --- | --- |
| Permanent app ID, such as `app.blinknote` | You choose |
| App page in Play Console and in App Store Connect | You, by hand |
| First Android upload | You, by hand. Google may refuse the first one from a key |
| Data safety, content rating and privacy forms | You submit |
| Store texts, screenshots, privacy policy | Written per app |
| Android upload key | `app-publish new` makes it |
| Apple App Store profile, `apps/<app-id>/apple.mobileprovision` | `apple-profile` makes it and registers the app ID |
| `build.env`, only if the app needs build settings | `KEY=value` lines |

## Add an app

```sh
./app-publish new app.example flutter ~/Code/example   # writes store.yml and the upload key
./apple-profile app.example "Example"                  # registers the app ID and saves its Apple profile
./app-publish check app.example                        # shows which keys are missing
./app-publish secrets app.example owner/example        # copies the keys to that GitHub repository
```

Check the build commands in the new `.github/workflows/store.yml`. The version must go up before every upload. For Flutter and Capacitor on iPhone, add an `ExportOptions.plist` that names the profile.

## Publish

In the app's GitHub repository: **Actions → Publish to stores → Run workflow**.

1. First Android release: choose track `none`, download `signed-aab` and upload it in Play Console.
2. After that choose `internal`, `alpha`, `beta` or `production`.
3. Once Google has approved the app, change `status: draft` to `completed` in its `store.yml`.
4. iPhone builds go to TestFlight. Submit them for review in App Store Connect.

Store texts and pictures: `./store-listing google|apple <app-id> <store folder>`. See the script for the folder layout.

## Notes

- Apps call these workflows from GitHub, so this repository must be there. Repositories of other owners can only use it if it is public. It holds no keys.
- Android app code builds in a job that has no signing or store keys.
- Back up `~/.config/app-publish`.

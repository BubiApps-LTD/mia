# Saffron Ladder

A fictional recipe app: the demo repository of MIA's demo data. It is not a real product, and it is
not meant to be built or published.

## Run it locally

1. `npm install`
2. Copy `.env.example` to `.env` and fill in the RevenueCat public SDK keys of a test project.
3. `npx expo start`

## Release checklist

1. Bump `expo.version`, `ios.buildNumber` and `android.versionCode` in `app.json`.
2. Bump `version` in `package.json` and add the release to `CHANGELOG.md`.
3. Commit as `release: <version>` and build with EAS.

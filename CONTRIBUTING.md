# Contributing

Start with a [small example in an issue](https://github.com/DWJCW/ReviewHub/issues). Link your pull request to it and explain what changes for readers. Keep sample files synthetic. Read [SECURITY.md](SECURITY.md) before working on authentication, uploads, model calls or client packaging.

Run from the repository root with Python 3.12+ and Node 22+.

```sh
python3 -B -m unittest discover
node --check reviewhub/static/app.js
node --check reviewhub/bridge.js
```

For the browser suite, install Playwright Core separately. Use a local Chromium executable and optional FFmpeg for conversion. This test uses a throwaway library and a simulated microphone.

```sh
NODE_PATH=/path/to/node_modules CHROME=/path/to/chromium TEST_CONVERT=1 node tests/browser.cjs
```

Changes go through a pull request. The maintainer reviews the exact commit, checks CI and browser results, then merges. Deployment is a separate operator action. Back up SQLite online, stage the merged code, test with a disposable database and switch over only after the tests pass. Check the private URL and installed client, then keep the prior code and database available for recovery. Never execute a contributor branch on a production server.

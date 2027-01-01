# Changelog

## [1.1.0](https://github.com/Upellift99/mailcow-alias-generator/compare/v1.0.11...v1.1.0) (2027-01-01)


### Features

* optional second redirect address ([#54](https://github.com/Upellift99/mailcow-alias-generator/issues/54)) ([0076af9](https://github.com/Upellift99/mailcow-alias-generator/commit/0076af9e0366dbde988e5fd11bbe2a4034914df5))


### Bug Fixes

* enforce login on the server ([#52](https://github.com/Upellift99/mailcow-alias-generator/issues/52)) ([bb05061](https://github.com/Upellift99/mailcow-alias-generator/commit/bb05061109e2a024831c4b2b3caedda969a7033d))

## [1.0.11](https://github.com/Upellift99/mailcow-alias-generator/compare/v1.0.10...v1.0.11) (2026-12-29)


### Bug Fixes

* update altcha requirement from &lt;3.0.0,&gt;=2.5.0 to &gt;=2.6.0,&lt;3.0.0 ([#50](https://github.com/Upellift99/mailcow-alias-generator/issues/50)) ([59cb647](https://github.com/Upellift99/mailcow-alias-generator/commit/59cb647d8ea49d56675ae1955532dbdb770354fd))

## [1.0.10](https://github.com/Upellift99/mailcow-alias-generator/compare/v1.0.9...v1.0.10) (2026-11-28)


### Bug Fixes

* bump gunicorn from 26.2.0 to 27.0.1 ([#45](https://github.com/Upellift99/mailcow-alias-generator/issues/45)) ([8530a93](https://github.com/Upellift99/mailcow-alias-generator/commit/8530a9368e31968f9ee8ed833020669b754b97f5))
* bump python from 3.14-slim to 3.15-slim ([#43](https://github.com/Upellift99/mailcow-alias-generator/issues/43)) ([f723654](https://github.com/Upellift99/mailcow-alias-generator/commit/f7236546ae3062c6b2272e5966ae7b4e2129ddf7))
* update altcha requirement from &lt;3.0.0,&gt;=2.3.0 to &gt;=2.5.0,&lt;3.0.0 ([#47](https://github.com/Upellift99/mailcow-alias-generator/issues/47)) ([aad9cb1](https://github.com/Upellift99/mailcow-alias-generator/commit/aad9cb164374c917e3a55024abdeb7130f79de00))

A maintenance release: three dependency bumps, **none of them a security fix
for this project**. Nothing needs configuring, and there is no reason to update
outside your usual schedule.

**altcha 2.5.0 is a security release upstream, but it exposes nothing here.**
It closes a second way around the v1 salt check: a client could send the tail of
the signed salt inside a string `number`, hiding signed `params` from the
verifier, and in some setups get an expired challenge accepted. This project
does go through the v1 verifier — it is the path `/api/auth` takes with the
built-in captcha — but upstream names two preconditions, and neither holds:
the challenge has to carry custom `params`, or a `salt` that already contains a
query string. The challenges created here carry `expires` and nothing else, and
upstream states that case is not affected. So unlike 1.0.9, this is a floor
bump for hygiene, raised so a rebuilt image cannot fall back to an older
altcha. The one behaviour change — a `number` that is not an integer is now
rejected — does not touch the bundled widget, which sends its solution as an integer.
As before, no alert announced any of this: the fix is described in altcha's
release notes only.

**gunicorn 27 is a major version with one breaking change**, and it is unlikely
to reach you: a request whose `Transfer-Encoding` does not end in `chunked`
(`gzip` or `identity` alone) is now answered with 400 instead of being read
until the connection closes. Browsers and the usual reverse proxies never send
that. The rest of 27.0.x tightens request parsing along the same lines
(malformed `Content-Length`, whitespace before a header colon, control
characters in the path) and fixes ASGI and `gthread` behaviour this project
does not use — the image runs the default sync workers. If a client in front of
the app suddenly gets 400s after the update, that is where to look.

**The image now runs on Python 3.15** instead of 3.14. The application code is
unchanged and the test suite passes on 3.15 with the three bumps combined. Note
that CI still runs the tests on Python 3.11 and only boots the 3.15 image for a
smoke test, so the 3.15 test run was done by hand for this release. Running
from source is unaffected: Python 3.9+ still works.

If you deploy `ghcr.io/upellift99/mailcow-alias-generator:latest`, that tag is
rebuilt on every push to `main` and already carries these changes; this release
adds the `1.0.10` and `1.0` tags to the same content.

## [1.0.9](https://github.com/Upellift99/mailcow-alias-generator/compare/v1.0.8...v1.0.9) (2026-10-10)


### Bug Fixes

* update altcha requirement from &lt;3.0.0,&gt;=2.1.0 to &gt;=2.3.0,&lt;3.0.0 ([#40](https://github.com/Upellift99/mailcow-alias-generator/issues/40)) ([cf5d508](https://github.com/Upellift99/mailcow-alias-generator/commit/cf5d50837c5bd3cb58bb9f6b539f25c4499c3caa))

This one **is** a security fix, for one configuration: the built-in captcha
(`altcha_enabled: true` with `altcha_provider: "local"`). Deployments that leave
the captcha off, or delegate it to GateCHA, never run the affected code and can
take this release at their usual pace.

The requirement was already a range, so what changes is the floor — and the
floor is what matters. The 1.0.8 image was built on 2026-08-29, when altcha
2.1.0 was the newest release, and 2.1.0 is the last version affected by
[GHSA-6wgr-g55c-ch37](https://github.com/altcha-org/altcha-lib-py/security/advisories/GHSA-6wgr-g55c-ch37)
(medium). The v1 verifier read a challenge's `expires` with one parser and
re-checked its signature with another, and the two disagreed on a salt carrying
`expires` twice: a far-future value first satisfied the expiry check, the
original value last still matched the signature. A solved challenge could then
be replayed long after its one-hour lifetime. The widget bundled here speaks the
v1 protocol, so this is exactly the path `/api/auth` goes through. It was fixed
in altcha 2.2.0; rebuilding with a `>=2.3.0` floor guarantees the image carries
it.

**What it exposes is bounded.** The captcha only fronts the login form, and it
is not what protects the password: the endpoint keeps its own rate limit (10
attempts a minute, 50 an hour) and the constant-time password check, neither of
which the bug touches. What an attacker gains is skipping the proof-of-work on
each attempt by reusing one old solution. Nothing is bypassed beyond the captcha
itself, no data is reachable, and there is no sign to look for in the logs — a
replayed solution is logged like any valid one. Update at the next convenient
pull rather than as an emergency.

No alert announced this. The advisory is published on the altcha repository but
has not reached the GitHub advisory database for the `pip` package, so
Dependabot raised an ordinary version bump, with release notes that only mention
the v2 API.

The rest of altcha 2.2.0–2.3.0 does not apply: it aligns the v2 API with the
JavaScript library and hardens v2 verification against malformed payloads, and
this project calls only the v1 helpers. Nothing needs configuring, the
`altcha_hmac_key` is unchanged, and challenges issued just before the upgrade
still verify afterwards.

## [1.0.8](https://github.com/Upellift99/mailcow-alias-generator/compare/v1.0.7...v1.0.8) (2026-08-29)


### Documentation

* refresh the screenshot for the lowercase header ([#38](https://github.com/Upellift99/mailcow-alias-generator/issues/38)) ([b95114c](https://github.com/Upellift99/mailcow-alias-generator/commit/b95114cff272e312cbbd21a1888ef8e4668c4b23))

## [1.0.7](https://github.com/Upellift99/mailcow-alias-generator/compare/v1.0.6...v1.0.7) (2026-08-29)


### Bug Fixes

* write mailcow in lowercase, as the trademark requires ([#36](https://github.com/Upellift99/mailcow-alias-generator/issues/36)) ([85bc807](https://github.com/Upellift99/mailcow-alias-generator/commit/85bc80728e43f341e781a2c6c3121b4c2f8d1712))

`mailcow` is a registered trademark and is always written in lowercase. The
project wrote "Mailcow" in 43 places — the README, the interface, the startup
banners and the code comments. This release corrects all of them.

**Nothing behaves differently.** The only strings a user sees are the page
titles, the header shown in the interface, the startup banner, and one error
message — *Unable to connect to mailcow server* — which the README's
troubleshooting table quotes verbatim, so both moved together. No identifier,
JSON key, URL or configuration name changed: `mailcow_url` was already
lowercase. Existing `config.json` files, API keys and deployments are
unaffected, and upgrading needs nothing beyond the usual pull.

The display name keeps its Title Case tail — **mailcow Alias Generator** —
matching how the mailcow documentation registers third-party tools itself. This
is the groundwork for submitting the project to their community-managed
"third party apps" section, where the lowercase spelling is checked on review.

## [1.0.6](https://github.com/Upellift99/mailcow-alias-generator/compare/v1.0.5...v1.0.6) (2026-08-29)


### Bug Fixes

* bump gunicorn from 26.1.0 to 26.2.0 ([#34](https://github.com/Upellift99/mailcow-alias-generator/issues/34)) ([f1abe68](https://github.com/Upellift99/mailcow-alias-generator/commit/f1abe684defcdcc1baf8046f6ef6b8a15a5f6d90))

Gunicorn 26.2.0 headlines a security fix, and it **does not apply to this image**.
The advisory is the `HTTP2Request` header-policy bypass: over HTTP/2, headers were
built straight from the stream, so an untrusted client could forge `HTTP_*` environ
entries, set `SCRIPT_NAME` and choose `wsgi.url_scheme`. Reaching it requires
serving HTTP/2, and this container cannot: `h2` ships only under gunicorn's
`http2` extra, `requirements.txt` pins the bare package, and cleartext HTTP/2 is
off by default and implemented only for the gthread, gevent and asgi workers —
`docker-start.sh` runs plain sync workers. The `fast` extra's `gunicorn_h1c` fix
is out of reach for the same reason. No urgent redeploy is warranted.

For an HTTP/1 sync deployment the rest of the release is a refactor with no
behaviour change. The parts of `gunicorn/http/` that this image does execute were
reorganised so both protocols share one `HeaderPolicy` mixin — the underscore and
`header_map` rules, duplicate `Host`, control characters in values and the
`forwarded_allow_ips` trust gate now live in a single place rather than being
enforced on HTTP/1 only. Those rules already applied here; what changed is that
HTTP/2 can no longer skip them. Response writing gained an override point so the
HTTP/2 framer can subclass it, which leaves the HTTP/1 write path as it was.

The new `http2_cleartext` setting defaults to `off`, so nothing needs configuring
and nothing new needs watching.

## [1.0.5](https://github.com/Upellift99/mailcow-alias-generator/compare/v1.0.4...v1.0.5) (2026-08-22)


### Bug Fixes

* bump gunicorn from 26.0.0 to 26.1.0 ([#31](https://github.com/Upellift99/mailcow-alias-generator/issues/31)) ([5c4c36a](https://github.com/Upellift99/mailcow-alias-generator/commit/5c4c36af136123234309b5406822b51264bf99d0))

Gunicorn 26.1.0 is a routine upstream patch, **not a security fix for this image**.
The "Security" heading in its release notes raises the version floors of gunicorn's
*optional* extras — tornado, h2, setuptools, pymdown-extensions, httpx — and none of
them are installed here: the container runs plain sync workers (`gunicorn --workers 2`),
so nothing in that section is reachable. No urgent redeploy is warranted.

The one upstream change that does reach this deployment is WSGI body framing on
HEAD and 1xx/204/304 responses: `Content-Length` is now stripped per RFC 9110 §6.4.2
and body bytes are dropped instead of being written. The app returns JSON on normal
paths, so this only affects the health-check and preflight edges. Gunicorn also drops
`packaging` as a runtime dependency, leaving one fewer package in the image.

Upgrading needs no configuration change and nothing new to watch.

## [1.0.4](https://github.com/Upellift99/mailcow-alias-generator/compare/v1.0.3...v1.0.4) (2026-08-01)


### Bug Fixes

* update altcha requirement from &lt;3.0.0,&gt;=2.0.2 to &gt;=2.1.0,&lt;3.0.0 ([#29](https://github.com/Upellift99/mailcow-alias-generator/issues/29)) ([24420cb](https://github.com/Upellift99/mailcow-alias-generator/commit/24420cb32e9c499f20bca1043ad7066d09823c5c))

## [1.0.3](https://github.com/Upellift99/mailcow-alias-generator/compare/v1.0.2...v1.0.3) (2026-07-25)


### Bug Fixes

* **ci:** retry the Docker Hub pulls in both workflows ([#27](https://github.com/Upellift99/mailcow-alias-generator/issues/27)) ([62271a1](https://github.com/Upellift99/mailcow-alias-generator/commit/62271a1c9c6c59acf6234f74c88ebf706bcc1b30))

## [1.0.2](https://github.com/Upellift99/mailcow-alias-generator/compare/v1.0.1...v1.0.2) (2026-07-25)


### Bug Fixes

* **ci:** publish the image on release again ([#25](https://github.com/Upellift99/mailcow-alias-generator/issues/25)) ([70340d4](https://github.com/Upellift99/mailcow-alias-generator/commit/70340d41a37f8a5a7765adc6685b18864c12de66))

## [1.0.1](https://github.com/Upellift99/mailcow-alias-generator/compare/v1.0.0...v1.0.1) (2026-07-25)


### Refactoring

* derive the test solve bound from ALTCHA_MAX_NUMBER ([#22](https://github.com/Upellift99/mailcow-alias-generator/issues/22)) ([efeac3c](https://github.com/Upellift99/mailcow-alias-generator/commit/efeac3cdd995800e4a96c975d9e7646c9d7f8328))


### Documentation

* add draft page for mailcow third-party docs submission ([7e5829d](https://github.com/Upellift99/mailcow-alias-generator/commit/7e5829d4f4cdf1509a4e602f6546ac1fc96875de))
* simplify Docker quick start (no repo clone needed) ([4ba4e99](https://github.com/Upellift99/mailcow-alias-generator/commit/4ba4e99239f92f0123d9041912444cfa8a68bc66))
* streamline the README ([5e4df2a](https://github.com/Upellift99/mailcow-alias-generator/commit/5e4df2a6f5169eaa8e932e18867dbb5c84ece72e))


### Build System

* **deps-dev:** bump pytest from 9.0.3 to 9.1.1 ([#16](https://github.com/Upellift99/mailcow-alias-generator/issues/16)) ([438e064](https://github.com/Upellift99/mailcow-alias-generator/commit/438e064da83d863881a413cf8e41ef285d8b0154))
* **deps:** bump actions/checkout from 6 to 7 ([#14](https://github.com/Upellift99/mailcow-alias-generator/issues/14)) ([177e5c9](https://github.com/Upellift99/mailcow-alias-generator/commit/177e5c9566f9b5ec39aa6d1628faff9acf95b8fa))
* **deps:** bump actions/setup-python from 6 to 7 ([#19](https://github.com/Upellift99/mailcow-alias-generator/issues/19)) ([51ee8ea](https://github.com/Upellift99/mailcow-alias-generator/commit/51ee8eab7f88bf3ba64f048a22c043126f0e5085))
* **deps:** bump flask-limiter from 3.8.0 to 4.1.1 ([#15](https://github.com/Upellift99/mailcow-alias-generator/issues/15)) ([40da996](https://github.com/Upellift99/mailcow-alias-generator/commit/40da996e35f049278b93be3bcd1538a0c5fd8283))
* **deps:** migrate to altcha 2.x ([#20](https://github.com/Upellift99/mailcow-alias-generator/issues/20)) ([431d80d](https://github.com/Upellift99/mailcow-alias-generator/commit/431d80da2b6d49fa07e99f8f3c75ddaf3938251c)), closes [#18](https://github.com/Upellift99/mailcow-alias-generator/issues/18)

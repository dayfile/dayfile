# Roadmap

Build in order. Each milestone ends with passing tests and an updated `docs/SPEC.md`.

## Status

| Milestone | State |
|---|---|
| M0 to M7 | Built, tested, and documented in the spec. |
| M21 | Chart image in the web Log: `payload.chart_svg` drawn as a sandboxed image. Built. |
| M20 | Client and server installs: `pip install dayfile` is a client with no dependencies; `server`, `web` and `mcp` extras; `list`, `show`, `serve` and `web` commands. Released as 0.3.0. |
| M19 | Suggestions from any model: MCP tools `dayfile_new_events` and `dayfile_suggest`, and `dayfile suggest`, a runner for any OpenAI-style chat endpoint (hosted or local). Built, and tried with LFM3-1.7B on a Jetson Orin Nano against a throwaway log (2026-12-02): about 5 seconds a post, but it suggests something for every post. |
| M18 | Installable web app (PWA): manifest, a service worker that caches only the public shell, and an Android share target that opens the post form filled in. Built, and tried on an Android phone in Chrome over a tailnet. |
| M17 | Named feeds and public feeds: saved filters at `/f/<name>`, per-feed private or public visibility, anonymous reads of public feeds limited to events labeled `public`, `dayfile feed`, admin API routes. Built. |
| M16 | Accounts for the web app (design only, see `docs/design/m16-accounts.md`): sign-in with GitHub OAuth, invite codes, an admin API in `dayfile`, a dashboard to create and revoke tokens and see usage, export and delete. Slices 16a to 16f; 16a (accounts store, invites, operator CLI), 16b (admin API) 16c (GitHub sign-in, sessions, invite signup) and 16d (dashboard: log name, tokens, feeds) are built. Billing is out of scope. |
| M15 | Web app at `dayfile.app` (`dayfile.web`): landing, docs, draft terms and privacy, and a read-only log viewer that signs in with a read token. A separate container with no access to tenant files; it reads through the public API. |
| M14 | Abuse limits: per-token read rate limit and cap on held streams and long-polls (expiring leases). |
| M13 | Deployment profiles: `deploy/selfhost` and `deploy/cloud` (wildcard-style tenant TLS, Litestream, tenant backups), `docs/CLOUD.md`. Nothing deployed. |
| M12 | Tenancy seam: one database per tenant by subdomain, suspension, quotas, per-tenant write limit, body-size limit, `dayfile tenant`. |
| M11 | Native JSON API: `GET /events`, `GET /events/{id}`, long-poll, SSE stream; conditional-GET fix. |
| M10 | Operations: `/healthz`, `dayfile backup`, Docker and Caddy deployment, AGPL-3.0 licensing. |
| M9e | Atom cursors and a per-token write rate limit. |
| M9d | Reversible lifecycle: retracting a completion re-opens its target; cycles resolved by earliest event (open question 7 closed). |
| M9c | IMAP IDLE and a persisted UID cursor for email-in. Email-in was removed in 0.3.1. |
| M9b | Release cursor: seq followers no longer miss time-released events (spec §3 Query, open question 6 closed). |
| M9a | Write credentials for `POST /events` (see spec §5). |
| M8 | Partly built: CloudEvents import and export, and the `WWW-Authenticate: Feed` challenge with a `rel="authorization"` link. |

Not built in M8, and why:
- **Biscuit or macaroon tokens.** Needs a new dependency; CLAUDE.md requires asking first.
- **WebSub-style hub.** Needs outbound delivery with retries and subscriber verification; a design of its own.
- **Encrypted items and a hash chain.** Blocked on spec open questions 2 and 4.

## M0: Skeleton

- `pyproject.toml` (uv), package `src/dayfile`, pytest and ruff configured.
- `db.py` opens SQLite, sets `foreign_keys=ON` and WAL, loads `schema.sql` if the database is empty.
- `timefmt.py` normalizes any ISO 8601 input to `YYYY-MM-DDTHH:MM:SSZ` and rejects naive local times.
- `models.py` validates an event dict against `schema/event.schema.json`.

Acceptance:
- Every line of `examples/events.jsonl` validates.
- Tests prove the append-only triggers reject UPDATE and DELETE on all four event tables.
- Tests prove the CHECK constraints reject a timestamp with an offset.

## M1: Ingest

- `POST /events` accepts one event or a JSON array. Fills defaults (`visible_at`, `audience`), validates, inserts atomically, returns stored events with `seq`.
- Idempotency on `(source.id, source.ref)`.
- CLI: `dayfile add "title" --tag admin --due 2026-11-14 --visible-at ...` generates a ULID and posts it.
- Email-in (removed in 0.3.1): IMAP poller. Subject becomes `title`, body becomes `body`, `source.ref` is a hash of `Message-ID`. A subject prefix `todo:` adds the tag `todo`. This path also receives SMS when Google Voice forwards texts to email.

Acceptance: ingesting `examples/events.jsonl` twice yields 8 rows. A malformed event returns 422 with the schema error and writes nothing.

## M2: Feed rendering

- `render/jsonfeed.py` and `render/atom.py` following the map in the spec.
- Query parsing for `tag`, `tag_any`, `status`, `within`, `since_seq`, `limit`.
- Time release and expiry. `seq` cursor pagination. ETag with conditional GET.

Acceptance:
- An event with a future `visible_at` is absent now and present after the clock passes it (inject the clock in tests).
- Output passes a JSON Feed validator and an Atom validator.
- A client that follows `next_url` cursors sees every event exactly once, including late-arriving events with old `occurred_at`.

## M3: Lifecycle

- Derived state from the `event_state` view. `status=` filter. Default hides retracted and superseded.
- Lifecycle authorization: same `source.id` or an authorized audience label.
- Refs to ids that arrive later take effect when the target appears.

Acceptance: the closing, retracting and superseding examples change feed output as the spec describes, and the underlying rows never change.

## M4: Access control

- `tokens` and `token_audience` tables in use. `dayfile token create|list|revoke`.
- Bearer header and `/t/<token>/` path credentials.
- Audience filter: event labels intersect token labels. No credential means the `self`-only deny: reject with 401.
- `Cache-Control: private`, `Vary: Authorization`, ETag that includes the label set.

Acceptance:
- A `family` token never sees `self`-only events, in feed output, counts, cursors, or error messages.
- Two tokens with different labels get different ETags for the same URL.
- Expired and revoked tokens return 401.
- Token values never appear in logs (test by capturing log output).

## M5: Push notifications

- Scheduler loop: events that became visible since the last tick with `urgency >= 2` publish to an ntfy topic.
- Delivery state in a `deliveries` table. Restarting the process never re-sends.

Acceptance: a time-released urgent todo triggers exactly one publish at its `visible_at`.

## M6: Generators

- `gen/weather.py` produces a `weather.daily` event each morning, idempotent per day through `source.ref`.
- `gen/digest.py` rolls a day of events into one `digest.daily` event. The summarizer is pluggable so an LLM can fill it in. The output is an ordinary event, written back to the log.

## M7: Signing

- Key management (`dayfile key create`), Ed25519 signing, RFC 8785 canonicalization.
- Verify on ingest when `sig` is present. Expose verification status in `_dayfile`.

Acceptance: altering any signed field after signing fails verification, and altering `recorded_at` does not.

## M8: Protocol extensions (research track)

- Biscuit or macaroon tokens with offline attenuation.
- `WWW-Authenticate: Feed` discovery challenge and a `rel="authorization"` feed link.
- CloudEvents import and export mapping.
- WebSub-style hub for push to aggregators.
- Encrypted items and a hash chain, after the open questions in the spec are settled.

## M18: Installable web app (PWA)

The phone gets a home-screen app and a way to post from the share sheet without a native app. This is part of `dayfile.web`, so it needs no new dependencies and no app store. A native Android app (background SMS forwarding, notification capture, an offline queue, signing with a key in the Keystore) would live in its own repo and use only the public API. Wait until this milestone shows what the web can't do before building one.

As built (spec §10, "Installable app"):

- **Manifest.** `GET /manifest.webmanifest` (`application/manifest+json`, public, cached a day): `id` and `scope` `/`, `start_url: /log`, `display: standalone`, the icon's navy as the theme color, and PNG icons only: 192, 512 and 1024 px, and maskable 512 and 1024 px (`src/dayfile/static/icon-maskable.svg`, rendered with `rsvg-convert`). The SVG and the 1024 px sizes changed after the phone trial, where the installed icon looked fuzzy. Every page links to it. The share target appears only where the site can post (hosted, with accounts).
- **Service worker.** `/sw.js` is served from the root (`no-cache`), built from `src/dayfile/web/sw.js` with three constants filled in by the server: the precache list, the paths it may store (`/static/*`, the icons, `/offline`) and a version hashed from the precache list and the offline page, so a changed stylesheet or script makes a new cache and `activate` deletes the old one. Everything else is network only; a failed navigation gets `/offline`. `static/pwa.js` registers it, loaded only on signed-in pages, so public pages still carry no script. The CSP gains `worker-src 'self'` and `manifest-src 'self'`.
- **Share target.** `GET`, `action: /log/post`, params `title`, `text`, `url`. The GET only fills the form (same caps as the POST: 300 and 20000 characters); a link not already in the text is added on its own line, and with no title the first line of the text becomes the title. Posting is still the existing same-origin POST.
- **Signed-out shares.** Instead of a `next=` parameter, the share reuses the return-after-sign-in cookie that `/oauth/authorize` already uses (`SameSite=Lax`, 10 minutes): `/log/post?…` with only `title`, `text` and `url`, at most 1900 characters, dropping the text when the whole share is longer. Sign-in and signup accept a return only if it matches that pattern or the OAuth one. A share that arrives before the log is named keeps the same cookie through `/account` and comes back once the log has a name (found in the phone trial).
- **Not in M18.** Push (ntfy already does this), offline posting with a queue, background sync, file and image shares (the event model has no attachments), iOS-specific polish, a share target in single-log mode (it has no posting).

Tried on an Android phone (Chrome, Galaxy S21, 2026-11-30) against a temporary hosted run behind `tailscale serve`: the app installed with the maskable icon, the worker registered and precached the offline page, and a share from Podcast Addict (which sends only `text`) became one event with the episode name as its title and the link in the body. Not yet checked: the offline page in airplane mode, a share while signed out on the phone, Firefox and Samsung Internet.

Acceptance (`tests/test_pwa.py`, the share tests in `tests/test_dashboard.py`): the manifest has the required fields and every icon resolves at its stated size; `/sw.js` comes from the root as JavaScript with `no-cache`; its precache list holds only public files and its storable paths match no session page; `GET /log/post?title=…&text=…&url=…` fills the form and writes nothing; a signed-out share returns to the filled form after GitHub sign-in, and a return that is not this site's post form is ignored. A share before the log is named comes back after naming it.

## M19: Suggestions from any model

Tag an event `suggest` and a model may suggest one next step (`--all`: every new event). dayfile stays a tool server: the model is whatever the owner points the runner at (a hosted API, a local LFM on a Jetson, Ollama on a laptop), and no model code lives in the server.

As built (spec §10, "Suggestions from any model"):

- **MCP tools.** `dayfile_new_events` follows the log by cursor. `dayfile_suggest` appends a `suggestion` event that `replies-to` its target, at most one per source and event (`source.ref` `suggest:<id>`), and refuses suggestions, housekeeping and state changes as targets.
- **Quick post.** A `source` with only a `ref` gets the token's single source id, so tools can post idempotently without knowing their source.
- **Runner.** `dayfile suggest` speaks OpenAI-style chat completions with tool calling over `urllib`, gives the model only the read tools and `dayfile_suggest`, starts at the end of the log, long-polls for requests, saves progress after each event, and skips an event after 3 failures that are not an outage.
- **By id.** `dayfile suggest <id>` asks once about one event; `GET /events/{id}` and `dayfile_get_event` accept short ids.
- **Strict tool calls (0.3.8).** A tool call naming a field the tool does not have is refused with the unknown and known field names (schemas say `additionalProperties: false`); `dayfile_add_event` takes `source_ref` for idempotent posts. Tests: the strict-field and `source_ref` tests in `tests/test_mcp_server.py`.
- **Not in M19.** Showing suggestions next to their event in the web view, a Suggest button, a button to turn a suggestion into a to-do, MCP sampling (the server asking the client's model), a per-account model setting in the hosted service, models without tool calling.

Acceptance (`tests/test_suggest.py`, the suggest tests in `tests/test_mcp_server.py` and `tests/test_writers.py`): a new event gets one linked suggestion; a second suggestion for it is a no-op; suggestions, housekeeping and closing events are refused as targets and never shown to the model; the first pass asks nothing; an outage loses no request; an event that keeps failing does not block later ones; untagged events are not shown without `--all`; calls to other tools are refused; the model key appears only in the Authorization header.

## M20: Client and server installs

`pip install dayfile` brought a full server (about 40 MB, 23 packages) to a machine that only wanted to post.

As built (spec, CLI): no base dependencies; extras `server`, `web` (includes `server`) and `mcp` (and, from 0.3.2, `all`); `dayfile list`, `show`, `serve` and `web`; a missing extra is named in one line; the self-hosted web view sends the server's own `Host`.

Not in M20: separate client and server packages; a client config file; signing from a client install (`add --sign` needs `server`).

Acceptance (`tests/test_client.py`, and the `client` job in CI): the base install has no dependencies; add, close, list and show work with every third-party library blocked; server commands name their extra; a redirect never carries the token; the web view signs in against a server that checks `Host`.

## M21: Chart image in the web Log

A sender that has a number series (an economic release, a sensor) can attach a small chart without hosting a file: `payload.chart_svg`, a plain SVG string. The web Log draws it under the event text.

As built (spec, web): `dayfile.chart.svg_problem` checks the string (core, stdlib only), `present.chart_image` and returns a `data:` URL and alt text; `_event.html` shows it as `<img class="chart">`; the CSP allows `data:` for images only. The assistant tool `dayfile_add_event` takes `chart_svg`, checks it with the same function and refuses a bad one with the reason, so an assistant can attach a chart through the connector.

Not in M21: raster images, attachments, remote pictures, images in Markdown bodies, charts in feeds or the API, any other payload field being rendered.

Acceptance (`tests/test_present.py`, `tests/test_web.py`, `tests/test_mcp_server.py`): a plain SVG gives a `data:` image with its `<desc>` as alt text; script, event handlers, `href`, `image`, `use`, `style`, `foreignObject`, DOCTYPE and entities, external or `data:` or `javascript:` values, no namespace, malformed XML, over-size and non-string values are all refused; the drawing is never in the page; the CSP allows `data:` images; `dayfile_add_event` stores a good `chart_svg` and refuses a bad one with its reason, posting nothing; the chart sits inside the body's collapsible box after the text, before Read more, and a short text with a tall chart is clamped too (0.3.9).

## Kickoff prompt for Claude Code

```
Read CLAUDE.md, docs/SPEC.md, and docs/ROADMAP.md. Implement milestone M0 only.
Write the tests first, run them, and show me the failing output before the
implementation. When M0 passes, stop and summarize what changed.
```

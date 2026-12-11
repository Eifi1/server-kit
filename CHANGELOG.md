# Changelog

All notable changes to `eifi1-server-kit` — the backend sibling of `@eifi1/ui-kit`.

The contract until 1.0 is the kit's: a **minor** (`0.x.0`) may remove or rename a public
name or change a rule's behaviour, and says so under **⚠ BREAKING CHANGES**; a **patch**
(`0.x.y`) fixes behaviour without changing the surface. Apps pin an exact tag (its commit
hash lands in their `uv.lock`), so nothing reaches an app until it asks for it. Write the
entry in the Conventional Commit; this file is assembled from them at release.

## [Unreleased]

## [0.39.0] (2026-12-11)

### Added

* **mail: a company's mail (`MailBrand`).** Every mail had one plain layout: paragraphs, a
  link and a grey footer, with no logo, no brand colour and no company footer. A
  `MailBrand(name, colour, on_colour="#ffffff", logo=None, font=…, button_radius=4,
  address=(), links={})` lays it out as a card 600 px wide: a rule in the brand colour, the
  logo (`MailLogo(url, width, height)`, an https PNG or JPEG, since Gmail and Outlook show no
  SVG) or the name, the action as a button in the brand colour, and a footer with the
  company's address lines and its links per language (`MailLink(label, url)`, picked like a
  mail's texts). The plain text ends with the same address and links. `use_mail_brand(brand)`
  once at startup reaches every mail, the kit's own included (sign-in links, the admin's
  test mail, the legal notices); `render_message`, `MailText.render`, `render_mail` and
  `test_mail_message` also take `brand=`, which wins. The brand is checked when it is made:
  `#rrggbb` colours, a button label under 4.5:1 on its fill (a `ValueError` naming the
  ratio), a font stack of names and commas, corners from 0 to 24 px, a links table that has
  `de-CH`, `de` or `en`. The body text, the footer and the canvas keep the kit's colours.
  Without a brand every mail is the 0.38 layout to the byte, so nothing changes for an app
  that sets none.
* **The API export: each sample mail's words, and samples under a brand.** Every sample mail
  in `server-kit-api.json` carries `parts`, the words its layout took
  (`render_message(subject=…, **parts)` is its html again), and `branded_mails` holds the
  samples under two synthetic `MailBrand`s, one with a logo, an address and links per
  language and one with a name alone. The ui-kit showcase's designer lays a mail out under
  the brand a reader designs, and holds its copy of the layout to these. Additive to format
  version 1.

## [0.38.0] (2026-12-08)

### Added

* **sync (keksdose): the paging helpers take an app's own cursor.** `begin_page`,
  `cut_page`, `cursor_at_start` and `page_of` were bound to `SyncPageCursor`, whose `id` is
  text; keksdose's wire cursor types it as a `uuid.UUID` (a broken id is a 422, and
  SQLAlchemy's `Uuid` binds only a UUID on SQLite), so it handed its cursor in against the
  annotation and converted every cursor the kit built back (`pull._wire_cursor`). Now
  `begin_page` and `page_of` read any cursor of the four fields (`PageCursor`, a
  `Protocol`), `PageStart.resume` is `tuple[int, object]` with the id as the cursor carries
  it, and `cut_page`, `cursor_at_start` and `page_of` take `make_cursor=` (a
  `CursorFactory`), handed the last row's id as `id_of` reads it. Without it they build
  `SyncPageCursor` with the id as text, as before. `is_after` puts both sides through
  `page_order`, so a UUID resume compares as the row's text does (it raised a `TypeError`).
  keksdose passes `make_cursor=lambda **kw: WireCursor.model_validate(kw)` and drops
  `_wire_cursor`. kastlan (pinned at 0.25) calls `begin_page`, `cut_page` and
  `cursor_at_start` with the default cursor: nothing changes for it.

### Changed

* **sync (keksdose, Marcel 2026-12-08): an upsert without a stamp wins.** `merge_lww(existing,
  None, …)` compared the stored stamp with server-now, so a stored stamp in the future, a
  clock's error, beat an older client's change, and the row could not be changed until the
  clock caught up. It is `True` now, and the winner is stamped server-now
  (`clamp_stamp(None)`), keksdose's rule (`merge._server_copy_newer`). A stamped upsert,
  clamped to now, still loses to a future stamp. kastlan, the other caller (pinned at 0.25),
  gets the rule when it moves up: its push passes a change's `updated_at` as it came.

## [0.37.0] (2026-12-08)

### Added

* **at_rest (keksdose): `rotation_command` tells the ring function whether the run writes.**
  keksdose refuses a run that would re-seal a deployed database under the repository's
  development ring, and lets `--status` and `--dry-run` look; to know which, it parsed the kit's
  three flags a second time with a parser of its own. A `ring` function that takes `writes` by
  keyword (`RingForRun`, new in `at_rest.rotation`) is now called with it: `True` for the run,
  `False` for `--status` and `--dry-run` (abbreviations included, the command's own reading);
  `--new-key` asks for no ring, as before. Its `KeyRingError` is the command's exit 1. A function
  that names no `writes` — one of `**kwargs` alone, or one whose signature Python cannot read — is
  called with nothing, as on 0.36: no app changes. keksdose passes its `_ring` as it is
  (`ring=_ring`) and drops `_writes`.

### Fixed

* **at_rest (keksdose): rotating takes two deploys, and the docs and the command's help say so.**
  `rotation_command`'s help, the `rotation` and `ring` docstrings and the README described one
  step: the new key first on the ring, deploy, run. Where instances read the ring when they start
  (a rolling deploy; Cloud Run's `latest` secret on an instance started after the edit), one on
  the new ring seals under a key that one still on the old ring cannot open, and that value fails
  there. The safe order, now in each: add the new key AFTER the current one and deploy (every
  instance opens it, none seals with it); once every instance runs that, move it FIRST and deploy;
  run the rotation; take the old key off once `--status` counts none under it. The help prints
  the steps as a list (`RawDescriptionHelpFormatter`), and `--new-key`'s says where the entry
  goes. No behaviour changes.

* **auth, user_admin (keksdose): the admin's two-factor reset drops a setup left pending while
  2FA is off.** `AccountService.reset_two_factor` returned at once when 2FA was off, and
  `UserAdminService.reset_two_factor` did not even call it: a `totp_pending_secret` no key opens,
  which stops the rotation at its row, could be replaced only by its owner's new setup (or by
  hand in SQL). With 2FA off, the account layer now clears `pending_secret` under the row's lock
  when one is there and writes nothing when none is; it still answers `False` and mails nobody,
  for nothing live was reset. `reset_two_factor(user, *, pending_only=False)` (new keyword):
  with `True` it clears only a pending setup and never touches a live factor — a state live under
  the row's lock is left as it is, pending setup and all, unmailed, `False`. The admin's
  `POST /admin/users/{id}/two-factor-reset` calls it so on the branch that found 2FA off: still
  no confirmation, no row, no mail, and its row answers what is there; a factor its owner switched
  on after the route's check goes only with the confirmation. The confirmed branch is 0.36's.

## [0.36.0] (2026-12-07)

### Added

* **auth (keksdose): one name may be enough, per app — `AuthDeps(last_name_required=False)`.**
  keksdose's Simple/Enhanced round lets a person give a first name alone. `name_incomplete(...,
  last_name_required=True)` and `first_name_of(..., last_name_required=True)` take the choice: with
  `False` only an empty first name is incomplete, and others see the first name whatever the last.
  The knob is a `last_name_required: ClassVar[bool]` on `RegisterRequest`, `ProfileUpdate` and
  `UserCore` (so `UserResponse`'s and `AdminUserRowBase`'s `name_incomplete` follow it); with
  `False`, `last_name` takes `""` (still trimmed, at most 120). `AuthDeps.last_name_required` sets it
  on the sign-up and profile bodies as `offered_locales` is; the answer models — `me_model`,
  `token_model`'s user and `UserAdminDeps.row_model` — say it themselves and the router refuses
  one that disagrees when it is built (not derived: the demo's start answers the same `me_model`,
  and a same-named subclass would rename both in the OpenAPI). The feedback decides on its own:
  `FeedbackDeps.last_name_required` / `FeedbackService(last_name_required=)`, `True` by default,
  for an app whose migration moved old display names into `first_name`. Opt-in: an app that sets
  nothing answers as on 0.35.1, with the same 422s (`string_too_short` at `last_name`) and the
  same schema.

* **auth (keksdose): the account's feature level and opt-in areas.** keksdose stores a level
  (`simple` | `enhanced`) and areas (shopping, assets, tax) per account; the kit has the
  mechanism, the words stay the app's (ui-kit 0.71's `FeatureProvider` reads them).
  `auth.sql.FeatureColumns`: `feature_level` String(16) and `feature_areas` JSON (JSONB on
  PostgreSQL), `NULL` = never chosen. Both are in `ACCOUNT_FIELDS` and `OPTIONAL_ACCOUNT_FIELDS`,
  `UserCore` answers them (`None` without the columns), and `ProfileUpdate` takes them, never
  `null`, from the knobs `AuthDeps(feature_levels=…, feature_areas=…)`: a value outside them is a
  422, the areas each once and stored in the app's order; while a knob is `None` the field itself
  is a 422 and out of the JSON schema. `PATCH /auth/me` writes them for a demo too (what
  `/auth/me` answers the shell from, so a demo can look at Enhanced; erased with the demo); the
  account export names them where the row has them; `MemoryAccountRow` and the conformance check
  cover them. Opt-in: an app that sets nothing answers as on 0.35.1, but for the two `null` keys
  on `/auth/me` and the roster's row.

## [0.35.1] (2026-12-04)

### Fixed

* **at_rest (keksdose): `sealed_columns` walks a schema with a foreign-key cycle without a
  warning.** It walked `metadata.sorted_tables`, which SQLAlchemy cannot order when foreign keys
  form a cycle (keksdose's budgets and users) and says so with a `SAWarning` ("Cannot correctly
  sort tables"); keksdose silenced it around the call. The answer was sorted by table and column
  name anyway, so the walk now takes the tables as declared: the same list, no warning.

## [0.35.0] (2026-12-04)

### Added

* **at_rest (keksdose): `RingSeal(ring, writes="secret_box")`, the release that reads both and
  still writes the box's `enc:v1:`.** The first `ring:v1:` value a ring-sealing release writes is
  one the release before cannot open, so a rollback past the switch lost that account's second
  factor. `writes` (`SealWrites`: `"ring"`, the default and the behaviour so far, or
  `"secret_box"`) moves the box's values onto the ring in two releases: N seals with the box of
  the ring's first `SecretBoxFormat` and opens both, so what it writes opens with the plain
  `SecretBox` of the release before; N+1 writes `ring:v1:`, which N still opens. With no
  `SecretBoxFormat` on the ring, `"secret_box"` refuses to seal (`SecretKeyMissingError`, the
  two-factor routes' 503) rather than write anything else. The README's "Adopting encryption at
  rest" has keksdose's recipe.

* **at_rest (keksdose, Marcel): the rotation holds back a column whose seal still writes the
  box's `enc:v1:`.** Release N's rule — the TOTP columns are not rotated, or their `ring:v1:`
  values are lost to a rollback to the release before — was the README's alone. `SealedColumn`
  takes `writes` (`SealWrites`, now in `at_rest.ring`; an unknown value is a `ValueError`), and
  `RingSeal.column(table, column, *, context)` builds the column from the seal, stored as text and
  carrying its `writes`, so one object decides what is written and what the rotation may do.
  `rotate` neither re-seals nor counts a `writes="secret_box"` column, in a run and a dry run
  alike: `Rotation.held_back` (new, defaulting to empty) names it with `HELD_FOR_ROLLBACK`, and
  `rotation_command` prints `<table.column>  held back: …`. `key_status` still counts its values
  `(legacy)`. Flipping the seal to `writes="ring"` (release N+1) rotates the same column list;
  that flip is also the emergency rotation in release N, giving up the rollback to the release
  before.

* **metrics (keksdose): `record_missed_job(name)`, a run the scheduler dropped.** keksdose counted
  APScheduler's `EVENT_JOB_MISSED` as `outcome="missed"` on `<namespace>.job.runs` through the
  kit's private `_record_job`, and pinned that name in a test: `track_job` measures a run that
  happened, and a missed one never starts. The public call records what keksdose recorded — the
  counter, a duration of 0 s, the last success left alone — inert while metrics are off and never
  raising. keksdose's `metrics.record_missed_job` calls it (or goes) and its test drops the pin.

* **version.router (keksdose): `name` and `description` on `health_router` and `version_router`,
  so an app's OpenAPI document stays its own.** keksdose kept its `/version` because the kit's
  endpoint is `version_info`: another operation id (`version_info_api_v1_version_get`) and summary
  in the document its client types are generated from. `name` is the endpoint's name (the
  operation id `<name>_<path>_get`, the summary), `description` the operation's (`None`: none;
  the defaults `HEALTH_DESCRIPTION` and `VERSION_DESCRIPTION`). With `health_router(version=…,
  description=None)` and `version_router(…, name="version")` keksdose's document is the same to
  the byte: a test builds keksdose's own routes and models beside the kit's and compares them.
  The routers are the `fastapi` extra's, imported from the submodule —
  `from eifi1_server_kit.version.router import health_router, version_router` — and not from
  `eifi1_server_kit.version`, which stays layer 1 (Pydantic and the standard library).

* **settings (keksdose): `is_deployed` takes `local_origins` and `blank_url`, the two places
  keksdose's `app_base_url_is_remote` reads a URL otherwise.** keksdose counts only this machine
  as a laptop — a private address, a `.local` name and a dotless machine name are a deployment
  (a self-install on a server at home is one nobody watches) — and an empty URL as a laptop; the
  kit counted the first three as a laptop and the empty URL as a deployment, so keksdose kept its
  own property for `check_startup` and its engine's `hide_parameters`. `local_origins`
  (`LocalOrigins`: `"private_network"`, `origin_is_local` as before, or `"this_machine"`:
  `localhost` and `.localhost`, loopback, `0.0.0.0`/`::`) and `blank_url` (`BlankUrl`:
  `"deployed"` as before, or `"local"`) make each difference a choice;
  `is_deployed(url, local_origins="this_machine", blank_url="local")` answers keksdose's table
  (`test_jwt_secret_gate.py`) unchanged. Beyond it, two kinds of answer move towards "deployed":
  Cloud Run's variables count besides the URL (`environ={}` keeps the URL alone), and a value set
  but unreadable (`keksdose.app` without its scheme), which its reading called a laptop, is a
  deployment either way. Three move towards a laptop, which keksdose's exact set (`localhost`,
  `127.0.0.1`, `0.0.0.0`, `::1`) called a deployment: a name under `.localhost`
  (`http://app.localhost:5174`; `localhost.` with its root dot too), any other loopback address
  (`http://127.0.0.2:8000`, the rest of 127.0.0.0/8) and `::` (`http://[::]:8000`) — each reached
  from this machine alone, like the four keksdose counted (RFC 6761 for `.localhost`), so a
  placeholder secret there is no more exposed than on `localhost`. An unknown value is a
  `ValueError`. The defaults are unchanged.

* **request_log (keksdose): the options keksdose's own line needs, so it can drop its copy.**
  keksdose kept `infrastructure/request_logger.py` and took only `redact_query` and `redact_body`:
  the kit's line wrote the route's template and never the address, rated a 4xx and a slow request
  INFO and logged no traceback, and read its switches once. `RequestLogMiddleware` gains
  `path=True` (the line's `path`, the path as sent, named by the `message`) with `content_paths`
  (route templates whose segments are content — a map tile, an unsubscribe token — printed as the
  template however the path is spelt, a request no route matches included; `…/{token}/all` kept
  apart); `client=True` (the peer's address as `client`); `errors=True` (the class of the
  `Exception` the app raised as `error`, and `log_lines` logs its traceback; a cancel names none,
  under Fixed); `client_errors=True`, `slow_after` and `error_severity="raised"` for keksdose's
  severity (every 4xx and anything slower a WARNING, an ERROR only when the app raised); and
  `enabled`, `query`, `body` and `client` as `Switch`es, a bool or a function read on every
  request. `log_lines(logger, message=access_message)` writes keksdose's shape,
  `GET /api/v1/x?q=*** -> 200 12.3ms client=… err=… body=…`. All off by default: an app that
  passes none writes the line as before, but for a cancelled request (under Fixed).
  keksdose passes its settings, `_CONTENT_PATHS` as three templates, `{"q", "payee", "memo"}` and
  `_UNLOGGED_BODY_PATHS` (README) and deletes the rest; its method prints as `OTHER` when no route
  can have it, a body as the route read it (`<N bytes, not read>` when the route never did), and a
  control character in a path as `%XX`.

* **database (keksdose): jobs on the app's own engine, and the request's session without
  `app.state.database`.** keksdose kept its `background_session`, `release_for_long_wait`,
  `get_db_session` and `commit_boundary`: the kit's job session built its engine from the
  settings, past keksdose's `create_engine` (its SQLite PRAGMAs and busy timeout, its Cloud SQL
  socket, its `hide_parameters` rule, and the guard its tests put on that function), and the
  kit's request dependencies read `app.state.database`, which keksdose's module-level factory,
  rebound per test, is not. `background_session(engine_factory=…, prepare=…)` builds the job's
  engine with the app's function, looked up when the job starts, and runs `prepare` on the new
  session first (keksdose's RLS bypass); the block disposes the engine and
  `release_for_long_wait` lets its connection go, as with the settings, which still work as
  before (`prepare` too). `database.dependencies.session_dependencies(sessions)` →
  `SessionDependencies`: `db_session`, `commit_boundary`, `request_unit_of_work` and
  `request_session` over the app's own session factory, asked on every request.

* **assistant (keksdose): the service and the routes can answer as keksdose's did.** keksdose took
  the corpus, Gemini and the price book (0.34) and kept its service, router and wire, because the
  kit's would change what its users and its API see. Each difference is an option now, the kit's
  behaviour the default: `AssistantService(fill_empty_answers=False)` stores an empty answer as the
  model gave it (the kit's: `texts.no_match`, not answered); `AssistantService(coded_refusals=False)`
  answers a refusal with its status and sentence alone, `{"detail": …}`, as keksdose's
  `HTTPException`s did — `AssistantError(…, coded=False)`, whose code stays on the exception, and
  `contract_error_response` leaves out the code and `extra` of any refusal whose `coded` is false;
  `AssistantDeps(locale_max_length=None)` takes a thread's `?locale=` of any length (the kit's: 10,
  a longer one a 422); and `AssistantWire.ask_body` is the body `POST /ask` reads, an app's subclass
  of `AssistantAsk` (keksdose's holds `locale` to 8 characters).

* **assistant (keksdose): its OpenAPI document and its answers stay its own.** keksdose's port
  onto 0.35.0.dev1's service, routes and wire worked, but its document — its client types are
  generated from it — and a few answers moved. Each is an option now, the kit's default unchanged
  (a test pins the default document as 0.35.0.dev1 built it): `AssistantStatusBase`, the status
  without `ai`, which keksdose's `data_*` status subclasses (the service fills `ai` only into an
  `AssistantStatus`); `AssistantWire.link`, the class `link_for` builds, so keksdose's own
  `AssistantLink`, named by its message model, carries its description into the document;
  `AssistantService.offered(user)`, the status's `enabled` (the switch, a refused demo session),
  which keksdose's `status_extra` asks instead of repeating the rule; and
  `AssistantService(log_model_failures=False)`, a failed model answered from the corpus without
  the kit's WARNING (keksdose records its metric alone). On the routes: `AssistantDeps.operations`
  (`AssistantOperations` of `AssistantOperation(name, description=None)` for `status`,
  `list_threads`, `read_thread`, `ask` and `delete_thread`), each route's name — its operation id
  and summary — and description, the kit's by default (the endpoints lost their docstrings, which
  FastAPI would put in place of a `None`); `AssistantDeps.after_status`, the app's own router put
  right after `GET /status` under the kit's prefix, tags and guards, where keksdose's
  `PUT /data-consent` sat in its document; and a `toolkit` dependency may answer a function of the
  validated body (`wire.ask_body`) instead of a `Toolkit`, so keksdose's tools write their
  headlines in the ask's `locale` without declaring the body under the kit's parameter name —
  which also read it twice, a malformed body's errors listed twice in the 422. With
  `operations`, `after_status`, `wire` (its status on `AssistantStatusBase`, its `link`, its
  `ask_body`) and `locale_max_length=None`, keksdose's document is the same to the byte — a test
  builds keksdose's own routes and models beside the kit's and compares them —, and with the
  service's three switches off its answers are its own. One thing moves for keksdose and stays: a
  thread's `last_message_at` is the answer's time, where keksdose's was the question's.

### Changed

* **version: the wire shapes write keksdose's schemas into the OpenAPI document.**
  `HealthResponse.status` is required in an answer's schema, without a default (keksdose's
  `status: str`), while `HealthResponse(version=…)` still builds with `"ok"`; `HealthResponse`,
  `VersionResponse`, `ChangelogVersion` and `ChangelogSection` carry no description in the
  document (their docstrings stay in the code); `VERSION_DESCRIPTION` breaks its line where
  keksdose's does. No answer changes. **Kurvenschmiede**, the one app on `health_router`, sees its
  document's `HealthResponse` lose its description and list `status` as required without
  `"default": "ok"`; kastlan and Staunlabor answer `/health` themselves, and no app mounts
  `version_router` yet.

* **assistant: `POST /assistant/ask` signs in and reads its body before the switch.** The switch
  was a route dependency, checked first: a switched-off install answered an anonymous ask 404
  where keksdose's own answered 401, and a malformed body 404 where it answered 422. It is
  checked once the user and the body are resolved, so the order is 401, 422, then 404 — then the
  `ask_guards` (402) and the toolkit, as before; a lapsed account's ask while off is still the
  404. No app mounts the kit's assistant routes yet (kastlan's port is paused); the README
  described the switch first, and now describes this order.

### Fixed

* **request_log: a cancelled request is the client's 499 at INFO, not a server error.**
  `RequestLogMiddleware` took every `BaseException` for a crash, so the `asyncio.CancelledError` of
  a client that hung up or a server that stops was written as `500` at ERROR — and, with this
  release's `errors=True`, as `err=CancelledError` with a traceback through `log_lines`: an error
  alert could fire on a closed tab. An `Exception` is written as before (500 when nothing was sent,
  its `error`, its traceback). Anything else — a `CancelledError`, `KeyboardInterrupt`,
  `SystemExit` — is a request its client never got an answer to: `CLIENT_CLOSED_REQUEST` (499) when
  no answer had started, else the answer's status; rated as a request that did not raise (INFO,
  unless it was slower than `slow_after` or an answered status says otherwise; `client_errors`
  passes a 499 by, no answer of the app's); no `error`, no traceback; and the exception goes on.
  The line now agrees with `MetricsMiddleware`'s counter, which already counted a cancel as 499
  before the answer and its status after it: `CLIENT_CLOSED_REQUEST` moves to `request_log`, and
  `metrics` re-exports it. **Who it reaches**: no app runs the kit's middleware yet. Staunlabor
  keeps its own `staunlabor/request_log.py` (with the same `500` written in a `finally`, its own to
  fix), Kurvenschmiede and kastlan write no request line through it, and keksdose, moving to it
  with this release, wrote no line for a cancelled request; the kit's writes `-> 499` at INFO. An
  app that adopts it from here on counts a closed tab as no 5xx.

### CI

* **ty: Astral's type checker on trial beside mypy (Marcel, 2026-12-04).** `ty==1.1.0` in the
  dev group and `[tool.ty]` (the files, Python and environment mypy checks; google-cloud-storage
  read as Any, as mypy's `ignore_missing_imports` does). `scripts/check.sh` runs `ty check`
  after mypy and prints what it finds without failing; mypy `--strict` stays the gate until the
  decision. `src` is clean: the context managers are annotated `Generator`/`AsyncGenerator`
  (typeshed deprecates `Iterator` there), the feedback store's ordering helpers keep their
  query's columns (SQLAlchemy 2.1's `Select[Any]` is one column), two value-or-function reads
  test the value's type instead of `callable()`, and the lines both checkers object to on
  purpose — FastAPI annotations built from the app's models, the type-variable defaults — carry
  ty's own `# ty: ignore[…]` beside mypy's. No behaviour changes.

## [0.34.2] (2026-12-04)

### Fixed

- **`dependency_check` finds the repository's top level from a worktree's pre-push.** git
  hands a hook `GIT_DIR`, and a `GIT_DIR` without `GIT_WORK_TREE` makes
  `git rev-parse --show-toplevel` answer the directory it is asked in: a uv project in
  `backend/` then found no `package-lock.json`, no alert counted as fixed on the branch, and
  the push was refused although the same check run by hand passed (Kurvenschmiede's release
  push from a worktree). The new `top_level(project)` first asks git with `GIT_DIR`,
  `GIT_WORK_TREE` and `GIT_INDEX_FILE` unset, the rule shared-workflows' commit check
  follows; a set `GIT_WORK_TREE` is trusted as before. Kurvenschmiede can drop the
  `env -u GIT_DIR -u GIT_WORK_TREE -u GIT_INDEX_FILE` in its `.husky/pre-push`.

## [0.34.1] (2026-12-02)

### Fixed

* **legal.sql (Kurvenschmiede): `LegalChangeMailColumns.sent_at` puts no default into the
  database.** 0.34.0 gave it `server_default=now()` "for a raw insert" beside `default=utc_now`, so
  an app that decides every default in its model and none in the database (Kurvenschmiede since
  its migration `0025`, with a test over every revision) had to write a migration for it and then
  override the column to take it off again; the README's "Alembic finds nothing to change" was
  wrong for it. The store writes `sent_at` itself on every record, and an ORM insert gets
  `utc_now`, so nothing changes for a kit caller. keksdose's and kastlan's own `DEFAULT now()`,
  from their migrations, may stay: neither compares server defaults. A test now finds every
  public column mixin of the kit and holds it to the rule: a database default only where a
  writer outside the kit needs one — `FeedbackReplyColumns`' `kind` and `created_at`, which
  keksdose's and kastlan's feedback loops leave out of their raw `INSERT`s. Kurvenschmiede drops
  its `sent_at` override in `domain/models/legal_change.py`.

* **notifications.settings_router (Kurvenschmiede): the unsubscribe window may be the app's, and
  its 429 names the wait.** The window lived in the router, one per router and so per process for
  an app that builds its routers at import: a test suite could not empty it, and Kurvenschmiede
  turned it off (`unsubscribe_limit=None`) for a guard of its own. `NotificationSettingsDeps`
  takes `unsubscribe_window`, the app's window read per request (`lambda request:
  request.app.state.auth_limiters.unsubscribe`), so it lives and is reset with the app's other
  limits; without it the router's own window holds as before. The 429 stays the kit's
  `ThrottledError` (`Retry-After`, `{"detail": …}`, no code), its sentence now naming the seconds
  the header says ("Too many unsubscribe requests — please try again in N seconds.") where it said
  "in a moment"; `unsubscribe_throttled` takes the app's (a string, or a function of the
  seconds). Kurvenschmiede deletes `_limit` and `unsubscribe_limit=None` in
  `adapters/api/notifications_router.py` and passes its window and sentence instead.

* **demo.router (Kurvenschmiede): an app's own answer models type-check.** `DemoSessionDeps`'
  `token_model` and `me_model` were typed as the kit's `TokenResponse[Any]` and `UserResponse`, so
  a model the app writes out rather than subclasses (Kurvenschmiede's, for its frontend's mirror
  test) needed `# type: ignore[arg-type]` on both. They are `type[BaseModel]` now, defaults
  unchanged; what the narrower type promised is checked when the router is built instead: a
  `token_model` without `access_token`, `refresh_token`, `user` or `expires_at` (which the route
  writes, and a model without would silently drop) is a `TypeError`. A test module mypy checks
  builds the deps from spelled-out models with no ignore. Kurvenschmiede deletes the two
  `# type: ignore[arg-type]` in `adapters/api/demo_router.py`.

* **auth.router (Kurvenschmiede): an app's own answer models type-check in `AuthDeps` too.**
  `me_model`, `token_model` and `challenge_model` were typed as the kit's `UserResponse`,
  `TokenResponse[Any]` and `PasswordChangeChallenge`, so the models Kurvenschmiede writes out for
  its mirror test needed `# type: ignore[arg-type]` (or would under mypy, as its `me_model`). They
  are `type[BaseModel]` now, defaults unchanged, and what the narrower types promised is checked
  when the router is built: a `token_model` without `access_token`, `refresh_token` or `user`
  (every session answer writes them), or a `challenge_model` without `challenge_token` or
  `requires_password_change` (the field a client narrows `/auth/login`'s answer on), is a
  `TypeError`. A test module mypy checks builds the deps from spelled-out models with no ignore.
  Kurvenschmiede deletes the two `# type: ignore[arg-type]` in `accounts.py`.

## [0.34.0] (2026-12-02)

### Changed

* **database.schema (Kurvenschmiede): a refusing `check_schema` waits as long as the database
  takes, and says when there is none to reach.** `timeout` defaults to unbounded with
  `refuse=True` (5 s advisory, as before): a cold database that answers slowly is the very case a
  refusing check is for, and 5 s let such a boot go on and serve it stale. A database it cannot
  reach is still not knowing — the boot goes on (Marcel: the app works on without its database) —
  but is said at WARNING when refusing, by the error's class only (its text may carry the URL);
  before, it was skipped without a word. Kurvenschmiede's own probe in front of the check goes.

* **app_routes: the kit's own routers are `DeferredRouter`s, so an app that mounts them builds
  each of their routes once.** `auth_router`, `invitations_admin_router`, `account_jobs_router`,
  `user_admin_router`, `teams_router`, `teams_admin_router`, `feedback_router`,
  `translation_review_router`, `inbox_router`, `notifications_jobs_router`,
  `tour_progress_router`, `health_router`, `version_router` and `dev_switch_router` make one
  (still annotated `-> APIRouter`). An app opts in with `mount(app, router, prefix=)` in place of
  `app.include_router(router, prefix=)`. Included the ordinary way — into the app, or into the
  app's own router first — a kit router is built on that inclusion and is the router it was: a
  test builds every factory's app each way and compares it with the plain router's, route for
  route and in the OpenAPI schema. A route FastAPI refuses to build is refused at the inclusion
  or the mount, no longer at the factory's call.

### Added

* **billing layer 2 (Marcel, 2026-12-01; round C of the kit inventory): the routes, the tables and
  the notice job the three apps each wrote.** Opt-in; layer 1 is unchanged.
  `billing.ports` (`BillingPayer`, `SubscriptionStore`, `BillingEventStore`,
  `BillingNoticeStore`, `NoticeRow`, `NoticePayer`, `BillingHooks`, `PlanTarget`,
  `NewSubscription`) and `billing.service` (`BillingService`, `PlanGrant`, `PlanState`,
  `send_billing_notices` → `NoticeRun`, `billing_writes`, `BUYER_PREFIX`) need neither FastAPI
  nor SQLAlchemy. `billing.router` (the `fastapi` extra): `billing_router(BillingDeps(…))` with
  the seven `/billing` routes and, with `in_app_cancel`, kastlan's `POST /billing/cancel` and
  `POST /billing/resume`; `billing_webhook_router` (`POST /webhooks/{provider}`, one
  transaction); `billing_admin_router` (`GET /admin/plans`, and with `plan_target` the plan
  change). Each a `DeferredRouter`, with the apps' paths, shapes, codes and endpoint names; one
  order of refusals (the demo, the app's payer, the switch before the body, then the
  service's); a payer without a row is 503 `billing_not_configured`; the overview's currency is
  the subscription's first. `billing.sql` (the `sql` extra): `SubscriptionColumns`,
  `UserPayerColumn`, `BuyerColumn`, `BillingEventColumns` as column mixins whose tables the app
  names (keksdose's columns: Alembic finds no change; Kurvenschmiede widens three words), and
  `SqlSubscriptionStore`, `SqlBillingEventStore`, `SqlBillingNoticeStore` (the claim is
  `FOR UPDATE SKIP LOCKED`). `billing.testing` gains in-memory stores and the three ports'
  contract suites; `billing` gains kastlan's two shapes, `PayerPlanOut` (`current`) and
  `BillingStatusWithStanding`. The README says per app what it deletes and calls instead.

* **metrics (round C of the kit inventory): OpenTelemetry metrics pushed over OTLP/HTTP, the
  `otel` extra.** keksdose's `infrastructure/metrics.py`, its generic part. `MetricsSettings`
  (keksdose's eight `metrics_*` settings, the headers a `SecretStr`, percent-decoded by
  `parse_otlp_headers`), `setup_metrics(settings, namespace=…)` (off by default and without an
  exporter; a test's `reader`; not OpenTelemetry's global provider, so FastAPI 0.15x's own HTTP
  metrics stay off instead of counting every request twice), `flush_metrics`, `shutdown_metrics`,
  `one_shot_metrics` (a Cloud Run Job: `<namespace>-jobs`, a stable instance id, the last export on
  the way out). `MetricsMiddleware` (pure ASGI: duration by method and route template — the request
  log's `route_template` — requests by status, in flight, exceptions; `OTHER`, `unmatched`, 499 for
  a client gone first), `track_job` (runs, duration, last success; a `TrackedJob` for the app's
  receipt), `register_scheduler` and `instrument_engine` (query duration by operation, pool
  connections; free while off, timed once metrics go live). The hooks for an app's own: `Counter`,
  `UpDownCounter`, `Histogram`, `Gauge`, `SnapshotGauges` — declared at import, no-ops while off,
  never raising. `capture_metrics` for an app's tests: an in-memory reader, no thread, no network.
* **request_log: `method_label`**, the method as a label (`OTHER` for one no route can have),
  shared by the request log and the metrics.

* **at_rest (round C of the kit inventory, Marcel's decision of 2026-12-01): encryption at rest,
  Kurvenschmiede's key ring with ids and rotation.** `KeyRing` / `parse_key_ring` seal with the
  first key and open with any, AES-256-GCM with the key id and a context (`table.column`, or a
  row's own) in the associated data, in Kurvenschmiede's bytes envelope or the same as text
  (`ring:v1:<kid>:…`); its stored values and `KURVENSCHMIEDE_DATA_KEYS` read unchanged.
  `AtRestSettings`, `key_ring_spec`, `key_ring_problems` (for `check_startup`: a deployment on a
  shipped, patterned or reused key does not start) and `key_ring_is_shipped`. The ways onto it,
  `at_rest.formats`: `PrefixedAesGcm` and `derive_key` (kastlan's `enc1:` values and `KENC1`
  files), `SecretBoxFormat` (the seal's `enc:v1:`), `RingSeal` (the ring as the account layer's
  `SecretSeal`). With the `sql` extra: `at_rest.sql` — `EncryptedText`, `EncryptedJson`,
  `EncryptedBytes` on `bytea` or `text`, SQL comparison refused, `sealed_columns`,
  `alembic_render_item` — and `at_rest.rotation` — `rotate` (paged, compare-and-set, legacy
  values moved onto the ring in the same run), `key_status`, `stored_key_problems` and
  `rotation_command` (`--new-key`, `--status`, `--dry-run`). The `seal` extra carries the crypto;
  `auth.seal` is unchanged.

* **database.testing: `postgres_database` drops the tables a test built, and empties on one
  engine per worker.** A table the models do not declare is dropped before the emptying:
  Kurvenschmiede's `test_errors` builds an `alembic_version`, and the next test in the worker
  booted against it (an EMPTIED one would be no better: it reads as "never migrated", which the
  refusing schema check refuses). A table a suite builds on purpose belongs in
  `postgres_metadata`. And the emptying no longer opens an engine, a connection and an event loop
  per test (Kurvenschmiede measured 91 ms a test against 82 with its own fixture): one engine and
  one connection per worker, on an `asyncio.Runner` of the plugin's own that runs only between
  tests and is never the thread's current loop — an asyncpg connection belongs to the loop that
  opened it, and no test's loop ever touches this one. One idle connection per worker for the
  run, pinged before each use, disposed before the database is dropped.
* **dev_switch, settings: a machine's name without a dot is a local origin.** `origin_is_local`
  (and so `is_deployed`) counted `http://bench-laptop:5175` as a public origin, so a developer
  reaching the dev server by the machine's name booted as a deployment; Kurvenschmiede keeps it a
  laptop's (its `app_base_url_is_public`) and asked the kit to. Only a LAN resolves such a name
  (the hosts file, mDNS, the search domain), as only a LAN reaches a private address, which was
  local already. Still not local, because the internet may answer for them: a number (a browser
  reads `http://134744072` as 8.8.8.8), two letters (a country's top-level domain, some of which
  answer at their apex), `xn--…`, and anything but letters, digits and hyphens (`evil%2ecom` is
  `evil.com` to a browser). Every app's deployment is a dotted public domain, and the Cloud Run
  signal and an app's own one are ORed in as before.
* **limiter: `EdgeSettings.edge_token`, set, is 32 or more URL-safe characters, or the settings
  refuse to load.** Caddy sets the edge header from the secret and reads `{…}` in it as a
  placeholder, and a trailing newline makes every proxied request an invalid one; either way the
  header stops matching and every caller shares the edge's window. keksdose and Kurvenschmiede
  declared their own two fields for this pattern alone (`^(|[A-Za-z0-9_-]{32,})$`); with it on the
  mixin they can inherit it (Kurvenschmiede's ask). `EDGE_TOKEN_PATTERN` is the rule. The refusal
  shows `SecretStr('**********')`, never the value. Unset and empty load as before. Every app's
  token is `secrets.token_urlsafe` (32 or 48 bytes) today, and no app inherits the mixin yet.

* **database.testing: `empty_tables(url_or_engine, metadata, *, drop_stray_tables=False)`.** An
  engine instead of the URL empties on it and leaves it open (Kurvenschmiede's harness empties on
  the engine the test then uses). `drop_stray_tables=True` drops the default schema's tables
  `metadata` does not declare, CASCADE on PostgreSQL, before the sequences restart — only in a
  test worker's database (`WORKER_DATABASE`'s shape, any stem); another PostgreSQL database is
  refused with `ForeignDatabaseError` before anything opens. With both, Kurvenschmiede's
  `app_database` fixture can drop its own stray-table and sequence code.

* **database: `owe_before_commit(session, step, *items)`, the step that asks the database last.**
  Kurvenschmiede's object store must ask, after the transaction's last write and before its
  commit, which of the keys it let go a row still names (its earlier ask: "a before-commit step
  on `SqlAfterCommit`"). Its own `before_commit` listener asked at a SAVEPOINT's release too —
  SQLAlchemy fires the event there — and deleted, after the outer commit, a file under the row an
  enclosing savepoint's rollback restored. The kit's step runs at the outermost commit only,
  after a flush, with every item owed to it as one list; a savepoint's rollback drops the steps
  owed inside it, the outermost end without a commit drops them all, as for `owe`. A step may run
  SQL and `owe` the deletes; one that raises fails the commit and stays owed with those after it.
  An outermost transaction committed over a still-open savepoint cannot run them and logs an
  ERROR naming them. `Step[T]` is its type. Not on `SqlAfterCommit`: the `AfterCommit` port is
  the account layer's, which needs no before-commit step.

* **database.schema: the command that steps a database ahead of the code back down
  (`downgrade_hint=`).** `describe_drift` and `check_schema` take the app's downgrade command,
  `{head}` in it this build's head, and end the "ahead" sentence with it ("… Run there: cd backend
  && uv run alembic downgrade 0048"); without one the advice stays in words, as in 0.33, since a
  downgrade drops what the newer revisions added. Kurvenschmiede's local text named it before
  0.33.

* **assistant (round C of the kit inventory, B9): the help assistant, keksdose's and kastlan's
  port of it as one package.** The corpus and its search (`HelpCorpus`, `SearchTuning`: keksdose's
  weights the default, kastlan's word-start, common-token, `qr` and tour rules as options; locales
  resolved both ways, `?focus=` and an optional `?tour=` link, role-gated links) and the corpus
  script's helpers (`assistant.corpus_build`: `lookup`, `prose_for`, `corpus_document`'s checks,
  `corpus_main`'s write and `--check`); the model port (`AssistantModel`, `AssistantAnswer`,
  `AssistantModelError` with the tokens a failure was billed, `ToolsRanError`) and its corpus-only
  adapter `CorpusAssistant`; the prompt's per-question half and the reply's reading; named data
  tools (`ToolSpec`, `Toolkit.granted`, `coerce_arguments`: only declared, coerced arguments, a
  failed tool a result); the token and cost book (`ModelCall`, `PriceBook` of `ModelPrice` steps:
  each call at its model on its day — the prices stay the app's); the ports (`AssistantStore`,
  `AssistantLedger`: the usage ledger every ceiling counts, which a deleted conversation does not
  give back), `AssistantService` (the install switch, a per-account, a demo and a demo-population
  ceiling a UTC day, the question stored before the model is asked, any model failure answered from
  the corpus with its tokens kept), keksdose's wire shapes (`AssistantWire` for an app's narrowed
  ids and status fields) and the coded refusals (`AssistantError`, in `CONTRACT_ERRORS`).
  `assistant.router.assistant_router(AssistantDeps(...))`: the five routes as a `DeferredRouter`
  (the `fastapi` extra). `assistant.gemini.GeminiAssistant`: Gemini on Vertex AI, one JSON request
  without tools, the function-calling loop with them, one `ModelCall` per request — the new
  **`gemini` extra** (`google-genai>=1.0`), the model id and region the app's. `assistant.testing`:
  `InMemoryAssistantStore`, `ScriptedAssistant`.

## [0.33.1] (2026-12-01)

### Fixed

* **dependency_check: an alert counts only the copies inside its vulnerable range.** 0.33.0 held
  every copy of the package in the lockfile to the first patched version, so keksdose's alert 76
  (minimatch `>= 11.0.0, <= 11.0.6`, every 11.x copy at 11.0.10) stayed "open" over minimatch 3.1.5
  and 5.1.9 for eslint — outside the range — and blocked every push until the default branch's lock
  changed, which only a push could do. `fixed_here` now reads the alert's `vulnerable_version_range`
  (GitHub's comma-separated comparators, one syntax for npm and pip; `in_vulnerable_range`); a range
  it cannot read falls back to the first patched version, and an unreadable lockfile stays unfixed
  as before. Inherited from keksdose's `check-dependencies.py`; found by keksdose's adoption.

### Added

* **demo (round B of the kit inventory): the demo's accounts and the start's route.** `demo` is a
  package now (its names unchanged). `DemoAccounts`, the port the start runs on;
  `demo.sql.SqlDemoAccounts` over the account table — `count_live`, `reap` (the oldest first, a
  savepoint each, committed when any went) and `mint` (§5.1's account, then the app's `prepare`),
  with the app's readiness, its steps for a fresh account and its deletion as hooks;
  `demo.router.demo_session_router(DemoSessionDeps(...))` — `POST /auth/demo-session`: the gate,
  the mint, one session on the account layer to the account's end, the app's token model back.
  keksdose's, Kurvenschmiede's and kastlan's copies as one.

* **notifications (round B of the kit inventory): the switches' table, the settings and the
  one-click unsubscribe routes.** `notifications.switches` (re-exported):
  `NotificationSwitchStore`, the port, and `NotificationSwitches(store, registry)` — `switches`,
  `update`, `stop_emails`, `unsubscribe` → `Unsubscribed {stopped}`. `notifications.sql`:
  `NotificationSwitchColumns` (the type's column named by `__type_column__`, so kastlan's
  `type_id` fits), `InAppSwitchColumn`, `PushSwitchColumn` — Kurvenschmiede's and kastlan's tables
  to the column — and `SqlNotificationSwitchStore` (a type with every switch unset loses its row;
  `stored_for` for a fan-out). `notifications.settings_router.notification_settings_router`:
  `GET`/`PATCH /notifications/settings` (with the app's knobs through `NotificationKnobStore`) and
  `POST /notifications/unsubscribe/{token}` and `…/all` behind a per-caller window
  (`UNSUBSCRIBE_LIMIT`). `notifications.testing`: `InMemoryNotificationSwitchStore` and
  `check_notification_switch_store`. The four routes keksdose, Kurvenschmiede and kastlan each
  wrote.

* **legal (round B of the kit inventory): the record of who was mailed, the admin's send and the
  daily send.** `legal` is a package now (its 0.22 names unchanged). `legal.service`:
  `LegalChanges(changes, *, mailer, app_name, app_base_url, today, …)` — `announcements()`,
  `standing(store)` (the admin's card: each change not yet in effect, `send_state`, its progress),
  `send(store, key)` (one batch; `LegalChangeSendResult` with why it `stopped`) and
  `send_due(store)` (the daily job's: one batch of every change open today) — over the port
  `LegalChangeMailStore`; `LegalChangeError` (`legal_change_unknown` 404, `legal_change_sending`
  409), answered by `install_contract_error_handlers`. `legal.sql`: `LegalChangeMailColumns`
  (Kurvenschmiede's `legal_change_mails` to the column) and `SqlLegalChangeMails` (recipients,
  the record committed as it goes, the progress in one statement). `legal.router`:
  `legal_router` (`GET /legal/changes`) and `legal_admin_router` (`GET /admin/legal-changes`,
  `POST /admin/legal-changes/send`). `legal.testing`: the fake and the contract suite. The table,
  the service and the routes keksdose, Kurvenschmiede and kastlan each wrote.

* **feedback (round B of the kit inventory): the feedback loop as a command.** `feedback.loop`:
  `FeedbackLoopDeps` (the app's session, its `FeedbackService` without alerts, whom it acts as,
  its attachment storage, its mail guard) and `run_feedback_loop(deps)` — the queue
  (`QUEUE_STATUSES`, the app's own with `queue=`), `--all`, `--show` with `--save-attachments`,
  `--resolve` (a reply as the first admin through `FeedbackService.reply`, IN_EVALUATION by
  default, `--page` correcting where it is about) and `--file` (through `FeedbackService.create`,
  `"ua": "feedback-loop"`), committed once; `mail_reaches_nobody` refuses `--resolve` while the
  mail goes to the console against a database that is not this machine's; never an address on the
  screen. `feedback.sql.first_admin_actor(session, accounts, *, role)`: the active admin with the
  lowest id as a `FeedbackActor`. Kurvenschmiede's `feedback_loop.py`, in place of keksdose's
  `feedback-live-*.sh` SQL and kastlan's `feedback-db.sh`. No FastAPI; no SQLAlchemy but the app's.

* **jobs (round B of the kit inventory): the job registry and its one route.** `jobs` is a package
  now (its 0.8 names unchanged). `Job(name, run, description, schedule)`, `JobRegistry` (a
  mapping in its order; `run(name)` → `JobOutcome {job, done, complete}`, shielded from a caller
  that goes away; `run_logged(name)` never raises), `JobResult(done, complete)` for a batch that
  left work, and `JobError` — `job_unknown` 404, `job_running` 409 for a second run beside a first
  in one process — answered by `install_contract_error_handlers`. `jobs.router.jobs_router(registry,
  *, guards, prefix="/ops")`: `POST /ops/jobs/{name}`, refusing to be built without a guard —
  kastlan's `ops_router.py` and keksdose's admin "run now" as one, in place of Kurvenschmiede's
  route per job.

* **mail (round B of the kit inventory): the transport from the app's settings.** `MailSettings`
  (`email_backend`, `resend_api_key` as a `SecretStr`, `email_from`, `email_reply_to`) for the
  app's settings to inherit, `MailConfig` for its own, and `SettingsMailer(settings, *,
  show_content, refuse_console, skip_demo, demo_domain, log, console_level, client)`: `resend`
  only when named (`mail_backend`), `ResendClient` with `reply_to_address(settings)`, an
  `UnsentMailer` that fails every mail by its kind when the key or the sender is missing, the
  console showing the content only where asked, refused where a deployment must send
  (`backend_name` then `CONSOLE_REFUSED`), and a demo address skipped as sent — Kurvenschmiede's
  `mailer()`, keksdose's `send_email`, kastlan's `account_mailer` and Staunlabor's `mailer_for`
  as one.

* **tours (round B of the kit inventory): the table and its store, the `sql` extra.**
  `tours.sql.TourCompletionColumns` is Kurvenschmiede's and kastlan's `tour_completions` to the
  column (`user_id` CASCADE, `tour_id` `VARCHAR(64)`, `completed_at` `timestamptz` NULL, primary key
  `(user_id, tour_id)` in that order), so either swaps its model with no migration;
  `SqlTourProgressStore(session, model)` is the upsert both wrote (one `INSERT … ON CONFLICT DO
  UPDATE`, one `DELETE`; flushes, never commits). `tours.testing.check_tour_progress_store` holds
  any store to the port.

## [0.33.0] (2026-12-01)

### Fixed

* **auth (round A of the kit inventory A6): `SqlAfterCommit` drops the work queued inside a
  savepoint that rolled back.** It ran that work at the outer commit all the same — a mail for a
  write that did not happen (Kurvenschmiede's inventory found its `_drop_uncommitted` dropped
  only at the outer transaction's end). It now queues through `database.owe`: work queued before
  and after the savepoint still goes with the commit, each item on its own, a failing one logged
  as before.

### Added

* **app_routes (keksdose's cold-start lift, round A of the kit inventory A1): the routes built
  once.** `DeferredRouter` records its decorators' routes, `mount(app, router, prefix=)` builds
  each once on the app from exactly what an inclusion would have passed on, and
  `shared_dependency_analysis()` analyses each shared sub-dependency once while the app is
  assembled. A plain router goes through `mount` as through `include_router`. keksdose's import
  went from 4.3–5.7 s to 2.8–2.9 s with an identical OpenAPI; the kit's test compares a mounted
  app with an included one route for route and in the schema. The `fastapi` extra.

* **database (round A of the kit inventory A2): the app's database, its settings and the unit of
  work.** `DatabaseSettings` (`database_url`, and the shared instance's cap: `db_pool_size` 1,
  `db_max_overflow` 1, `db_pool_timeout` 10 s), `create_database_engine` (`hide_parameters`
  required; a `job` engine takes one connection), `Database` (one per app on
  `app.state.database`: `.sessions`, `.unit_of_work()`, `.ensure_reachable(hint=)` →
  `DatabaseUnreachableError`, `.dispose()`), `unit_of_work(session)`, `background_session` and
  `release_for_long_wait` — Staunlabor's, keksdose's, Kurvenschmiede's and kastlan's copies as
  one (the `sql` extra). `database.dependencies` (with the `fastapi` extra): `RequestSession` /
  `request_session`, the route's session committed function-scoped, so a failing commit is the
  answer's 500; or keksdose's `db_session` / `DbSession` with an app-wide `commit_boundary`. The
  README's account-layer recipe uses it in place of its snippet.

* **limiter (round A of the kit inventory A3): the caller's address in one call.**
  `request_client_ip(request, settings, *, edge_header)` is `vouched_hops` and `client_ip` on a
  request and the app's settings, and `caller_address(settings, *, edge_header)` the same as the
  one-argument function `AuthDeps.client_address` takes, the settings (or `get_settings`) read
  at every request — the wrapper keksdose, Kurvenschmiede, Staunlabor and kastlan each wrote.
  `EdgeSettings` is the mixin for their two settings: `trusted_proxy_hops` (0) and `edge_token`
  (a `SecretStr`); `EdgeConfig` types an app's own settings with the same names. The
  docstring of `auth.router.peer_address` no longer tells an app to write it itself.

* **errors (round A of the kit inventory A4): the app's own errors, by option on
  `install_contract_error_handlers`.** `unhandled_errors=True`: a crash answers `500
  {"detail": SERVER_ERROR_DETAIL, "error_id": "<8 hex>"}` and is logged at ERROR under that id
  with the method and the route's template (never the path as sent); `expose_error_detail=True`
  adds the exception's type and message, `error_logger=` is the app's logger.
  `value_errors=True`: any other uncaught `ValueError` answers `400 {"detail": str(exc)}`. With
  either, `SERVER_DATA_ERRORS` (pydantic's `ValidationError` raised in a route's body,
  `PydanticSerializationError`) answer as a crash, never as the caller's 400. All off by
  default; an app's own handler for one of these classes, registered before the call, is kept.
  `server_error_handler(expose_detail=, error_logger=)` and `value_error_response` are the
  handlers, for an app that registers them itself — Kurvenschmiede's, Staunlabor's and
  keksdose's copies as one.

* **settings (round A of the kit inventory A5): the startup gate.** `check_startup(problems, *,
  deployed, log=None)` refuses a deployment with any problem (`StartupRefusedError`, a
  `RuntimeError` naming them all) and only warns on a laptop ("… Development only."): the three
  steps Kurvenschmiede's `verify_deployment`, Staunlabor's `check_deployment`, kastlan's
  `validate_security` and keksdose's lifespan each wrote around `secret_problems`.
  `is_deployed(app_base_url, *, environ=None)` is Staunlabor's rule (Cloud Run's `K_SERVICE` or
  `CLOUD_RUN_JOB`, or an origin that is not `origin_is_local`; both fail towards "deployed"),
  `CLOUD_RUN_VARIABLES` its two names, and `distinct_secrets_problems({name: value})` kastlan's
  "the seal key is not the JWT secret". `secret_problems` reads a `SecretStr` as its text. The
  checks stay the app's: the rules differ per app.

* **database (round A of the kit inventory A6): work owed after the commit, across savepoints.**
  `owe(session, send, *items)` hands the items owed to one `send` in one transaction to it as one
  list once the outermost transaction commits; a rollback, a failed commit or a session closed
  with its transaction open drops them, a savepoint's rollback only those owed inside it, and a
  savepoint's release sends nothing yet. `owe_on_rollback` is the mirror (work done before the
  commit that only the commit makes right). keksdose's `infrastructure/after_commit.py`, with
  owing before any SQL beginning a transaction (as `SqlAfterCommit` does) and the outermost
  transaction's end without a commit dropping what was owed; Kurvenschmiede's two copies lack
  the savepoint rule. Re-exported by `eifi1_server_kit.database`, with `Send`.

* **database.schema (round A of the kit inventory A7): the schema-drift check at boot.**
  `check_schema(engine, migrations, *, refuse=False, timeout=5.0, hint=, log=)` compares
  `alembic_version` with the head of the migrations directory: advisory (keksdose's
  `schema_check.py`: one ERROR line, never a refusal) or `refuse=True` (Kurvenschmiede's
  `schema.verify`: `SchemaOutOfDateError`). Behind (with the pending revisions) and ahead (a
  database migrated by other code, which upgrading cannot fix) are told apart; not knowing — no
  `alembic_version`, no database, no files, out of time — stays quiet. `read_schema_state`,
  `SchemaState`, `describe_drift` and `stamp_head` (Kurvenschmiede's, for a database `create_all`
  built). Alembic stays the app's, imported only when the files are read, in a thread.

* **dev_switch.router (round A of the kit inventory A8): the dev switch's two routes.**
  `dev_switch_router(DevSwitchDeps(gate=, switcher=, roles=, plans=, clock=, guards=,
  answer_model=))`: `GET` and `POST /dev/switch`, out of the schema, the gate first (a 404 to
  anybody), then the app's guards, then its `DevSwitcher` (`current()`, `switch(request)` with
  the body through `validate_dev_switch`). keksdose's, Kurvenschmiede's and kastlan's
  `dev_router.py` as one; the writes stay the app's. `eifi1_server_kit.dev_switch` is a package
  now, its imports unchanged.

* **version (round A of the kit inventory A9): the running version, its changelog and the health
  check.** `parse_changelog`, `load_changelog`, `released_at` and the wire shapes
  `ChangelogVersion`, `ChangelogSection`, `VersionResponse`, `HealthResponse` (keksdose's
  `changelog_service.py` and schemas, a bullet's continuation lines now joined to it); and
  `version.router` (the `fastapi` extra): `health_router(version=)` for `GET /health`
  `{status, version}`, `version_router(version=, changelog=)` for keksdose's `GET /version`
  with `include_changelog`. The `/health` all four apps answer and keksdose's `/version`, once.

* **request_log (round A of the kit inventory A10): one line per API request, nothing of the
  visitor.** `RequestLogMiddleware` (pure ASGI, layer 1): the route's template (never the path as
  sent; `unmatched` without a route), the method, the status, the severity, the time, the CPU
  share (`CpuShares`), a cold start, a budget's 429 and the app's `flags`; on request the query
  (`redact_query`) and a write's JSON body as the route read it (`redact_body`, `<not logged>`
  under `unlogged_bodies`). `json_lines` (Staunlabor's JSON on standard output, the default) and
  `log_lines(logger)` (keksdose's and kastlan's logging). `route_template(scope)` reads the
  template on FastAPI 0.15x's included routers too; `errors`' crash line uses it.

* **database.testing (round A of the kit inventory A11): a pytest plugin for an app's tests on
  PostgreSQL.** `pytest_plugins = ["eifi1_server_kit.database.testing"]`, with the app's
  `postgres_maintenance_url` and `postgres_metadata`: `postgres_worker_url` (a database per
  worker and run, `<stem>_<worker>_p<pid>`, the models built, crashed runs' databases swept),
  `postgres_database` (emptied and its sequences restarted per test), `postgres_empty_database`
  (for the migrations). `drop_database` is Staunlabor's fix — the role's own sessions ended, then
  a plain DROP retried on SQLSTATE 55006, never `WITH (FORCE)` — the refusal read by its SQLSTATE
  through the dialect's wrapper (Kurvenschmiede's finding). While loaded, no test may open a
  PostgreSQL database but the plugin's (`ForeignDatabaseError`, keksdose's dev #543).
  `schema_differences`, `migration_chain_problems` and `revisions_importing` are the
  models-equal-migrations checks. No database configured skips, or fails with
  `EIFI1_REQUIRE_POSTGRES=1` (kastlan's). The kit's own suite loads it (`tests/conftest.py`), and
  `tests/test_sql_on_postgresql.py` no longer drops `WITH (FORCE)`. The API export describes a
  pytest fixture by its function.

* **dependency_check (the apps' repository tooling): Dependabot, locally, as one module.**
  `python -I -m eifi1_server_kit.dependency_check`, run by an app's pre-push hook from its uv
  project: GitHub's open Dependabot alerts block the push (exit 1) unless the lockfile nearest the
  alert's manifest already holds every copy of the package at or past the fix, or no longer holds
  it (kastlan's and keksdose's rule, now for npm and uv alike); offline or without a `gh` login it
  warns and passes. Newer minor and patch versions of the direct dependencies — `[project]
  dependencies`, the extras (new) and every dependency group, and each npm project, its workspaces
  read from its `package.json` — are a report that never blocks; majors are left out, holds held.
  Each app's differences are `[tool.eifi1-server-kit.dependency-check]` in its `pyproject.toml`
  (`repo`, default the checkout's; `npm`; `holds`, `"*"` for never), a key it does not know exit
  2. `SKIP_DEPENDENCY_CHECK=1` skips it. It replaces the `scripts/check-dependencies.py` of
  keksdose, Kurvenschmiede, Staunlabor, kastlan and this repository, whose own is deleted (its
  hook runs the module); the README says what each app deletes and what its hook runs instead.

* **database.local_setup (the apps' repository tooling): the local PostgreSQL, set up once.**
  `python -m eifi1_server_kit.database.local_setup --app <app> [--role NAME] [--database NAME]…`:
  the role `LOGIN NOSUPERUSER NOBYPASSRLS CREATEDB`, what `database.testing` needs, and the
  development and maintenance databases (`<app>`, `<app>_test`) created owned by it or made its
  own — one idempotent psql script on standard input, through `sudo -u postgres` or
  `PG_SUPERUSER_DSN`. The password is `<APP>_DB_PASSWORD`, else `<app>_dev`; an existing role keeps
  its own unless the variable is set. Without a terminal for sudo it stops before the first
  statement and prints the statements to paste. It replaces Kurvenschmiede's, Staunlabor's and
  kastlan's `scripts/setup-postgres.sh` and keksdose's `scripts/setup-test-pg.sh` (the README
  says what each app's `db:setup` runs instead); `database.testing`'s message for an unreachable
  database names it.

## [0.32.0] (2026-11-15)

server-kit 0.32.0: the account layer that keksdose, Kurvenschmiede and Staunlabor move onto
together. keksdose's last gaps (KG-1 to KG-11): **two-factor sign-in** on its rules, its secret
sealed (`auth.seal`, the new `seal` extra), with **backup codes and an admin reset**; the app's
hooks on the signed-out paths, the deletion and the invitation. Kurvenschmiede's teams as the
**opt-in** `eifi1_server_kit.teams` (its tables column for column), and its gaps: the
placeholders for import-time routers (`install_account_layer`), the group invitation's own mail,
the roster's rows in one batch. A **minor** with **no breaking change**: every new port, hook and
argument is optional, and an app that leaves them out runs as on 0.31. The `[sql]` account model
gains `TwoFactorColumns` (with `totp_backup_codes`) only where the app mixes it in.

### Added

* **user_admin, auth (keksdose's rule, auth §3.2): `AdminUserRowBase`**, the roster's row
  without the formatted `display_name`: an answer about another person carries `first_name` and
  `last_name` (and `name_incomplete`), and only the signed-in user's own `UserResponse` keeps
  `display_name`. `UserAdminDeps.row_model` (and `UserAdminService(row_model=)`) takes an
  `AdminUserRowBase` subclass beside an `AdminUserRow` one; its answers and its OpenAPI schema
  have no `display_name`. `AdminUserRow` is `AdminUserRowBase` plus `UserResponse`, its answers
  and schema byte for byte as before. For it, `auth.UserCore` holds `UserResponse`'s fields and
  `name_completion_exempt()` without the derived names; `UserResponse` is `UserCore` plus
  `display_name` and `name_incomplete`, unchanged.

* **auth (keksdose's move onto the admin's invitation routes):** the `invite` and
  `invite_resend` rows record `sent`, whether the mail went out, after their other keys
  (`invitation_id`, `role`, a caller's `team_role`, …), so ui-kit's log reader says "Mail not
  sent". As the admin's mails log `{sent}`: the invitation is committed (`commit_now`), mailed,
  and then its row written, in the request's transaction after that commit.

* **auth (keksdose's move onto the admin's invitation routes): a re-invitation is the new
  request's.** With `reuse_open_invitations`, the address's re-used row (an expired one too) takes
  the new request's language (the body's, else the admin's, as a new one), its note, and the
  admin re-inviting as `invited_by_user_id`. `InvitationStore.remint` gains the keywords
  `locale`, `note` and `invited_by_user_id`, each defaulting to the new `auth.ports.UNCHANGED`
  (`Unchanged`), so `POST /admin/invitations/{id}/resend` keeps the row's own; the kit gives them
  only on a re-use, so a store without them works while `reuse_open_invitations` is off (an app's
  own store with it on adds them; `SqlInvitationStore`, `InMemoryInvitationStore` and
  `check_invitation_store`, for a store that takes them, do). `InvitationIssued.resent` (default
  `False`) is true when `POST /admin/invitations` re-used a row and on every
  `…/{id}/resend`.

* **auth (keksdose's move onto the admin's invitation routes):**
  `AccountPolicy.list_accepted_invitations` (default `False`): `GET /admin/invitations` lists the
  accepted invitations too, status `accepted`, in the same order (newest first, the higher id
  first on a tie). `InvitationStore.listing(*, accepted=False)` answers them with
  `accepted=True`, which the kit asks only with the policy on, so a store without the parameter
  keeps working; `SqlInvitationStore`, `InMemoryInvitationStore` and `check_invitation_store` (for
  a store whose `listing` takes it) do. Re-sending or withdrawing a listed accepted one is still
  `invitation_closed`.

* **user_admin (keksdose's move onto the admin router): the roster's summary and filters are the
  app's too.** `UserAdminHooks.summary(admin)` answers the app's counts for `GET /admin/users`'
  `summary` (keksdose's install-wide `total`, `by_plan`, `by_privacy_mode`, …), merged under the
  kit's `active_admins`, which an app cannot override; `UserAdminDeps.summary_model` types the
  summary in the OpenAPI (it declares `active_admins`, else a `ValueError` when the router is
  built). `UserAdminDeps.roster_query_model` adds the app's own filters (keksdose's plan, privacy
  mode, created and last-login ranges) to `GET /admin/users` alone, as query parameters, and
  hands the instance to `RosterStore.page(…, filters=)` through `AdminScope.roster(…,
  filters=)`; a model naming a kit parameter (`limit`, `q`, …) is a `ValueError`. `filters` is
  passed only where the app has the model, so a store or scope without the parameter keeps
  working; `SqlRosterStore` and `InMemoryRosterStore` take it and ignore it, and a
  `SqlRosterStore` subclass applies it in `filter_clause(filters)`. Without them the summary is
  `{active_admins}` and the query the kit's, as before.

* **auth (keksdose's erasure):** `AuthHooks.erasure_identifiers(user)` adds the app's own strings
  for the person to the kit's when an erasure anonymises the feedback (keksdose's
  `legacy_display_name`, which older report stamps hold); `erasure_identifiers(…, extra=)` takes
  them under the same rules. `purge_files` says its keys are bare (`object_key(key)` is the path).

* **auth (keksdose's KG-5):** `AccountPolicy.mail_date` (`(day, locale) -> str`, default
  `mail_date`) writes a mail's `{date}`, the deletion mail's erasure day: keksdose writes it as a
  sentence does ("6. November 2026"), never numerically.

* **auth (Kurvenschmiede's review of 0.32.0.dev3):** an app's `mail_texts` table for `invitation`
  or `group_invitation` stands for `invitation_account` or `group_invitation_account` too, unless
  the app names that kind itself; before, the existing account's invitation kept the kit's words.

* **auth (keksdose's KG-1): two-factor sign-in**, keksdose's rules exactly. With
  `AuthDeps(two_factor=…, secret_seal=…)` (one without the other is a `ValueError`) the router
  mounts `POST /auth/login/2fa {challenge_token, code}` and `POST /auth/me/2fa/setup {password}`,
  `/enable {code}` and `/disable {password, code}`. `/login` answers an account with 2FA on
  with `{requires_2fa: true, challenge_token}` before a forced password change; the code step
  checks active, still on, readable, unspent, the code (its step spent under the row's lock),
  then the forced change, then the session on the shared computer the sign-in chose. The setup
  takes the password every time and keeps the new secret pending beside the live one until a
  code confirms it (charged to the password-check window); switching off takes the password and
  a live code, or the password alone for a secret this server cannot open. A passkey sign-in
  counts as both factors; `/auth/me` answers `totp_enabled` from the store. The ports
  `TwoFactorState`, `TwoFactorStore` (`state(user_id, *, lock=False)`, `save`) and `SecretSeal`;
  `AccountService(two_factor=, secret_seal=)` with `login_two_factor`, `begin_two_factor`,
  `enable_two_factor` and `disable_two_factor`; the result `TwoFactorChallengeIssued`; the
  bodies `TwoFactorLogin`, `TwoFactorSetupRequest`, `TwoFactorConfirm`,
  `TwoFactorDisableRequest` and the answer `TwoFactorSetup {secret, otpauth_url}`; the codes
  `two_factor_invalid` (400: wrong, malformed and replayed alike), `two_factor_unavailable`
  (503: a key missing or no longer opening the secret) and `two_factor_not_pending` (404).
* **auth, user_admin (Marcel 2026-11-14): backup codes and an admin reset** for the second
  factor. Switching it on answers ten backup codes once (`TwoFactorEnabled {backup_codes}`), kept
  as digests in `TwoFactorState.backup_codes` (`TwoFactorColumns.totp_backup_codes`, JSON); each
  signs in once at `/auth/login/2fa` in the same `code` field (up to 32 characters now), spending
  its challenge too. `GET /auth/me/2fa` answers `{enabled, backup_codes_left}`; `POST
  /auth/me/2fa/backup-codes {password}` makes a new set (`409 two_factor_not_enabled` while off).
  `POST /admin/users/{id}/two-factor-reset` (with the store): another account's second factor
  off, acknowledged, never one's own (`self_action`), logged as `AdminAction.TWO_FACTOR_RESET`,
  the account told by `AccountMailText.TWO_FACTOR_RESET_NOTICE` (`two_factor_reset_notice`, seven
  languages); the roster's `totp_enabled` reads the store. Helpers `new_backup_codes`,
  `backup_code_digest`, `backup_code_spent`, `BACKUP_CODE_COUNT`, `BACKUP_CODE_ALPHABET`.
* **auth.seal (the `seal` extra, `cryptography>=42`):** `SecretBox(keys, *, label=…)`, keksdose's
  `secret_box` lifted: AES-256-GCM, `enc:v1:` values bound to their row by the AAD
  (`totp_secret_aad`, `totp_pending_secret_aad`, keksdose's bytes), several keys newest first,
  never a plaintext fallback; `SecretKeyMissingError` and `SecretUnreadableError` under
  `SecretSealError`. keksdose's stored values open with `label=b"keksdose.secret_box.v1"`.
* **auth (0.32):** `new_totp_secret()`, `totp_uri(secret, *, account, issuer)` (pyotp's
  `provisioning_uri` byte for byte) and `totp_code(secret, *, now)`, the code an authenticator
  shows, for tests.
* **auth.sql:** `TwoFactorColumns` (`totp_enabled`, `totp_secret`, `totp_pending_secret`,
  `totp_last_step`) on the account model and `SqlTwoFactorStore`, which locks the row `FOR
  UPDATE` where the kit asks. **auth.testing:** `InMemoryTwoFactorStore`,
  `check_two_factor_store` and `totp_code`.

* **auth.router (Kurvenschmiede's gap 1):** `install_account_layer(app, deps)` and the
  placeholders `app_current_user`, `app_admin` and `app_account_service` (the first two take the
  kit's bearer scheme, so an app's route on them declares it in `app.openapi()`). An app's own routers
  are made when their module is imported, before its `AuthDeps` exist, so they could not call
  `current_user(deps)`; they depend on the placeholders, and the install binds them through the
  app's `dependency_overrides` (and keeps `deps` on `app.state.account_deps`). Unbound, a
  placeholder raises a `RuntimeError` naming the missing call.
* **auth.router (Staunlabor's feedback pilot):** `app_feedback_actor`, the signed-in account as
  the feedback router's `FeedbackActor` (admin by `policy.admin_role`, the name by `full_name`):
  `FeedbackDeps(actor=app_feedback_actor)`. A module-level dependency, where a closure over
  `current_user(deps)` under `from __future__ import annotations` silently dropped the feedback
  routes from `app.openapi()`; the README says so.
* **user_admin (Kurvenschmiede's G13):** `UserAdminHooks.to_rows(users)`, a page's roster rows at
  once (one per account, in order; a `ValueError` otherwise), so the app reads its own columns in
  one query instead of one per row. It wins over `to_row`; a single action's row is a batch of
  one.
* **auth (Kurvenschmiede's gap 2):** `AccountMailText.GROUP_INVITATION` (`group_invitation`, sent
  under the `invitation` kind): an invitation whose `invitation_group` answers a name is mailed
  in the kit's own words naming the group, in seven languages; one without a group gets the
  general invitation as before.
* **objects (keksdose):** `purge_objects(..., object_key=None)`: the keys are the app's names for
  its files (keksdose's `s3://bucket/<key>` locators, a local path) and `object_key` maps each to
  the store's key; what the purge answers and logs stays in the app's names.
* **auth (Kurvenschmiede's ui-kit dev.2 run):** `InvitationAccepted.group` (`InvitationGroup`:
  `id`, `name`), what `invitation_group` names, in `POST /auth/invitations/accept`'s answer, so
  ui-kit 0.65's page says what the account joined; `None` without the hook or a group.
* **auth, user_admin (keksdose's KG-7):** `AuthHooks.sessions_ended` and
  `UserAdminHooks.activating` may answer a mapping: its counts join the detail of the admin's
  `deactivate`, `password_change_require` and `reactivate` rows (keksdose's
  `revoked_api_token_count`, `live_api_token_count`). `AccountService.end_sessions_noting(user,
  reason)` answers the count and the hook's mapping; `end_sessions` still answers the count.
* **auth (keksdose's KG-8):** `AuthHooks.deletion_requesting(user)`, after the kit's own checks and
  before a deletion request changes anything: a kit refusal it raises (keksdose's
  `household_has_members`) refuses the request with nothing deactivated, ended, mailed or logged.
* **auth (keksdose's KG-2):** `AuthHooks.bind_anonymous(user)`, the app's binding on a signed-out
  path that names an account (a reset, a verification or an address change's link, the forced
  change's challenge, and the sign-in itself, by password or passkey, before the challenge's
  `challenge_extras`), called as soon as the account is loaded and before any other hook reads
  under it (keksdose's key wraps are FORCE row-level security on the current user).
* **auth (keksdose's KG-4):** `AuthHooks.invitation_accepting(user, invitation)`, before an existing
  account's accept spends anything: a kit refusal refuses it (keksdose refuses a registration
  invitation for an existing account, a budget invitation passes). Which invitations the admin's
  list shows stays the app's store's: `listing()` answers the kinds the admin manages.
* **auth (keksdose's KG-5):** the invitation mails fill `{inviter}` (who invited, in the invitee's
  language's name order); an address that already has an account gets the `invitation_account` or
  `group_invitation_account` kind ("join" where a new address reads "register"), whose kit words
  are the general ones and which an app's own table words apart; the deletion mails fill
  `{privacy}`, `AccountLinks.privacy`'s link (default `/privacy`).
* **teams (Marcel 2026-11-14; Kurvenschmiede's teams, lifted): the opt-in teams module.** An
  app that mounts neither router and uses no mixin sees no change. `eifi1_server_kit.teams`:
  `TeamRole` and Kurvenschmiede's wire shapes field for field (`TeamOut`, `AdminTeamOut` with
  `grant_count`, `AdminTeamsResponse {teams, levels}`, `TeamMemberOut`, `TeamInvitationOut`,
  `TeamInvited`, `TeamIn`, `TeamMemberIn`, `TeamMemberRoleIn`); the port `TeamStore`, its rows
  and `team_scope` (a team invitation is the account layer's own, `{"team_id", "team_role"}` in
  its scope); `TeamsService` on Kurvenschmiede's rules (the version, a re-add as a role change,
  no row for no change, the manager's one-query reach, the system team a 404 everywhere, an
  unknown address invited into the team through `AccountService.create_invitation` and its
  open invitation sent again instead); `TeamHooks(deleting, member_added, billing_gate,
  refuse_address)`; `TeamAccountHooks` (`on_register`, `on_invitation_redeemed`,
  `invitation_group`, `invitation_scope`, `describe_invitation`, `group_names`), `join_team` (the
  invitee's `membership_add`) and `add_system_member` for a demo.
* **teams: the coded refusals** `TeamError(TeamErrorCode)`: `team_not_found` (404),
  `team_name_taken` (`name`), `team_changed` (`name`), `manager_named_by_admin`,
  `manager_kept_by_admin` (`email`), `manager_removed_by_admin` (409), in `CONTRACT_ERRORS`.
* **teams.router (the `fastapi` extra):** `teams_router(TeamsDeps)` at `/teams` — `GET`, and a
  manager's `POST /{id}/members`, `DELETE /{id}/members/{user_id}`, `POST
  /{id}/invitations/{inv}/resend`, `DELETE /{id}/invitations/{inv}` behind the app's
  `demo_guard("teams")` — and `teams_admin_router(TeamsDeps)` at `/admin/teams` — `GET` with the
  levels, `POST` (201), `PATCH` (`If-Match` optional), `DELETE` (204, an optional
  `ActionConfirmation` body), and `POST`, `PATCH`, `DELETE` on members.
* **teams.sql (the `sql` extra):** `TeamColumns`, `TeamMemberColumns` and `TeamInvitationColumns`,
  Kurvenschmiede's tables column for column (Alembic's comparison finds no change);
  `SqlTeamStore`; `SqlTeamInvitationStore`, which writes a scope's team into `team_id` and
  `team_role` (Kurvenschmiede's `TeamInvitations`, lifted). **teams.testing:**
  `InMemoryTeamStore` and `check_team_store`.
* **auth (for the teams):** `AccountService.create_invitation(…, scope=, detail=)`: a scope the
  caller decided, stored past the `invitation_scope` hook, and more detail on the `invite` row;
  without them nothing changes. **user_admin.ports:** `DeletedGroupNames`
  (`deleted_group_names(ids)`, the name a `group_delete` row kept), on `SqlAdminActionLog` and
  `InMemoryAdminActionLog`.

* **feedback.sql (Kurvenschmiede's review of 0.32.0.dev4):** `SqlAttachmentStorage.keys_in_use(keys)`,
  the keys an upload row of a living account still holds. An erasure's keys count what the
  reports name, not the uploads, so the same bytes another person uploaded and has not filed
  yet would lose their content-addressed object; an app's `AuthHooks.purge_files` asks it
  before `purge_objects` (README, "Adopting the feedback and translation review tables").

* **auth (keksdose's review of 0.32.0.dev4): `AuthHooks.observe(event, outcome)`**, so an app
  counts its sign-in funnel again (keksdose's `keksdose_auth_events_total(event, outcome)` and
  its Grafana panel): the answers fold reasons into one code on purpose, and the other hooks
  never see a refusal. The service tells the observer every decision of the signed-out flows
  and the refresh, once, at the flow's end: the new `AuthEvent` (`eifi1_server_kit.auth`, a
  `StrEnum`: `register`, `login`, `login_2fa`, `login_set_password`, `passkey_login`,
  `refresh`, `password_reset_request`, `password_reset_check`, `password_reset_confirm`,
  `email_verify`, `email_change_confirm`, `invitation_check`, `invitation_accept`) and a short
  stable outcome — `ok`, the internal reason where the answer is one code (`unknown_email`,
  `bad_password`, `inactive_user`; `invalid_code`, `replayed_code`, `backup_code`; `sent`,
  `send_failed`, the reset request's only trace of a failed mail), otherwise the refusal's code
  (`throttled` for a 429) — never an address, an id or a token. Synchronous, as a metric
  counter is; whatever it raises is logged at WARNING on `eifi1_server_kit.auth`, naming the
  event, and changes no answer. The reset request tells it after its floor on every path. The
  README's table lists every event's outcomes. Without it nothing changes.

### Changed

* **user_admin (keksdose's move onto the admin router):** `POST
  /admin/users/{id}/password-change` refuses a deactivated account with `409 account_inactive`,
  the admin mails' refusal, before anything else: nothing changes, no session ends, no row is
  logged. It allowed it before (the requirement waited for the return); keksdose refuses it.

* **user_admin (keksdose's move onto the admin router):** the `reviewer` row's detail is the
  account's scope before and after, `{"from": {"locales", "areas"}, "to": {"locales", "areas"}}`
  (`locales` a list, `[]` for none; `areas` a list or `None`), where it was `{"locales",
  "areas"}`, the new scope alone. Rows written before keep the old shape; ui-kit 0.65's log reader
  reads both.

* **auth (keksdose's KG-11):** `POST /auth/logout` carries the app's `demo_guard` ("signing out
  everywhere"), as the password, address, passkey, deletion and export routes do; a demo still
  ends its own session (`DELETE /auth/sessions/current`).
* **auth:** 0.31's `{group}` in an app's own `invitation` table: a group invitation is its own
  mail now, so an app that words it itself names `group_invitation` in `AuthDeps.mail_texts`.
* **auth (Kurvenschmiede):** an admin's invitation whose body names no `locale` is written in
  the inviting admin's language, not the schema's `de-CH`; a body that names one wins, and an
  admin with no language of their own still gets the default.

### Fixed

* **auth (Staunlabor's review of 0.32.0.dev4):** an erasure that leaves stored files and finds
  no `AuthHooks.purge_files` logs a **WARNING** naming the hook, where it logged INFO: an app
  with feedback files and no hook kept the erased person's files without noticing. Set the hook
  (`objects.purge_objects`) wherever the account layer runs beside feedback attachments.

* **auth.sql (keksdose's review of 0.32.0.dev3):** every nullable JSON column of `auth.sql`, and
  so of `teams.sql`, writes `None` as SQL `NULL` rather than JSON `null`, as `feedback.sql`'s
  already did: an invitation without a scope was stored as JSON `null`, so an app's
  `scope IS NULL` (its RLS policy) missed the kit's own rows.

### Documentation

* **README (keksdose's KG-6):** `password_changing`'s extras ride on both the voluntary and the forced
  change's answer, and the hook may refuse with the app's own exception, which the app's handler
  answers (keksdose's `wrap_required`); a test pins it.

## [0.31.0] (2026-11-14)

server-kit 0.31.0: what the first two apps on the account layer found (Kurvenschmiede's move
inventory, Staunlabor's 0.30 adoption), the purge race, the daily jobs as the scheduler's
routes, and the feedback's and the verdicts' ready tables. A **minor** with **one breaking
change** (the erase hook is told who erased, a 0.30 hook no app had written yet). The reset
request no longer tells by its time whether an account exists (Kurvenschmiede's audit F29):
**no app deploys the kit's account routes on an older version.** No 0.29/0.30 Protocol gains a
method and no `[sql]` table a column; the feedback and review tables are new.

### ⚠ BREAKING CHANGES

* **auth:** `AuthHooks.erase` is called as `erase(user, *, actor_id)` (G1): the admin who erased,
  `None` for the `after_days` job. A 0.30 hook taking the account alone fails with a
  `TypeError` at the first erasure; add the keyword. No app had written the hook yet.

### Added

* **auth (security):** `AccountPolicy.answer_floor` (`timedelta`, default 3 s): how long
  `POST /auth/password-reset/request` takes at least, account or not; `AuthDeps.timer` and
  `AccountService(timer=)` (`time.monotonic` by default), the clock it is measured on, which a
  test fakes with `sleep`.
* **auth:** `AuthHooks.on_email_changed(user, old, new)` (G4): an address change was confirmed,
  called after the switch and after the new address's open invitations attached
  (Kurvenschmiede moves the shares waiting for the old address there). A refused confirmation
  calls nothing.
* **user_admin.ports:** `AccountLogScrub` (`scrub_account(user_id)`, optional, runtime-checkable,
  like 0.30's `AcceptedInvitations`; G2): the erasure also clears `target_email` on every log row
  about the account, so a row written before an address change loses the earlier address too.
  It runs before the account's row is deleted (`[sql]`'s log keys are `SET NULL`).
  **auth.sql:** `SqlAdminActionLog.scrub_account`; **auth.testing:**
  `InMemoryAdminActionLog.scrub_account`; **user_admin.testing:** `check_account_log_scrub(log,
  *, actor_id, user_id, other_user_id)`. An app's own log without it is scrubbed by address, as
  in 0.30.
* **user_admin.ports:** `AdminActionsByEmail` (`page_by_email(*, target_email, target_user_id,
  limit, offset)`, optional, runtime-checkable; G9, Kurvenschmiede): `GET /admin/actions` takes
  `?target_email=` (trimmed and lower-cased, combinable with `target`), so an invitation's rows,
  which name an address and no account, can be found. **auth.sql:**
  `SqlAdminActionLog.page_by_email`; **auth.testing:** `InMemoryAdminActionLog.page_by_email`.
  An app's own log without it answers that query with `501`; 0.29's `page` is unchanged.
* **auth (G7, Kurvenschmiede):** `AuthHooks.invitation_creating(admin, body, existing, scope)`,
  before an admin's invitation is stored: the account that already has the address (or `None`)
  and the scope `invitation_scope` answered; a kit refusal refuses it, with nothing stored,
  logged or sent (Kurvenschmiede refuses an address with an account, `email_taken`). And
  `AccountPolicy.reuse_open_invitations` (default off): an invitation to an address with an
  open one of the same role and scope sends that one again (a new link, 14 more days,
  `invite_resend`) instead of adding a second row.
* **auth (G5/G6, Kurvenschmiede):** `AuthHooks.invitation_group(invitation) -> GroupRef | None`:
  the group an invitation is for (a team). Its `id` goes on the invitation's `invite`,
  `invite_resend` and `invite_revoke` rows (`target_group_id`), its `name` into the invitation
  mail's new `{group}` placeholder (empty without a group). The kit's own invitation text names
  none; an app's own table (`AuthDeps.mail_texts`) may ("you are invited to the team {group}").
* **objects (the purge race; Kurvenschmiede's flaky 404):** `purge_objects(...,
  spare_written_within=None, now=None)` and `PURGE_SPARE_RECENT` (5 minutes). With
  content-addressed keys (keksdose's and Kurvenschmiede's `<sha12>.<ext>`) two rows share an
  object, and the erasure's and a deleted comment's shared-key check runs inside the
  transaction while the delete runs after the commit: a byte-identical upload committed in
  between lost its file. Such an upload writes the object again, so a purge that spares files
  written within the span keeps it, logs it, and leaves it to the app's orphan sweep. **On by
  default** (Marcel, 2026-11-14: an app that forgot a switch would keep losing files); see
  **Changed**.
* **auth.jobs** (`fastapi` extra): `account_jobs_router(AccountJobsDeps(token, prune,
  erase_due=None, retention=ACCOUNT_ROWS_RETENTION))`, the account layer's daily jobs as the
  scheduler's routes behind the jobs token: `POST /ops/accounts/daily` (the due `after_days`
  erasures, then the prune of rows done with for 30 days — an ended session's IP address and
  browser among them), `/prune` and `/erase-due`. The app hands it its two jobs (its own
  transactions); the kit fixes the retention, the order and the answer. One Cloud Scheduler
  job a day runs it. With `sweep_uploads` the same call sweeps the feedback's uploads nothing
  named for a day (`UPLOAD_WAIT`; `SqlAttachmentStorage.prune`), also `/sweep-uploads`: a file
  the purge spared ends there.
* **auth (Staunlabor's pilot):** `AuthLimiters(requests=REQUESTS_PER_IP)`, one window per IP
  over every route of `auth_router`, `invitations_admin_router` and `user_admin_router`
  (600 a minute; `account_request_window(deps)`, the dependency they carry): `/me`, the
  sessions, the passkey sign-in's begin and the admin's lists had none of their own. A flood
  guard beside the routes' own windows; `requests=None` leaves it out for an app that budgets
  the routes itself (Staunlabor's `include_router(dependencies=...)`).
* **`feedback.sql` and `translation_review.sql`, the feedback's and the verdicts' ready tables and
  stores** behind the existing `sql` extra (Marcel, 2026-11-13: everything that is the same in
  every app goes into the kits). Declarative mixins (`FeedbackColumns`, `FeedbackReplyColumns`,
  `FeedbackCommentColumns`, `FeedbackVoteColumns`, `FeedbackAttachmentColumns`,
  `TranslationReviewColumns`) on the pattern of `auth.sql`: foreign keys follow
  `__accounts_table__` (and `__feedback_table__`), constraints are unnamed for the app's naming
  convention, every instant is a `UtcDateTime`. The stores implement every port of
  `feedback.ports` (`SqlFeedbackRepository` with the public repository,
  `SqlFeedbackReplyStore`, `SqlFeedbackCommentStore`, `SqlFeedbackVoteStore`, `SqlPeopleLookup`,
  `SqlAttachmentStorage`) and `translation_review.ports` (`SqlTranslationReviewStore`); every
  write flushes and none commits. The existing contract suites pass against them on SQLite and,
  opt-in, on PostgreSQL (`tests/test_sql_on_postgresql.py`, with `EIFI1_TEST_POSTGRES_URL`).
  No protocol changed.

### Changed

* **auth (security, Kurvenschmiede's audit F29):** the reset request no longer tells by its time
  whether an account exists. Its mail moved from `later()` (which a function-scoped unit of
  work ran inside the request, so an existing account answered a provider's round trip later)
  to `commit_now()` and an inline send bounded by the time left to `answer_floor`; every path,
  the absent, deactivated and demo accounts' too, commits and answers when the floor has passed
  since the windows were charged. A `429` still answers at once (the windows key on the IP and
  the typed address). The send stays before the answer, so Cloud Run's request-based CPU does
  not starve it; one still running at the floor is cut and logged at ERROR. An app's tests that
  call the route on the real clock now wait 3 s each: pass a fake `AuthDeps.sleep`, or
  `answer_floor=timedelta(0)`.
* **auth:** what `AuthHooks.on_deletion_requested` and `on_deletion_withdrawn` answer is the
  `deletion_request` / `deletion_cancel` row's `detail` (G3), through `audit_detail`; `None` or
  `{}` writes none, as before. Both rows are now written after their hook (0.30 wrote them
  first), and `on_deletion_withdrawn` may answer a mapping. The extras are held to the log's
  rule (ids, counts, flags, short tokens): a sentence there is an `AuditDetailError`, as
  everywhere in the log.

* **user_admin (G8, Staunlabor):** `AccountPolicy.invitable_roles` no longer limits the role
  change: `AdminPolicy.grantable_roles` is `grantable`, else every role but the reviewer role, and
  an invitable role need only be grantable or the reviewer role (a subset, checked when the
  router is built; 0.30 wanted the same list). "Invite members, promote an admin later" needs no
  `grantable` of its own; an app that set `invitable_roles` to narrow the role change sets
  `grantable` too.
* **user_admin.testing:** `check_roster_store`'s roles default to `"ADMIN"`, `"MEMBER"` and
  `"REVIEWER"`, as `auth.testing`'s since 0.30 (a role column with a CHECK refused the old
  lower-case ones).
* **mail:** `ConsoleMailer` logs at `WARNING` by default (was `INFO`, which uvicorn's logging
  leaves out); `level=` sets another.

* **objects:** `purge_objects` spares a file written in the last 5 minutes by default
  (`spare_written_within=PURGE_SPARE_RECENT`), asking each key's age first: one listing more
  per key, and a file a racing upload names stays for the orphan sweep. `spare_written_within=None`
  removes at once, as before — for keys no two rows share (kastlan's `<uuid>_<sha12>`) or a
  store that cannot list.

### Documentation

* **README:** the reset request's floor beside "The work after the commit", and the test app's
  fake `sleep` in "Adopting the account layer".

## [0.30.0] (2026-11-13)

server-kit 0.30.0: the admin half of the account layer (docs/auth-harmonization.md §12.3–§12.6,
docs/user-admin-harmonization.md §3–§6, Marcel 2026-11-13: the admin goes into the kits too),
the erasure, a demo's fixed-end session, and the gaps Staunlabor's 0.29 pilot found. A
**minor** with **one breaking change** (the console mailer's default); everything else is
additive for 0.29: no 0.29 Protocol gains a method, no `[sql]` table a column, so an app's 0.29
migration needs nothing new. Staunlabor adopts it first, Kurvenschmiede moves onto the account
layer with it.

### ⚠ BREAKING CHANGES

* **mail (security):** `ConsoleMailer` logs only the kind by default — no address, no link, no
  body: on a deploy without mail its lines reached the hosted log for 30 days with reset and
  verification links in them. `ConsoleMailer(show_content=True)` logs them as before, for local
  development. The admin's shown-once link on the console (auth §12.5 item 11) is in the
  answer and unchanged.

### Added

* **user_admin (layer 2):** `user_admin_router(UserAdminDeps(...))` (`user_admin.router`, the
  `fastapi` extra) on the app's `AuthDeps`: its stores, `current_user` and, unless the app
  passes its own, `admin_guard`, on the router. `GET /admin/users` (the roster with
  `summary.active_admins` and `levels`), `POST /admin/users/{id}/active`, `POST …/role` (or
  `PUT …/roles` with `role_sets`), `POST` and `DELETE …/password-change`, `POST …/mail`,
  `PUT …/reviewer` (with `AdminPolicy.review_locales`), `POST …/erase` (operator mode only),
  `GET /admin/actions`, `GET /admin/attention`, `GET /admin/mail` (`{mail_backend}`, before any
  mail) and `POST /admin/mail/test`. Over `UserAdminService`, `AdminPolicy`, `UserAdminHooks`
  (`to_row`, `attention`, `confirmation`, `role_changing`, `activating`, `group_names`) and
  `ADMIN_ACTIONS` (`user_admin.service`; `AdminPolicy.app_actions` adds an app's own actions' levels to the
  roster's, Kurvenschmiede's `transfer` and `plan`), on layer 1's rules. The kit settles where the apps
  differed: no change writes no row; the refusals in the order account, self, account-wide,
  last admin, confirmation; a demo target is `demo_refused`; deactivating ends every session
  and clears nothing else; reactivating withdraws a pending deletion (`deletion_cancel`, then
  `reactivate`); a forced password change ends every session; the admin's mail refuses an
  inactive account and a verified address's verification, is charged to the recipient's
  window, and logs `{sent}`.
* **user_admin.scope:** `AdminScope` (§12.4: which accounts an admin sees and acts on, their
  roles as one or a set, the grantable ones, the last-admin count, the account-wide refusal,
  the log's fields) and `GlobalScope`. A company scope is the app's (kastlan's, later); the
  kit's tests run a company-scope fake through the same router.
* **user_admin.ports:** `RosterStore` (`page`, `counts` → `RosterCounts`,
  `deletion_requested`) and `AcceptedInvitations` (`forget_accepted`, optional), new protocols
  beside 0.29's. **auth.sql:** `SqlRosterStore` and `SqlInvitationStore.forget_accepted`, over
  the tables as they are. **auth.testing:** `InMemoryInvitationStore.forget_accepted`.
  **user_admin.testing** (new): `InMemoryRosterStore`, `check_roster_store`,
  `check_accepted_invitations`.
* **The erasure** (user-admin §6.4): `AccountService.erase(user, *, actor_id, feedback=None)`
  (the app's `AuthHooks.erase` hook, the feedback through `erase_author`, its files to the new
  `AuthHooks.purge_files` after the commit, the accepted invitations forgotten, the log
  scrubbed, the sessions and links ended, an `erase` row, the row deleted);
  `AccountService.erase_if_due(user_id, *, feedback=None)` and
  `user_admin.erase_due_accounts(ids, erase_one)` → `ErasureRun` for the `after_days` job, one
  account per transaction.
* **auth:** `AccountService.start_session(user, *, expires_at, refresh=False,
  shared_device=False, ip=None, device=None)` → `StartedSession` (auth §12.6): a session with a
  fixed end for an app's demo, its access token living to that end, a refresh token only when
  asked, which never moves the session past it. `AccountService.end_sessions(user, reason)` and
  `send_account_mail(user, kind)`.
* **auth:** `AccountPolicy.invitable_roles` (Staunlabor's pilot; `None`: unchecked, as in
  0.29): an invitation naming another role is `422 role_not_grantable`, and the admin's role
  change gives the same roles. `AuthDeps.offered_locales` (`None`: unchecked): the sign-up's,
  the invitation's and the profile's locale is one of the app's, one 422 for the three;
  `RegisterRequest` and `InvitationCreate` gain `ProfileUpdate`'s `offered_locales` knob.
* **auth:** `AuthLimiters(mail_test=MAIL_TEST_PER_ACCOUNT)`, the test mail's window (3 in 10
  minutes per admin).
* **user_admin:** `AdminActionPage[RowT]` (`{actions, total}`), `AdminActionRow.target` (a
  `PersonRef`, default `None`), `ReviewerResult`, `MailBackendInfo`, `ErasureResult`.
* **user_admin:** `AccountErrorCode` gains `user_not_found` (404), `role_not_grantable` (422),
  `reviewer_is_admin`, `account_inactive`, `email_already_verified` and
  `deletion_not_requested` (409). The ui-kit's words come in ui-kit 0.64; `account_inactive` is
  in its union already and is now the admin mail's answer.

* **auth.sql:** `UtcDateTime` is public (the private `_UtcDateTime` stays as an alias), and
  `alembic_render_item(type_, obj, autogen_context)` goes into an app's `env.py`, so
  `alembic revision --autogenerate` writes `sa.DateTime(timezone=True)` instead of the kit's
  private type without an import (Staunlabor's pilot).
* **auth.sql:** `prune(*, before, now=None) -> int` on `SqlSessionStore` (ended sessions, with
  their IP and device), `SqlOneTimeTokenStore` (expired links), `SqlInvitationStore` (expired
  or revoked, never accepted) and `SqlPasskeyStore` (spent challenges), and
  `prune_account_rows(...) -> AccountPrune` for a scheduled job. A `before` after `now` is
  refused: a row not yet expired is in use, and an unexpired spent challenge is what stops a
  replay. On the store classes only; the ports keep no prune.
* **auth.jwt_signer** (`[jwt]` extra, PyJWT ≥ 2.10): `JwtSigner(secret)`, the ports' signer
  ready-made — HS256 only, `exp` required, `alg: none` and other algorithms refused, `verify`
  answers `None` on every failure.
* **auth.bcrypt_hasher** (`[bcrypt]` extra, bcrypt ≥ 4): `BcryptHasher(rounds=12)`; `verify`
  is `False` for a password over 72 bytes, a broken hash or an unencodable password, never a
  500; `hash` refuses over 72 bytes (`ValueError`) instead of hashing the first 72.
* **dev_switch:** `origin_is_local(url)`, the site's half of "is this a deployment?" beside
  `database_is_local` (an unparsable URL is not local; `.home.arpa` is).
* **auth.passkeys:** `rp_id_fits(rp_id, origin)`; `RelyingParty` logs one warning when its RP id
  does not fit an origin and builds as in 0.29 (a LAN dev server keeps starting; its passkeys
  fail in the browser).

### Changed

* **auth:** `SessionsEndedReason` gains `PASSWORD_CHANGE_REQUIRED`: an app's exhaustive `match`
  on the reason adds the case (keksdose's `sessions_ended` hook is the one that matches today).
* **auth:** a signed-in request and the sessions list also refuse a session row whose
  `expires_at` has passed (the policy's own check agrees for every session the kit starts and
  refreshes; it makes `start_session`'s end hold on the server).
* **auth.testing:** the contract suites' role defaults are the policy's upper-case `"ADMIN"` and
  `"MEMBER"` (were lower-case); a store relying on the old defaults passes its roles.

### Documentation

* **README:** "`eifi1_server_kit.user_admin` — layer 2: the admin routes": mounting it in the
  global scope, the routes with their codes, what the kit settles, the erasure and its job,
  the demo's `start_session`, what an app on `[sql]` gets (no table, no column: the 0.29
  migration needs nothing), and what stays app-side. The mail section: `show_content=True` for
  local development.
* **README:** "Adopting the account layer", from Staunlabor's pilot: mounting, the stores, the
  migration, and the unit of work's `Depends(..., scope="function")` — without it FastAPI 0.162
  commits after the answer, and a failed commit looks like success; a request budget on the
  account routes through `include_router(dependencies=...)`.
* **auth.sql:** the admin log's group columns and the links' extra index, as 0.29 fixed them.

## [0.29.0] (2026-11-13)

server-kit 0.29.0: the account layer (docs/auth-harmonization.md §12, Marcel 2026-11-13: the kits take sign-in,
sign-up and the account over completely). A **minor**: new modules and names, **nothing
breaking** (every change to an existing name is additive). Staunlabor is the first app on it.

### Added

* **auth (layer 2):** `auth_router(AuthDeps(...))`, `invitations_admin_router(...)` and the
  dependencies `current_user(deps)`, `admin_guard(deps)` and `account_service(deps)`
  (`auth.router`, the `fastapi` extra), over `AccountService` (`auth.service`), which runs
  every account flow over the app's ports: register, login with the forced change's
  challenge, set-password, refresh, logout everywhere, this session and the sessions list,
  `/me` and its PATCH, the password change, the address change, verification, the reset,
  invitations (check, accept, and the admin's list, create, re-send, revoke), the deletion
  request and its terms, the export, and passkeys. `AccountPolicy`, `AccountLinks`,
  `AuthHooks` (the six seams of §12.2 as optional coroutines, answered per request) and
  `SessionsEndedReason`. The kit settles what the apps' copies did differently (§12.5): session
  rows and a `sid` in both tokens; sign-up checks the invitation, then the gate, then
  `email_taken`; every account mail after the commit (`AfterCommit.commit_now` then send where
  the answer reports `sent`, `later` otherwise); a code on every refusal; a limit on every
  anonymous redemption, on the refresh and on every signed-in password check; a forced change
  and a reset end every session, and a reset also verifies the address; only open, unexpired
  invitations attach at an address confirmation; passkeys usernameless with user verification
  required, each challenge answered once.
* **auth:** the account mails in seven languages (`auth.mails`: `AccountMailText`,
  `ACCOUNT_MAIL_TEXTS`, `ACCOUNT_MAIL_KINDS`, `ACCOUNT_MAIL_VALUES`, `account_mail_texts`,
  `mail_date`), lifted from Kurvenschmiede's with the app's name as `{app}`; an app may replace
  a kind (`AuthDeps.mail_texts`), checked when the router is built.
* **auth:** the passkey ceremonies over py_webauthn (`auth.passkeys`: `RelyingParty`,
  `registration_options`, `authentication_options`, `verify_registration`,
  `verify_authentication`, `PasskeyCheckError`, …), behind the new **`passkeys` extra**
  (`webauthn>=2.0.0`), imported only when a ceremony runs.
* **auth:** the routes' wire shapes: `SetPasswordRequest`, `PasswordChangeRequest`,
  `TokenRequest`, `PasswordResetRequest`, `PasswordResetConfirm`, `PasswordResetState`,
  `EmailVerificationStatus`, `EmailChangeState`, `EmailChangeConfirmed`, `InvitationCheck`,
  `InvitationAccepted`, `SessionInfo`, `DeletionTerms`, `DeletionResult`, and the passkey
  shapes; **user_admin:** `InvitationIssued` (the link on the console only, as `MailResult`).
* **auth:** `AuthErrorCode` gains `not_signed_in`, `admin_required`, `password_unchanged`,
  `password_change_not_required`, `email_unchanged`, `email_change_not_pending`,
  `mail_not_sent`, `passkey_refused`, `passkey_registration_refused`, `passkey_not_found`,
  `session_not_found`, `invitation_not_found`, `invitation_closed` and
  `invitation_scope_invalid` (the ui-kit's words follow); `AuthError(..., headers=)`.
* **auth:** `AuthLimiters` gains `redeem` and `refresh` (per IP), `password_check`,
  `email_change` and `export` (per account), keksdose's numbers (`REDEEM_PER_IP`,
  `REFRESH_PER_IP`, `PASSWORD_CHECK_PER_ACCOUNT`, `EMAIL_CHANGE_PER_ACCOUNT`,
  `EXPORT_PER_ACCOUNT`); the old windows and constructor are as they were.
* **auth.ports:** the ports the account layer runs on, each app's adapters or the `sql`
  extra's stores: `AccountRow` (``is_demo`` and the ``iat`` cut-off optional), `UserStore`
  (with `count_active(*, role)`, the last-admin rule's count), `SessionRow`/`SessionStore`
  (0.27's rows), `OneTimeTokenRow`/`OneTimeTokenStore` (reset, verification, address change),
  `InvitationRow`/`InvitationStore` (the scope opaque), `PasskeyRow`/`PasskeyStore` (one use per
  challenge), `AdminActionRowView`/`AdminActionLog`, `AfterCommit` (`later`, `commit_now`),
  `TokenSigner` and `PasswordHasher`, with the orders, defaults and edges each promises.
* **auth.sql** (decision C, Staunlabor): the account tables as SQLAlchemy declarative mixins
  (`users`, `user_sessions`, `one_time_tokens`, `invitations`, `passkeys` with the spent
  challenges, `admin_actions`) and the stores over them, plus `SqlAfterCommit` (the work runs
  after the session's commit, dropped on a rollback), behind the new **`sql` extra**
  (`sqlalchemy[asyncio]>=2.0.0`). An app with one role and the global scope inherits them, adds
  its columns and writes its own migration.
* **auth.testing** (Staunlabor): in-memory stores for every port, `InMemoryAfterCommit`,
  `FakePasswordHasher`, `HmacTokenSigner`, and a `check_*` contract suite per port that an
  app runs against its own adapters (each check fails on a store that breaks it); and
  `auth.soft_webauthn`'s `SoftAuthenticator` for passkey tests without a browser (user
  verification switchable), re-exported lazily.

## [0.28.0] (2026-11-13)

server-kit 0.28.0: the edge-token proof for the per-IP windows, ahead of the account layer
(Marcel, 2026-11-13: keksdose, Kurvenschmiede and Staunlabor get the fixes as soon as
possible). A **minor**: one new public name, **nothing breaking**; `client_ip` is unchanged.

### Added

* **limiter:** `vouched_hops(headers, *, trusted_hops, edge_header, edge_token) -> int`,
  keksdose's `trusted_hops()` (audit 2026-10-12 B-1) lifted with the header's name as a
  parameter. A Cloud Run backend's `run.app` URL is public, so a request that skips the edge
  gets ONE appended `X-Forwarded-For` entry; with three hops trusted the window keyed on an
  entry the caller wrote (Staunlabor measured 150 of 150 forged requests through the sign-in
  window). Only a request carrying the edge's secret header, set by Caddy (`header_up`),
  exactly once and equal in constant time, keeps every hop; any other counts one hop, the
  caller. Zero or one hop needs no proof; above one with no token configured it answers one
  and warns once per process (the safe error). The README shows the Caddy line and how to
  measure it after a deploy.

## [0.27.0] (2026-11-13)

server-kit 0.27.0: the backend half of round 0.62 (ui-kit 0.62) — Marcel, 2026-11-12/13: a
session started on a computer marked as shared ends on the server's own clock, and every
sign-out ends the session on the server. A **minor** with **one breaking change**
(`app_base_url` is required in every mail key). Per-app steps: ui-kit's `docs/adopt-0.62.md`,
the server-kit 0.27 section.

### ⚠ BREAKING CHANGES

* **notifications:** `MailMarker.idempotency_key(day, *, app_base_url)` and
  `QueueService(queue, port, *, app_base_url, limit=QUEUE_FLUSH_LIMIT)` require `app_base_url`.
  0.23 put the app's host into the Resend Idempotency-Key but left it optional, so a call site
  that forgot it silently brought back the collision between two apps on one Resend team. Left
  out it is Python's `TypeError`; `None` (a setting nobody set) is a `TypeError` saying the base
  URL is required, so a `QueueService` refuses it when it is built. The 0.22 key without the
  host is gone. The apps' code already passes it (keksdose `notification_queue_service.py`,
  kastlan `overdue_mail.py`; Kurvenschmiede uses neither); an app test that builds either
  without it must add it.

### Added

* **auth:** a shared computer's session ends on the server, 15 minutes idle or 4 hours. Chrome
  and Firefox restore a closed tab with its `sessionStorage`, so the tab storage alone does not
  end a shared session (kastlan's finding).
  - `SharedDeviceChoice`, mixed into `LoginRequest` and `RegisterRequest`: `shared_device`,
    false when the form leaves it out. An app adds it to its passkey finish.
  - A challenge carries the choice to the step that starts the session:
    `challenge_claims(..., shared_device=True)` and
    `two_factor_challenge_claims(..., shared_device=True)` write `SHARED_DEVICE_CLAIM`
    (`"shared_device"`), only when ticked; `shared_device_of(claims)` reads it back (anything
    but missing, null or false reads as shared, the shorter life).
  - `auth.sessions`: `SessionPolicy` (frozen; `access_lifetime` 24 h, `refresh_lifetime` 30 d,
    `shared_idle` 15 min, `shared_absolute` 4 h, `shared_access_lifetime` 5 min),
    `session_expired`, `session_expires_at`, `refresh_lifetime` and `access_lifetime`. A shared
    session ends `shared_idle` after its last refresh or `shared_absolute` after it started; a
    normal one `refresh_lifetime` after its last refresh. A shared access token lives at most
    5 minutes, so somebody at work refreshes about every five and stays in until the 4 hours,
    and a session left alone ends 10 to 15 minutes after its last request; a policy whose
    shared access token is not shorter than the idle limit is refused.
  - The README's auth section names the three call sites (minting a pair, `/auth/refresh`,
    every request) and the sign-out contract: the client revokes its own session
    (`DELETE /auth/sessions/current`) before it drops its tokens.
* **objects:** `exists(key)` and `check()` on the port and every backend, `ensure_bucket()` on
  `LocalObjectStore` and `S3ObjectStore` (keksdose's needs before it moves onto the store).
  - `exists` reads the object's metadata, never its bytes; `False` means absent and only that,
    a store that cannot say raises `ObjectStoreError`.
  - `check()` makes one cheap request for a readiness probe and raises unless the store is
    reachable and its bucket is there; it makes nothing. Cloud Storage lists at most one object,
    which `roles/storage.objectUser` allows.
  - `ensure_bucket()` is opt-in, for a development MinIO at the app's start; no save ever makes
    a bucket, and `GcsObjectStore` has none.
  - `ObjectStore` gains two members: an app's own implementation adds them (none of the three
    apps has one).

### Documentation

* Kurvenschmiede keeps its feedback in plain text and has no customers: the notes in
  `feedback`, `dev_switch` and `user_admin.audit` (and the README) no longer name its sealed
  titles or its CUSTOMER role.

## [0.26.0] (2026-11-12)

server-kit 0.26.0: one object store for the apps' stored files (Marcel, 2026-11-12:
Kurvenschmiede's feedback attachments move to an object store, and the store goes into the
kit). A **minor**: a new module and two new extras, **nothing breaking**; the base install is
unchanged.

### Added

* **objects:** one object store for the apps' files, lifted from keksdose's
  `invoice_file_store.py`.
  - `ObjectStore`: async `save(key, data, *, content_type=None)`, `read(key)`,
    `remove(key)` (raises on failure; a missing object counts as removed) and
    `list_objects(prefix="")` → `StoredObject(key, modified)`, in key order.
  - `LocalObjectStore(root)`: a file per key, written atomically, never outside the root.
  - `GcsObjectStore(bucket, *, client=None)`: Google Cloud Storage, keyless through Application
    Default Credentials (on Cloud Run, the runtime service account). Extra `gcs`
    (`google-cloud-storage>=3.0.0`).
  - `S3ObjectStore(bucket, *, endpoint=, access_key=, secret_key=, region=None)` or
    `(bucket, *, client=)`: S3-compatible through minio, keksdose's current path. Extra `s3`
    (`minio>=7.2.20`).
  - `purge_objects(store, keys, *, reason, concurrency=16)`: removes each key once with bounded
    concurrency, never raises, returns the keys it left.
  - Every failure is an `ObjectStoreError` (an `OSError`, the backend's error chained); a missing
    object on `read` is `ObjectNotFoundError`, also a `FileNotFoundError`, for the app's 404.
  - One key rule on every backend: at most 1024 bytes, `/`-parts of at most 255 bytes, no empty
    or dot-leading part, no backslash or control character. The app mints its keys; the store
    encrypts nothing and creates no bucket.

## [0.25.0] (2026-11-12)

server-kit 0.25.0: the backend half of round 0.61 (ui-kit 0.61) — Marcel, 2026-11-12:
Kurvenschmiede's feedback area works exactly like keksdose's. A **minor**: it adds a module of
public names, and **nothing breaking**. Per-app steps: ui-kit's `docs/adopt-0.61.md`, the
server-kit 0.25 section.

### Added

* **feedback:** a notice opens its reports as keksdose's do, through one link builder
  (`feedback.links`, lifted from keksdose's `feedback_notice_url`, `feedback_url` and
  `bundle_texts`). Kurvenschmiede and kastlan linked `?row=` alone, so the pages' `?ids=` set
  (ui-kit 0.59) never opened from their mails, and a status filter left on still hid the list
  under the opened row (keksdose live #500).
  - `feedback_inbox_href(ids)` for `feedback_received`: `/feedback?ids=123&row=123`, a crash
    bundle `/feedback?ids=7,8,9`.
  - `my_feedback_href(ids)` for a reply or a comment on the person's own report:
    `/my-feedback?ids=12&row=12`, a bundle `?ids=12,14`.
  - `public_feedback_href(ids)` for a report the person follows: one opens in
    `/all-feedback?row=12`, several in `/all-feedback?sort=updated`.
  - `feedback_notice_href(ids, *, mine)` picks between the last two, per recipient.
  - `ids` is one int or several, named once each in order, each a positive integer of at most
    2**53 - 1; past `FEEDBACK_LINK_IDS_MAX` (50) the link opens the bare list. A path by default;
    `app_base_url` makes the mail's absolute link. The paths are exported as
    `FEEDBACK_INBOX_PATH`, `MY_FEEDBACK_PATH` and `PUBLIC_FEEDBACK_PATH`.

## [0.24.0] (2026-11-11)

server-kit 0.24.0: the backend half of round 0.60 (ui-kit 0.60) — finding C-7 of keksdose's
legal audit of 2026-11-11. A **minor**: it adds one public name, and **nothing breaking**:
`anonymise_feedback` keeps its signature. Per-app steps: ui-kit's `docs/adopt-0.60.md`, the
server-kit 0.24 section.

### Fixed

* **auth.sql (keksdose's finding on 0.32.0.dev3):** a JSON column left empty (an invitation's or a
  log row's `scope`, the review scope, the backup codes) is written as SQL `NULL`, not JSON `null`,
  so an app's `scope IS NULL` (an RLS policy, a filter) finds the kit's rows. Existing JSON-`null`
  values read back as `None` as before; an app that filters on `IS NULL` updates them once
  (`UPDATE … SET scope = NULL WHERE scope = 'null'::jsonb`).

* **feedback:** an erased crash report's body loses the person's diagnostics. `crash_body`
  writes them into the body as text, and `anonymise_feedback` replaced only the person's name
  and email there: the account number (`User: … (#id)`), the browser string (`User agent:`)
  and the fingerprint (`Fingerprint:`) stayed, although the context loses the same three.
  - `anonymise_feedback` now runs `scrub_crash_diagnostics` over the body before the name
    scrub. Inside the `-- Diagnostics --` block the `User:`, `User agent:` and `Fingerprint:`
    lines go, and `URL:` keeps only its path, as the context keeps `route` and drops `url` and
    `origin`. The rest of the body stays; a body without the block comes back unchanged.
  - Dropping the whole `User:` line also removes the address of the day the crash was filed,
    which `erasure_identifiers` (today's address only) did not find after an address change.
  - `scrub_crash_diagnostics(body)` is public, for a one-off over rows erased before 0.24
    (crash reports whose `user_id` is already NULL); a second pass changes nothing.

## [0.23.0] (2026-11-10)

server-kit 0.23.0: the backend half of round 0.59 (ui-kit 0.59) — two findings from 0.22's
build. A **minor**: it adds an optional keyword argument to two public names, and **nothing
breaking**: without it every key is 0.22's. Per-app steps: ui-kit's `docs/adopt-0.59.md`, the
server-kit 0.23 section.

### Fixed

* **mail:** a Chinese mail's link line takes the full-width colon. `render_message` keeps one
  separator per language — French `" : "`, Chinese (simplified or traditional) `"："`, every
  other language `": "` — for the action line and a notification mail's unsubscribe footer, so
  every mail laid out by `render_message` (the apps' tables through `render_mail`, the
  legal-change mail) reads `阅读新条款：https://…`. The HTML half is unchanged.
* **notifications:** a job's mail key carries the app's host, so two apps on one Resend team no
  longer share an `Idempotency-Key` (a 409 for 24 hours; the queue's bundle could be dropped
  after three).
  - `MailMarker.idempotency_key(day, *, app_base_url=None)` answers
    `<type>:<host>:<event>:<user_id>:<day>`.
  - `QueueService(queue, port, *, app_base_url=None)` answers `queue:<host>:<first row
    id>:<count>`, the URL checked when the service is built.
  - Optional and keyword-only: without it the key is 0.22's. Only the host counts, in lower
    case (ASCII, at most 64 characters, so the longest marker key is 246 of Resend's 256). A
    key changes once, when an app passes its base URL; the marker row (and the queue's claim
    and done) still stop a second mail, so the change can at worst send one extra copy, never
    lose one.

## [0.22.0] (2026-11-10)

server-kit 0.22.0: the backend half of round 0.58 (ui-kit 0.58) — keksdose's legal audit of
2026-11-09. The terms promise to announce a material change at least 30 days ahead, by email
and in the app, and no app could mail every account; Marcel kept both channels (legal
contract decision 10), and the kits provide the means. A **minor**: it adds public names,
and **nothing breaking**. Per-app steps: ui-kit's `docs/adopt-0.58.md`, the server-kit 0.22
section.

### Added

* **legal:** a change to the terms or the privacy policy is mailed to every account and
  listed (`eifi1_server_kit.legal`, layer 1, no extra).
  - `LegalChange(page, announced=, effective=, href=None)` is the app's record of one change,
    beside the new text; `page` is `"terms"` or `"privacy"` (`LegalChangePage`). A change
    that takes effect fewer than `NOTICE_DAYS` (30) days after it is announced cannot be made:
    `LegalNoticeError` (a `ValueError`, 409 through `install_contract_error_handlers`).
    `key` (`"terms:2026-12-15"`) names it in the app's record; `mail_by` is the last day a
    mail still gives 30 days.
  - `GET /api/v1/legal/changes` (`LEGAL_CHANGES_PATH`) answers a list of
    `LegalChangeAnnouncement` `{page, effective, href}`, the shape ui-kit's
    `LegalChangeNotice` reads. `current_announcements(changes, today=)` gives every change
    from its announced day through its effective day, soonest first. No router: three lines
    over the app's own tuple. `href` is a path in the app or an http(s) URL.
  - `legal_change_message(locale, change, *, app_name, app_base_url)`: the mail in seven
    languages (de-CH, en, es, fr, hu, it, zh), the page and its effective date written out,
    that one may object by replying or delete the account before then and export until then,
    and a button to the new text. A notice the terms owe every account, not a subscription:
    no List-Unsubscribe. `AccountNoticeKind.LEGAL_CHANGE` (`"legal_change"`).
  - `send_legal_change_mails(change, recipients, mailer, *, app_name, app_base_url, today,
    already_sent, record_sent)` mails every account the app hands over
    (`LegalChangeRecipient`: user id, address, locale; the address stays out of the repr) and
    answers a `LegalChangeRun` (sent, skipped or failed per account, and whether it is
    complete). Ids in `already_sent`, and an id listed twice, are skipped; `record_sent` is
    awaited after each accepted mail; each send carries the `Idempotency-Key`
    `legal_change:<host>:<page>:<effective>:<user_id>`. 0.5 s between mails, at most 200 per
    call, a stop after 5 failures in a row; before `announced` or after `mail_by` it refuses
    before reading or sending anything.

## [0.21.0] (2026-11-04)

server-kit 0.21.0: the backend half of round 0.55 (ui-kit 0.55) — kastlan's reuse audit of
2026-11-02 (proposals 9–12: the TOTP replay rule, the startup guards, the throttle's 429 and
the small ones), keksdose's audit item F-63 (2026-11-01), and a dependency audit for every
backend's gate that blocks on high and critical, as the ui-kit's npm audit does. A **minor**:
it adds public names, and **nothing breaking** — no name removed or renamed, and an app that
does nothing keeps working as it did. One type widens: `UserResponse.role` becomes
`str | None`, but stays required (always in the answer, `null` only for an account with no
role); an app that narrows it to its enum (keksdose) keeps a required string, and an app that
reads the kit's own class sees the `None` in mypy. What an app may notice without a code
change: a refused mail's log line holds Resend's error name instead of its body, and
`parse_sort` accepts `name.` where it answered 422. Per-app steps: ui-kit's
`docs/adopt-0.55.md`, the server-kit 0.21 lines.

### Security

* **auth:** a TOTP code is accepted once (RFC 6238 §5.2; kastlan accepted one code twice in
  its window, keksdose's AU-10). `totp_matched_step(secret, code, *, now, window=1)` answers
  the time step a code matches, one either side of now, the latest match winning, every
  step compared in constant time with the standard library's `hmac` (no pyotp); a malformed
  code or a backup code is `None`, and an empty or non-base32 secret raises.
  `totp_step_accepted(matched, last_step)` takes only a step after the account's last
  accepted one. `TOTP_DIGITS` 6, `TOTP_STEP_SECONDS` 30, `TOTP_WINDOW` 1.
* **auth:** one 2FA challenge completes one sign-in (keksdose's AU-10, its second half).
  `TOTP_STEP_CLAIM` (`"totp_step"`), `two_factor_challenge_claims(sub, *, last_step, now)`
  (the five-minute challenge with the account's last accepted step in it) and
  `two_factor_challenge_is_spent(claims, last_step)` (a code was accepted since it was
  minted). A challenge without the claim reads as `None`; anything but an integer or `None`
  there is spent. Read the step with the row locked.
* **mail:** `ResendClient` logs no response body (kastlan's reuse audit, proposal 12). A
  refused mail's line held `response.text[:500]`, and Resend's message can name the
  recipient; it now holds the kind, the attempt, the status and Resend's error `name`
  (`validation_error`), a name that is not a plain identifier left out too.

### Added

* **dev-switch:** `database_is_local(url, *, ports=LOCAL_DATABASE_PORTS,
  socket_dirs=LOCAL_SOCKET_DIRS)`, the database half of the local-run proof (proposal 11).
  The host alone is no proof: a `cloud-sql-proxy` to a deployment listens on 127.0.0.1 too
  (kastlan's `feedback-db.sh` on 5433–5436, as the live database's role). Local is a
  loopback host on a port the app's own Postgres listens on (5432; every tunnel the apps
  start uses another), or a unix socket in `/run/postgresql`, `/var/run/postgresql` or
  `/tmp`. No host, several hosts or ports, `0.0.0.0`, `/cloudsql`, SQLite and an
  unparsable URL are not; `ports=` is the one explicit allow.
* **settings:** `secret_problems(value, *, name="The secret", min_length=32,
  placeholders=())`, the sentences for a startup log: not set, a placeholder
  (`PLACEHOLDER_SECRET`, keksdose's `change[-_]?me` searched anywhere without case, or the
  app's own public values), too short (`MIN_SECRET_LENGTH` 32). The value never reaches a
  sentence (kastlan's `.env.example` placeholder passed its length check).
* **auth:** `ChallengeKind.WEBAUTHN_REGISTER` (`"webauthn_register"`) and `WEBAUTHN_AUTH`
  (`"webauthn_auth"`), the passkey ceremonies' strings keksdose and kastlan both sign, five
  minutes each in `CHALLENGE_LIFETIMES`; `challenge_claims(…, extra=)` carries a ceremony's
  `challenge` or the 2FA step, under the access token's rules.
* **limiter:** `ThrottledError(detail, retry_after)` and `charge(limiter, key, detail)`, one
  429 for every app's hand-raised throttle (proposal 10): FastAPI's own body,
  `{"detail": <the app's sentence>}`, **no `code`** (Marcel, 2026-11-04), and `Retry-After`
  in whole seconds; `detail` may be a function of those seconds. A `hit()` of `0.0` is a
  refusal. In `CONTRACT_ERRORS`.
* **mail:** `AccountNoticeKind.PASSKEY_ADDED_NOTICE` (`"passkey_added_notice"`), keksdose's
  mail to an account when a passkey is added (F-63; AU-1).
* **dependency_audit:** `python -m eifi1_server_kit.dependency_audit`, the dependency audit
  for every backend's gate, standard library only: `uv audit --locked` over the whole lock,
  each finding's severity from OSV (GitHub's rating, else the CVSS v3 score). High and
  critical block (exit 1), moderate and low print a line and pass, no severity anywhere
  counts as high; a report it cannot read, a missing `uv audit` or a bad flag exits 2,
  never a pass. An app's exceptions are `--ignore-until-fixed ID=reason`, the reason
  required and printed; `--project` names another lock's directory. It replaces pip-audit
  in each app's `check:security:backend`.
* **export:** a constant that is a plain number, string or boolean carries its `value` in
  `server-kit-api.json` (`DEFAULT_PAGE_SIZE` 25, `MAX_PAGE_SIZE` 200, which keksdose's
  roster copies into TypeScript); a module that implements no ui-kit contract (the
  dependency audit) has no `contract` key. Format version 1 still.

### Changed

* **auth:** `UserResponse.role` is `str | None`, still required: `null` for an account that
  holds no role (a kastlan user in no company). A subclass that narrows it keeps a required
  string; `AdminUserRow` inherits the `null`, which ui-kit's `UserRosterRow` already reads.
* **limiter:** `retry_after_header` is never below `1`, a negative wait included (a `hit()`
  answer never is).

### Fixed

* **user_admin:** `parse_sort` reads keksdose's grammar, `key[.asc|.desc]` split at the
  first dot with `""` as no direction: `name.` is ascending and `-name.` descending, where
  the kit refused them (F-63). Its docstring cites keksdose's `transactions_service`, not
  the retired `domain/sorting.py`.

### CI

* **deps:** `scripts/check.sh` runs `python -m eifi1_server_kit.dependency_audit`: a high or
  critical advisory in the lock fails the gate, CI's included, before Dependabot opens an
  alert; below that a line each. `scripts/check-dependencies.py` keeps the alerts and the
  update report before a push.

### Docs

* **readme:** an app moves to a new release by editing the wheel's URL in
  `[tool.uv.sources]` and running `uv lock --upgrade-package eifi1-server-kit` — not a
  second `uv add "… @ url"`, which writes the dependency line again and merges the extras it
  names into the app's (kastlan's 0.51 adoption). kastlan's extras list gains `sync`.
* **readme:** "The dependency audit": the command, the exit codes, the exception flag.

## [0.20.0] (2026-10-26)

server-kit 0.20.0: the backend half of round 0.51 (ui-kit 0.51), the dev clock behind ui-kit's
`DevMenu` "Time" section (keksdose dev #640), shaped by the 0.51 build reviews (kastlan S2, S3).
A **minor** with no breaking change to a name, but the dev switch's answer gains a field:
a test that compares it whole adds `"today": None`. Per-app steps: ui-kit's
`docs/adopt-0.51.md`, the server-kit 0.20 lines.

### Added

* **dev-switch:** the dev clock. `DevSwitchRequest.today` sets the date the server takes for
  today in a local run, `{today: null}` takes it back, and `sets_today` tells that from a body
  that leaves it out; `validate_dev_switch` keeps it as sent. `DevSwitchAnswer.today` gives it
  to the client, which reads it at boot, before the first render.
* **dev-switch:** `effective_today(override, *, gate, today)`, the one way to read it: the
  override only while the gate is exactly `True`, else the app's own `today()`, which is
  required (the server's date is UTC on Cloud Run), so an override left in a local database
  reads as the real date anywhere else.
* **dev-switch:** `validate_dev_switch(…, clock=False)` and the code `dev_switch_no_clock`
  (422): an app that has not wired the clock refuses any `today`, as an app without plans
  refuses every plan, instead of answering 200 to a switch it ignores.

### Changed

* **dev-switch:** `DevSwitchAnswer` carries `today` (`null` while no override is set), so the
  `GET` / `POST /dev/switch` answer is `{role, plan, today}`.

## [0.19.0] (2026-10-21)

server-kit 0.19.0: the backend half of round 0.48 (ui-kit 0.48), from the 0.47 build reviews
(keksdose N3). A **minor** that **breaks** only a test helper (under **⚠ BREAKING
CHANGES**): `check_comment_store` needs the app's `attachment_url`. No route, model or column
changes. Per-app steps: ui-kit's `docs/adopt-0.48.md`, the server-kit 0.19 section.

### ⚠ BREAKING CHANGES

* **feedback (testing):** `check_comment_store(…, attachment_url=)` is required and must be
  one of the `policy=`'s URLs (pass the app's own policy): the old default under the
  policy's prefix tested no real upload and could be one the app's routes refuse.
  keksdose and Kurvenschmiede already pass it; kastlan doesn't call it.

### Changed

* **deps:** the lock takes pydantic 2.14.1 (pydantic-core 2.50.1), pydantic-settings 2.16.1,
  ruff 0.17.1 and starlette 1.9.0; fastapi is tested up to 0.157 (lock 0.157.0) with the dev
  cap `<0.158`, past the newest version any app runs (Kurvenschmiede 0.143.0).

### Docs

* **feedback:** what `check_comment_store` asserts when the erasure's `apply` deletes the
  file: only that the comment's `attachment_url` reads back `None` — a store may delete the
  file there (Kurvenschmiede) or keep it as an unattached upload (keksdose); the app's test
  asserts which.

## [0.18.0] (2026-10-21)

server-kit 0.18.0: the backend half of round 0.47 (ui-kit 0.47), from the 0.46 build reviews
(keksdose N12/N13, S4) and keksdose live #447 (feedback §12). A **minor** that **breaks**
(under **⚠ BREAKING CHANGES**): a sent `timezone` is refused, as 0.16 and 0.17 announced, and
an app with public comments adds one nullable column. Per-app steps: ui-kit's
`docs/adopt-0.47.md`, the server-kit 0.18 section.

### ⚠ BREAKING CHANGES

* **notifications, auth:** a sent `timezone` is a 422, as announced (ignored in 0.16 and
  0.17): on `PATCH /notifications/settings`, keksdose's `/push/settings` shim and
  `PATCH /auth/me`, as any unknown field. Only a stale ≤0.45 bundle still sends one.
* **feedback:** `FeedbackCommentRow` requires `attachment_url`: an app with comments adds a
  nullable `VARCHAR(500)` column. `check_comment_store` writes a comment with a file.

### Added

* **notifications:** `documented_body(model)`, the `openapi_extra` that puts an untyped
  `Annotated[Any, Body()]` push body back into OpenAPI from its model (nested models inlined).
* **feedback:** an attachment on an admin reply and on a public comment (§12): one
  `attachment_url` on `FeedbackReplyCreate` and `FeedbackCommentCreate`, answered on
  `FeedbackCommentResponse`; `FeedbackDeps.reply_model` / `comment_model` to narrow
  `attachment_url_policy` in a subclass. A comment's file is shown to whoever reads its text
  and purged with an erased author's comment.
* **feedback:** `delete_comment` answers the keys of the deleted comment's file that nothing
  else names and hands them to a comment store that is a `FeedbackCommentFilePurge`
  (`purge_files(keys)`, before the commit) — keep or purge, the app decides.
* **feedback:** `check_repository(…, replies=, comments=)` checks that `urls_named_except`
  names every entry's and comment's file, on the excepted reports too (keksdose S4).

### Docs

* **notifications:** a push route's two 422 shapes: `push_body_invalid` from
  `parse_push_body` / `parse_push_replace`, and FastAPI's redacted `json_invalid` for a body
  that isn't JSON; neither echoes the body.

## [0.17.0] (2026-10-20)

server-kit 0.17.0: the apps' 0.46 adoption findings (keksdose, kastlan, Kurvenschmiede). A
**minor** only because it adds public names (`parse_push_body`, `parse_push_replace`,
`PushBodyInvalidError`, …), which the policy reserves for a minor — **nothing breaking**: no
name removed or renamed, and an app needs no code change to take it. A stale `timezone` is
still accepted and ignored in 0.17 (refused from 0.18, not 0.17 as 0.16.0 said). One
behaviour an app's tests may notice: `PATCH /auth/me` with an unknown device zone now answers
200 (the zone dropped) where 0.16.0 answered a 422 — re-pin such a test (ui-kit's
`docs/adopt-0.46.md`, the server-kit 0.17.0 rows).

### Fixed

* **errors:** no validation 422 echoes what was sent. FastAPI's default answer repeats each
  error's `input` (and `ctx`, `url`), so passwords and tokens (login, e-mail change, deletion,
  confirm) reached the answer and the logs. On a FastAPI app `install_contract_error_handlers`
  now answers 422s as `{"detail": [{"type", "loc", "msg"}, ...]}` only;
  `redact_validation_errors=False` opts out, and an app's own `RequestValidationError`
  handler wins.
* **notifications:** push bodies are parsed without echoing secrets (keksdose S1):
  `parse_push_body(model, body)` and `parse_push_replace(body)` validate an untyped body and
  raise `PushBodyInvalidError` (422 `push_body_invalid`, the failing fields named, no value, no
  chained `ValidationError`), so neither `old_auth` nor a key reaches the answer or a traceback.
* **auth:** an unknown or malformed device zone is dropped on `PATCH /auth/me`
  (`ProfileUpdate`), as `RegisterRequest` does, so a browser with newer tzdata keeps saving the
  rest (Kurvenschmiede S2).
* **user_admin:** `AdminUserRow` no longer inherits `device_timezone`: a person's zone never
  reaches the admin roster (Kurvenschmiede S1).

### Added

* **notifications:** `InboxItem.company_id` (kastlan N7); `FlushPort.still_wanted` may take a
  keyword `now=`, and the flush passes its own `now` to a port that does (keksdose N8; a port
  without it is called as before).
* **errors:** `validation_error_response`, the redacting 422 handler the installer registers.

### Docs

* **notifications:** the unsubscribe key takes a dedicated secret (keksdose S2).
* **feedback:** the alerts docstring says kastlan awaits the alert inside `filed`.

## [0.16.0] (2026-10-19)

server-kit 0.16.0: the backend half of round 0.46 (ui-kit 0.46), from the 0.45 build reviews
(kastlan, keksdose, Kurvenschmiede) and the D2 amendment of local-first sync
(`docs/local-first-harmonization.md`), plus notifications §10 and feedback §11 (settled
2026-10-19, the zone amended 2026-10-20) and local-first §2's named sync scopes. A **minor**,
not the 0.15.1 it was prepared as: it adds public names, and it **breaks** three things an app
must handle in the same bump (under **⚠ BREAKING CHANGES**): the legacy rework append is a
coded 422 and its names are gone, push becomes a channel of its own, and the notification
settings lose their picked `timezone` (the zone is automatic). The behaviour changes an app
may notice without code are under **Changed**. Per-app steps: ui-kit's `docs/adopt-0.46.md`.

### ⚠ BREAKING CHANGES

* **feedback:** the legacy rework append is a coded 422 (feedback contract §10.3; Marcel
  2026-10-19, kastlan and Kurvenschmiede agreed). A body-only PATCH that appends to a report
  outside OPEN / READY / IN_PROGRESS — the rework of a client from before ui-kit 0.40, which
  0.13–0.15 converted into an entry — is refused before anything is written:
  `LegacyReworkAppendError` (a `FeedbackValidationError`), answered `{"detail": "This page is
  out of date: reload it, then send the report back again.", "code": "legacy_rework_append"}`
  (`LEGACY_REWORK_APPEND`, `LEGACY_REWORK_APPEND_DETAIL`). Only a tab open across the deploy
  still sends it. Removed: `legacy_rework_block`, `UpdatePlan.rework`, `UpdatePlan.reopened`,
  `plan_update(prefix=)` and the `feedback.legacy_rework_append` log line. An app test that
  PATCHes an append to an answered report expects the 422 now.
* **notifications:** push is a channel of its own (notifications §10.2). `plan_delivery`
  sends the push on `switches.push`, no longer on `app`; `resolve_switches` answers `push`
  (a type's `push=None` takes its `app` default in a registry with push, `null` in one built
  with `push_channel=False`). A `TypeSwitches` built by hand without `push` sends no push.
  **keksdose migrates first** (`app = push = enabled`, `migrate_enabled_to_channels`), or a
  type switched off would push again by its default. kastlan and Kurvenschmiede build their
  registry with `push_channel=False` (else kastlan's `app=False` types read `push: false`).
  `NotificationType`'s repr and the settings' JSON carry `push` (and `bundle`).
* **notifications, auth:** the zone is automatic only (notifications §10.3, amended
  2026-10-20): the account's zone is the device last used, else Zurich, and nobody picks one.
  `QuietHoursFields.timezone` and `QuietHoursUpdate.timezone` are removed, so the settings'
  answer carries no zone; `UserResponse` / `ProfileUpdate` have no `timezone` either. A
  `timezone` sent anyway — a stale 0.45 bundle's picker or its quiet hours' first entry, to
  `PATCH /notifications/settings`, keksdose's `/push/settings` shim (through
  `QuietHoursUpdate`) or `PATCH /auth/me` — is **ignored in 0.16 and 0.17** (dropped before the checks,
  never written) **and refused from 0.18** as any unknown field (`extra="forbid"`, a 422): the
  PWA keeps old bundles for days (keksdose S2/S3). Quiet hours read `effective_zone(user.device_timezone)` (below); an app moves its stored
  settings zone to `users.device_timezone` in the bump's migration.

### Added

* **notifications (round 0.46, §10):** `NotificationType(push=, bundle=)`,
  `NotificationTypes(push_channel=)` and `.push_channel`; `TypeSwitches.push`,
  `TypeSwitchesPatch.push`, `StoredSwitches.push`; `apply_switches_patch(couple_push_to_app=)`
  (keksdose's `{app}`-only bundles, with the `/push/*` aliases); `migrate_enabled_to_channels`;
  `NotificationChannelError` (422 `notification_channel_not_offered`, also on `{push}` where
  the app has none); per device `PushDeviceUpdate(muted_types)`,
  `PushDeviceResponse.muted_types`, `device_receives`, `read_muted_types`, `apply_muted_types`;
  `PushData.inbox` (`false`: no inbox row, the worker shows it even while focused); the zone on
  the account, automatic only: `effective_zone(device_timezone)`, `local_today(zone, now)`,
  `quiet_hours_end(start, end, zone, now)` (across midnight, both DST days); the inbox's port
  `InboxStore`, `NewInboxItem`, `InboxItem.company`, `INBOX_PAGE_DEFAULT` / `INBOX_PAGE_MAX`;
  the opt-in queue `NotificationQueue`, `NewQueueItem`, `QueueItem`, `QueueChannel`,
  `FlushPort`, `QueueService` (`hold_push`, `queue_mail`, `flush`, `purge`), `FlushResult`,
  `notifications_tick`, `QUEUE_*`; layer 2 `notifications.router` (the `fastapi` extra:
  `InboxDeps`, `inbox_router`, `notifications_jobs_router`) and `notifications.testing`
  (`InMemoryInboxStore`, `InMemoryNotificationQueue`, `RecordingFlushPort`).
* **notifications (§10.6):** the push replace route, `POST /notifications/devices/replace`, for
  a subscription the browser rotated (`pushsubscriptionchange` runs in the service worker,
  without a session): `PushReplaceIn` (the old endpoint plus its `auth` secret as the proof,
  and the new subscription) and `push_auth_matches(stored, given)` (a constant-time compare);
  the app mounts the route. Its rules: `PUSH_GONE_GRACE` (7 days) and
  `push_gone_expired(gone_at, now)`; `PushReplaceIn`'s docstring holds the settled rules (an
  inactive or demo account the same 404 and its row deleted, the proof before the 409, a gone
  row claimable within the grace, no RLS on device rows, the body never logged, push rows
  deleted on sign-out-everywhere, deactivation and erasure).
* **auth (notifications §10.3, amended 2026-10-20: automatic only):**
  `UserResponse.device_timezone`, `ProfileUpdate.device_timezone` (the device's report, never
  `null`, in `PROFILE_NOT_NULLABLE`), `RegisterRequest.device_timezone` (an unknown zone
  dropped), `ZoneName`, `MAX_ZONE_LENGTH`, `PROFILE_ZONE_FIELDS` (`("device_timezone",)`),
  `apply_zone_update(user, patch, *, is_demo)` (a demo's zone ignored). The account's zone is
  the device last used, else Zurich; there is no pick (see **⚠ BREAKING CHANGES**).
* **feedback (§11, the admins' alert):** `FEEDBACK_RECEIVED`, `FeedbackAlert`,
  `FeedbackAlertKind`, the `FeedbackAlerts` port, `admin_alert_recipients(admin_ids, *,
  actor_id)`, `mails_at_once(alert)`; `FeedbackService(alerts=None)` tells it after `create`,
  after a NEW crash row (never a fold) and after a rework's `apply` that lands OPEN (an
  admin's rework, a reply, a status change, a comment, a vote and `alerts=None` tell nobody);
  `FeedbackDeps(alerts=)`; testing `RecordingAlerts`.

* **sync:** each push's device clock skew is corrected (D2 amended): `SyncRequest.client_now`
  (the device's clock when it sends, spelt as `updated_at`), `clock_skew(client_now, *, now)`
  once per push (`now - client_now`; `timedelta(0)` without `client_now` or within
  `CLOCK_SKEW_TOLERANCE`, 2 s; capped at `MAX_CLOCK_SKEW`, 24 h), `correct_stamp(stamp, *,
  skew)`, and an optional `skew=` on `merge_lww` and `clamp_stamp`. A SLOW clock's edits no
  longer lose to a colleague's later-arriving older edit; without `client_now`, 0.15.0's
  behaviour.
* **sync:** named scopes, `sync.scopes` (local-first §2.4; lifted from kastlan's
  `sync_scopes.py`, its handover rules left to the app as guards): `SyncScope` (`name`, `roles`,
  `readable`, `writable`, `withheld`, `after_apply`; `pull_order(walk)` for the paged pull's
  `entities`), `EntityRule` (`create`/`update` schemas, `deletable`, `fixed_parents`,
  `fixed_fields`, `guard`), the `ScopeRows` port (`find`, `parent_id`, `references`),
  `RuleContext`, `AfterApplyContext` (`found`: the live rows, mutated by the apply; `before`: a
  snapshot of the fields each allowed change sends, taken before the apply — kastlan S5),
  `async sort_changes(scope, changes, rows)` →
  `SortedChanges(allowed, rejections, context)` (one rejection per refused change; a child of a
  refused new row is refused with it; `refuse_whole()` for a client without `refusals`),
  `SyncScopeError`, and `withhold(scope, change)`: a scope's `withheld` `"<entity>.<field>"`
  never reaches a device and a push that writes one is rejected (D14; kastlan:
  `estates.qr_iban`). Layer 1, no extra.
* **mail:** `HtmlMailMessage`, a `MailMessage` whose `html` is a `str` (keksdose N2).
* **user_admin:** `group_name_problem(name)` → `GroupNameProblem` (`blank` / `too_long` /
  `control_character` / `secret_shaped`) or `None`, for the app's 422 on a new bad name;
  `DETAIL_NAME_MAX_LENGTH` (200); `audit_detail(detail, *, action=)`, which
  `admin_action_record` passes its action.

### Changed

* **tours:** the export spells `completed_at` with `Z`, as the wire does (was `isoformat()`'s
  `+00:00`; Kurvenschmiede). **A test that pins the export's value must be re-pinned.**
* **mail:** `test_mail_message` returns `HtmlMailMessage` (still a `MailMessage`).
* **notifications:** a push service's 404/410 marks the device gone (`gone_at`) instead of
  deleting it at once (§10.6 rule 4; the app's reaper); the daily reap deletes it after
  `PUSH_GONE_GRACE`. `in_quiet_hours`' held push waits for `quiet_hours_end` where the app
  runs the queue.

### Fixed — from the 0.45 build reviews

* **user_admin:** a company's `group_rename` records its `{from, to}` names, which 0.15.0
  documented but `audit_detail` refused (a 500; kastlan K8). The names are cleaned, never
  refused: control and format characters out, whitespace collapsed, cut at 200 with an
  ellipsis, a blank or secret-shaped name dropped (kastlan S1). Every other detail stays tokens.

### CI

* the shared commit check (`Eifi1/shared-workflows` v1.3.0) over the PR or push range; the
  commit hooks follow the shared rules as of shared-workflows b4582d3 (v1.3.1, pending tag).

### Docs

* **sync:** the rows of one flush share a knowledge — take it with `SELECT … FOR UPDATE` or one
  atomic `INSERT … ON CONFLICT DO UPDATE … RETURNING` (kastlan K5); **tours:** the export's
  spelling and the vulture note (Kurvenschmiede).

## [0.15.0] (2026-10-19)

server-kit 0.15.0: the backend half of round 0.45 (ui-kit 0.45), settled on 2026-10-19 after
the three app reviews — the admin area's §9 (the test mail, the attention counts, a
company's switch and rename; `docs/admin-harmonization.md`), tour progress on the account
(`docs/tours-harmonization.md` §10) and the server half of local-first sync
(`docs/local-first-harmonization.md` §1).

### ⚠ BREAKING CHANGES

* **feedback:** `FeedbackRepository` gains `async count_by_status()`: every app repository must
  add it (one `GROUP BY status` in the request's scope, as `inbox`), and `check_repository`
  checks it.

### Added

* **tours:** tour progress on the account (§10). Layer 1: `TourProgressResponse`
  `{completed: {[id]: ISO | ""}}`, `TourProgressPatch` `{completed?, forget?}`,
  `TOUR_ID_PATTERN`, `TOUR_PROGRESS_LIMIT` (500), `merge_completions` (per tour the later
  completion wins; a future one is clamped to now) → `TourProgressMerge`, `progress_response`,
  and `TourProgressError` (422 `tour_progress_conflict`, `tour_progress_full`, answered by
  `install_contract_error_handlers`). Layer 2: the `TourProgressStore` port over the app's
  `tour_completions` table, `TourProgressService` (`progress`, `update`, `export` under
  `TOUR_PROGRESS_EXPORT_KEY`), `tours.router.tour_progress_router(TourProgressDeps(store=,
  current_user_id=, guards=, now=))` for `GET` / `PATCH /tours/progress` (the `fastapi`
  extra), and the fake `tours.testing.InMemoryTourProgressStore`.
* **feedback:** `feedback_attention(counts)` → `FeedbackAttention(to_triage, awaiting_verdict,
  released_for_work)`, the admin's three feedback tiles from `count_by_status()` and the
  kit's own status sets (§9.5); `InMemoryFeedbackRepository.count_by_status`.
* **mail:** the admin's test mail (§9.2): `test_mail_message(locale, *, app_name, backend,
  sent_at)` in seven languages, naming the app, the transport and the time, never the
  recipient; `MAIL_TEST_KIND` (`mail_test`), `MAIL_TEST_LIMIT` (3 per 10 minutes),
  `MailTestResult` `{sent, mail_backend}`. No router: the app's route awaits its own send.
* **user_admin:** `AdminAction.GROUP_DEACTIVATE` and `GROUP_REACTIVATE` (kastlan's operator
  switching a company off and on, §9.1.3), both at `none`; a company's `group_rename` logs
  `{from, to}` (its name is business data), a team's still logs `{}`.
* **sync:** local-first sync, the server half (§1.5, §1.6): keksdose's `/sync` shapes
  (`SyncChange` with the device's `updated_at`, `SyncRequest` with `refusals` and `paged`,
  `SyncResponse` with the new per-change `rejections: [SyncRejection]`, `SyncPageCursor`,
  `SYNC_REJECTED`, `SYNC_PLAN_LIMIT`); the merge rule (`merge_lww`: the latest edit time wins,
  `clamp_stamp` clamps a future stamp; `merge_delete`: a delete always tombstones; `as_utc`);
  the `KnowledgeCounter` port and `TenantOf`; the paged pull (`begin_page`, `PageStart`,
  `cut_page`, `page_of`, `cursor_at_start`, `page_order`, `is_after`, `SYNC_PAGE_LIMIT`); and,
  behind the new **`sync` extra** (`sqlalchemy>=2.0`, imported lazily), `SyncColumns`,
  `install_sync_stamping`, `install_tombstone_filter`, `INCLUDE_TOMBSTONED`, `tombstone`,
  `bulk_tombstone`, `bulk_restamp`. `sync.testing.InMemoryKnowledgeCounter` for the apps'
  tests.

### Changed

* **billing:** `SyncRefusal` moved to `eifi1_server_kit.sync`; `billing` re-exports the same
  class, so nothing changes for an app.
* **ci:** the pre-push hook checks every pushed commit's message against the shared rules
  (`Eifi1/shared-workflows` commit-check v1.3.0, vendored as `scripts/check-commit-msg.cjs` and
  kept in step by `scripts/sync-commit-rules.py`); without node it says so and skips.

### Fixed — from the 0.45 build reviews

* **sync:** the stamping hook stamps a synced model without `updated_at` with its knowledge
  only, and writes naive UTC into a naive timestamp column (asyncpg refuses an aware value
  there); `SyncChange.id`'s text arm is 1–200 characters (kastlan, Kurvenschmiede, keksdose).
* **tours:** a naive stored `completed_at` is read as UTC (a store over `timestamp without time
  zone`).

## [0.14.0] (2026-10-17)

Three contracts settled on 2026-10-17 after the three app reviews, released with ui-kit 0.42:
billing §16 (the portal for the buyer only, an in-app cancel), the admin area
(docs/admin-harmonization.md in ui-kit) and the top bar's dev switchers
(docs/top-bar-harmonization.md). Nothing is removed; every new field has a default.

### Added

* **billing:** `require_portal_access(row, *, viewer_ref)` answers 403 `billing_portal_buyer_only`
  where a buyer is stored and the viewer isn't them (`portal_access`, `PortalAccess`).
  `BillingOverview` gains `portal` (`"open"` | `"buyer_only"`) and `buyer_name`, from
  `from_row(…, viewer_is_buyer=, buyer_name=)`; a person-payer app passes neither and stays
  `"open"`.
* **billing:** `BillingStanding` (`GET /billing/status`'s standing, as kastlan had its own) with
  the same `portal` and `buyer_name`, so the payment-failed banner can name the buyer.
* **billing:** `cancel_at_period_end(row, client)` and `resume_scheduled_cancel(row, client)`, the
  in-app cancel and its undo for every admin who reads the overview (`POST /billing/cancel`,
  `POST /billing/resume`, 204; no write lock; optional for a person-payer app).
* **user_admin:** `AdminAttention` (`GET /admin/attention`): what waits on the admin, every count
  passed in by the app, `None` where the app has no such thing; demo accounts never count, a demo
  session answers all `None` (`AdminAttention.for_demo`).
* **dev_switch:** the dev-only role and plan switch (`POST /dev/switch`). `dev_switch_enabled`
  needs an explicit off-by-default flag AND the app's proof of a local run AND not production —
  never an environment name; `assert_dev_switch_safe` refuses to start with the flag set in
  production; `require_dev_switch` answers 404 when shut; `validate_dev_switch` 422s an unknown
  role or plan.

## [0.13.1] (2026-10-16)

The apps' 0.40 adoption findings, released as one batch with ui-kit 0.40.1 once all three had
reported.

### Fixed

* **feedback:** `check_reply_store` writes its rework entry's file under the app's own
  attachment policy (`policy=`) or a file the app stored (`attachment_url=`), so a store that
  resolves the file accepts it (Kurvenschmiede).

### Changed

* **ci:** Dependabot's uv version updates run locally before a push (`.githooks/pre-push`,
  `scripts/check-dependencies.py`): an open alert blocks, newer minor/patch versions are
  listed; Dependabot keeps the GitHub Actions and no longer rebases open PRs.

## [0.13.0] (2026-10-16)

server-kit 0.13.0: the backend half of round 0.40 (ui-kit 0.40) — feedback §10 settled after
the three apps' reviews (a rework is the author's entry in the conversation, with its own
REWORK status), and the Paddle sandbox run's results for billing.

### ⚠ BREAKING CHANGES

* **feedback:** `FeedbackReplyRow` requires `kind` and `attachment_url`; `rework_status(actor_is_admin=True)`
  answers REWORK (was READY); a legacy PATCH append on an answered report becomes an entry
  instead of writing `body` (for one release); `urls_named_except` must include rework-entry
  files; `REWORKABLE_STATUSES` gains REWORK and the status order puts it third.

### Added

* **feedback:** `FeedbackStatus.REWORK`, `QUEUE_STATUSES`, `FeedbackEntryKind`, `plan_rework`,
  `FeedbackReworkCreate`, `FeedbackService.rework`, `POST /{feedback_id}/rework`,
  `split_rework_blocks` / `ReworkBlock` / `REWORK_BLOCK_RE` (body only); a rework fires no
  `feedback_answered`; erasure purges entry files.
* **billing:** `BillingOverview.switching`, computed by the now-public
  `provider_subscription_runs`; `PADDLE_CONFIGURATION_CODES`.

### Fixed

* **billing:** Paddle's setup refusals (e.g. `transaction_checkout_url_domain_is_not_approved`)
  answer 503 `billing_not_configured`, not 502 `billing_provider_unavailable`.
* **billing:** a switch preview's `next_minor` is the plan's price (`total`): Paddle's
  `grand_total` ignored the switch's own credit. Recorded sandbox answers are test fixtures (P5).

## [0.12.0] (2026-10-15)

server-kit 0.12.0: the backend half of round 0.39 (ui-kit 0.39) — the Paddle billing
amendment, `docs/billing-harmonization.md` §15, settled after the three apps' reviews. Each
app keeps its own pay host and any host serves any app's checkout; plan changes go through
the kits (a preview, then an immediate prorated switch); one Paddle customer per e-mail
address across the apps. Billing stays off until the sandbox run.

### ⚠ BREAKING CHANGES

* **billing:** `SubscriptionRow` requires `provider_price_id` (each app adds the column), and
  the provider port's three new methods must be implemented by any app-side client.
* **translation_review:** `can_review_kit` refuses every area-limited grant, as `scope()`
  does (decision T2); no app has such a grant.

### Added — billing §15 (round 0.39)

* **billing:** the port's `preview_plan_change`, `change_plan` (Paddle
  `PATCH /subscriptions/{id}[/preview]`, `prorated_immediately`) and `customer_for` (by e-mail,
  else created); `checkout_url(customer_email=)`; `require_plan_switch`, `switch_price` (422
  `billing_plan_not_sold`, 409 `billing_plan_unchanged`), `plan_switch_preview`,
  `PlanSwitchRequest`, `ProviderSwitchPreview`, `PlanSwitchPreview`, `PaidPrice`,
  `BillingOverview.paid`, `BUYER_KEY`, `NormalisedEvent.buyer`, the code
  `billing_not_subscribed`; `row_changes` writes `provider_price_id`; fakes and a
  `plan_switched` step. `billing_already_subscribed` no longer points at the portal.

## [0.11.1] (2026-10-14)

The apps' 0.38 adoption findings, released as one batch with ui-kit 0.38.1 once all three
had reported.

### Fixed

* **feedback:** `outcome` answers as the newest reply's body (§9.7), as the viewer reads
  it, so a client from before 0.38 shows the latest answer; the frozen column only while
  a report has no reply (kastlan).
* **feedback:** `create_reply` and `hide_comment` refuse a demo with `demo_refused` before
  the role's 403, as every other write does (Kurvenschmiede).

## [0.11.0] (2026-10-14)

server-kit 0.11.0: the backend half of round 0.38 (ui-kit 0.38) — Marcel's public feedback,
settled as `docs/feedback-harmonization.md` §9 after the three apps' reviews. A report is
readable by the app's other users its `public_viewer` admits, minus attachments, `context`,
the crash fingerprint and the author's address; crash reports stay private; a demo is not
signed in. Upvotes, comments by others as rows, and the admin's answers as a timeline of
replies. Kastlan keeps the public part off and takes the replies.

### ⚠ BREAKING CHANGES

* **feedback:** `outcome` is frozen: a PATCH naming it (null too) is a 422. An answer is a
  reply (`POST /feedback/{id}/replies`); `outcome` migrates into the first reply. Bump ui-kit
  0.38 with it.

### Added — public feedback (round 0.38, feedback §9)

* **feedback, layer 1:** `public_body` / `public_text` (every attachment URL stripped, anywhere),
  `is_public` (never a CRASH), `feedback_recipients`, `plan_reply` / `ReplyPlan`,
  `DECIDED_STATUSES`, the `public` lane in `plan_update`; the reply, comment, vote and public
  schemas; `FEEDBACK_ANSWERED`, `FEEDBACK_COMMENT`; `FeedbackConflictError`.
* **feedback, layer 2:** the ports `PublicFeedbackRepository`, `FeedbackReplyStore`,
  `FeedbackCommentStore`, `FeedbackVoteStore`, `PeopleLookup`; the service's reply, comment and
  vote flows and page views (one call per store); nine routes behind `FeedbackDeps.public_viewer`
  and the reply store; the erasure covers comments, votes and replies. `feedback.testing`:
  in-memory stores, `check_reply_store`, `check_comment_store`, `check_vote_store`,
  `check_public_repository`, `assert_public_view`.
* **auth:** `first_name_of(first, last)` — the first name, or None while the last is empty.
* **limiter:** `FEEDBACK_COMMENTS_PER_HOUR` (20), `FEEDBACK_VOTES_PER_HOUR` (60), on
  `FeedbackLimiters` as `.comment` and `.vote`.
* **mail:** `AccountNoticeKind.FEEDBACK_PUBLISHED`.
* `FeedbackActor.role`, `NewFeedback.public`, `ErasedFeedback.comments/votes/replies`.

## [0.10.0] (2026-10-14)

server-kit 0.10.0: the backend half of round 0.37 (ui-kit 0.37), two contract sections settled
after the three apps' reviews (Marcel, 2026-10-14: "Do 0.37 as recommended"). **The translation
review joins layer 2** (`docs/server-services-harmonization.md` §6): a service behind a store
port, its router factory and testing support, as the feedback service's — about 100, 140 and 115
lines out of keksdose, kastlan and Kurvenschmiede. **Notifications §9**: a notification mail a
job sends is owed until it went, for 3 days, with one `Idempotency-Key` per recipient, event and
day. Nothing is removed. Behaviour that changes: the four translation-review request bodies
refuse unknown fields (a 422, not a silent drop); `scope()` refuses a kit-only review token on
an area-limited grant; the area rule gains the `<area>:` arm.

### Added — the translation review, layer 2 (round 0.37, server services §6)

* **translation_review:** `ports` (`TranslationReviewer`, the app's grant on a view, keksdose's
  review token being the same view with `kit_only`; `TranslationReviewRow`, `ReviewerName`,
  `NewVerdict`, `TranslationReviewStore[RowT]` with `verdicts`, an upsert `put`, `clear`,
  `by_reviewer`), `service` (`TranslationReviewService`: `scope`, `list_reviews`, `save`,
  `clear`, `export` in keksdose's shape under `VERDICTS_EXPORT_KEY = "translation_verdicts"`:
  locale, string, text, verdict, suggestion, note, reviewed_at, oldest first), `router`
  (`translation_review_router(TranslationReviewDeps(…))`, the `fastapi` extra, keksdose's
  endpoint names, no route guards: the grant decides; the kit never commits) and `testing`
  (`InMemoryTranslationReviewStore`, `reviewer`, `check_store`, `check_round_trip`).
* **translation_review, layer 1:** the `<area>:` arm in `in_areas` and `area_like_patterns`
  (four patterns per area); `review_grant(…, is_demo=False)`; `TranslationReviewOut`'s
  `reviewer_first_name` / `reviewer_last_name`; `NO_REVIEW_ACCESS`, `NO_KIT_REVIEW_ACCESS`;
  `extra="forbid"` on `TranslationReviewWrite`, `TranslationReviewBatch`,
  `TranslationReviewKey` and `TranslationReviewClear`.
* **clock:** `Clock` and `utc_now`, shared by both layer-2 services; `feedback` still exports them.

### Added — notifications §9 (round 0.37)

* **notifications:** `retry` — `mail_due`, `mail_event`, `MailMarker(…).idempotency_key(day)`,
  `MAIL_LATE_DAYS` (3), `MAIL_MARKER_RETENTION` (30 days), `MAIL_EVENT_PATTERN`. With no inbox,
  the digest's marker is written once the send answered True.
* **mail:** `MailMessage.idempotency_key`, which `ResendClient` sends as the `Idempotency-Key` of
  both tries (a 409 is not sent); `AccountNoticeKind.WORK_TRANSFERRED_NOTICE`.

### Changed — from the apps' 0.36 adoptions

* **notifications:** `should_reap(failure_count, *, limit=PUSH_MAX_FAILURES)` (keksdose).
* **settings:** `apply_patch(None, …)` when every field of the model is skipped (kastlan).

### Fixed

* **user_admin:** the export check no longer flags `digest_cadence` ("cadence" is a fact word;
  keksdose).
* **feedback:** the module docstring's subclass example no longer shows kastlan's retired
  `user_name`.

## [0.9.0] (2026-10-13)

server-kit 0.9.0: the backend half of round 0.36 (ui-kit 0.36), two contracts settled after the
three apps' reviews. **Notifications** (`docs/notifications-harmonization.md`) get their layer 1:
app-declared types with an in-app and an e-mail switch, quiet hours, the digest period, push
shapes and outcomes, and a signed one-click unsubscribe, which `mail` now carries as RFC 8058
headers and a footer line. **Layer 2** begins (`docs/server-services-harmonization.md`): the
feedback service behind ports, its router factory (the new `fastapi` extra) and the shared
erasure — about 160, 225 and 185 lines out of keksdose, kastlan and Kurvenschmiede. Nothing is
removed. One typing change: `render_mail` takes a typed `unsubscribe=`, so a `**Mapping[str, str]`
splat into it no longer type-checks (no app does this).

### Added — notifications (round 0.36, `docs/notifications-harmonization.md`)

* **notifications:** layer 1 of the notifications round (settings §6.4): pure rules and models, no
  database and no routes. `registry` (`NotificationType`, `NotificationTypes`: each app declares
  its own types, the server's list is the only one), `resource` (the settings resource and its
  PATCH: `apply_switches_patch`, `resolve_switches`, `SETTINGS_SKIP`), `delivery` (`plan_delivery`:
  the `app` and `email` switches, a verified address, quiet hours holding push only), `timing`
  (`in_quiet_hours`, which fails open; `resolve_zone`, a null or unknown zone is Europe/Zurich;
  the digest's period key `2026-W42` / `2026-10` and `digest_due`, once a period with 3 days'
  grace), `push` (the subscription and payload shapes, `push_outcome`: 404/410 is gone,
  `should_reap` after 10 failures; `vapid_subject`), `unsubscribe` (a signed, unstored,
  non-expiring token whose key is derived from the app's own signing secret; it can only turn
  e-mail off), `inbox` (the inbox row and its retention) and `errors`. Lifted from keksdose's
  `schemas/push.py` and its services.
* **mail:** `MailMessage.headers`, `list_unsubscribe_headers(url)` (RFC 8058's
  `List-Unsubscribe` and `List-Unsubscribe-Post`, https only) and `MailUnsubscribe(label, page,
  one_click)`, which `render_mail(…, unsubscribe=)` turns into the footer line; `ResendClient`
  sends the headers, `ConsoleMailer` logs them. A header name the RFC does not allow, or CR/LF in
  a value, is refused. A mail's `kind` may be a notification type's id.
* **settings:** `apply_patch(…, skip=())`: a skipped field is checked as not nullable but left to
  its own rule (the notification types).

### Added — feedback, layer 2 (round 0.36, `docs/server-services-harmonization.md`)

* **feedback:** the feedback service behind ports — the flows the three apps each wrote
  around the layer-1 rules, written once. `feedback.ports`: `FeedbackActor`,
  `FeedbackRow`, `NewFeedback`, `FeedbackRepository[RowT]` (`get(id, *, viewer)`,
  `list_mine`, `inbox`, `open_crash`, `add`, `apply(row, changes, *, actor)`, `by_author`,
  `urls_named_except`), `AttachmentStorage` (`save`, `read`), `StoredAttachment`, `Clock`,
  `utc_now`. `feedback.service`: `FeedbackService(repository, *, policy, foreign_row,
  now)` with `create`, `report_crash`, `list_mine`, `inbox`, `update` and
  `erase_author` → `ErasedFeedback(reports, keys)`; `throttle_upload`,
  `upload_attachment`, `download_attachment` → `AttachmentDownload`. Both re-exported from
  `eifi1_server_kit.feedback`, without FastAPI, so a CLI files through the service too.
  The kit never commits: each flow makes at most one repository write, as its last step.
  The limiter is charged before the work (feedback §3.5, §3.6 as amended). The download
  reads the type off the bytes and always sends `Content-Disposition` and `nosniff`. The
  erasure deletes no file: it answers the bare keys, and each app deletes them at its
  own commit.
* **feedback:** `feedback.router` — `feedback_router(FeedbackDeps(…), *, prefix, tags)`,
  the contract's seven routes with keksdose's endpoint names (its operation ids and its
  `Body_upload_attachment_…` component stay), the app's own demo guard factory and admin
  guard first in each route's `dependencies` (so they answer before the body is
  validated), `foreign_row` (403 or 404), the app's schema subclasses and `to_response`,
  the limiters read from `app.state.feedback_limiters`; `app_state_limiters`. A
  `ValueError` when the create model's policy is not `deps.policy`. Behind the new
  **`fastapi` extra** (`fastapi>=0.115.0`, `python-multipart>=0.0.18`); without it,
  importing the module names the extra.
* **feedback:** three refusals, answered by `install_contract_error_handlers`:
  `FeedbackNotFoundError` (404 "Feedback not found"), `AttachmentNotFoundError` (404
  "Attachment not found"), `FeedbackThrottledError` (429 with `Retry-After`,
  `THROTTLED_DETAIL`, keksdose's sentence).
* **feedback:** `feedback.testing` (not re-exported, no FastAPI, no httpx):
  `InMemoryFeedbackRepository` (records each write), `InMemoryAttachmentStorage`,
  `MemoryFeedbackRow`, `actor`, `fixed_clock`, and the conformance checks an app runs on
  its own adapters: `check_repository` (files through the storage as the uploader
  first), `check_storage`, `check_round_trip` (also checks that `policy.prefix` is the
  mount).
* **export:** `scripts/export_api.py` exports `eifi1_server_kit.feedback.router`, and a
  `type` statement (`type Clock = …`) as a constant with its source.

### Docs — feedback, layer 2

* The limiter's and the crash module's docstrings say the amended rule: charge before the
  work. The README's layering table marks layer 2 as 0.9.0, gains a "layer 2" section and
  "Adopting layer 2", and calls the demo's read-only transaction "the demo's database
  layer".

## [0.8.0] (2026-10-13)

server-kit 0.8.0: the backend half of round 0.34 (ui-kit 0.34), from the apps' 0.33 / 0.7
adoption reports and Kurvenschmiede's server-kit asks of 2026-10 (S1, S2, S3, S5). Lemon
Squeezy goes, as 0.7 announced (decision 25, §14.13) — breaking for anything that still
names it, and no app sells through it. The rest is additive: the dummy hash for an
address with no account, the two account notices' words, the scheduler's token route as a
module, `content_disposition`'s `fallback=`, and the server halves of two contracts settled
after the apps' reviews — session refresh (ui-kit `docs/auth-harmonization.md` §11:
`session_ended`, `RefreshRequest`) and groups in the audit (`docs/user-admin-harmonization.md`
§11: five action words, `target_group_id`, `GroupRef`, a deleted group's kept name). One header changes where an app may
notice: the plain `filename=` of a name with a letter outside ASCII (below, Fixed).

### ⚠ BREAKING CHANGES

* **billing:** Lemon Squeezy is gone (decision 25, §14.13; deprecated since 0.7.0):
  `BillingProvider.LEMONSQUEEZY`, `map_lemonsqueezy_event`, `LEMONSQUEEZY_EVENT_KINDS`,
  `LEMONSQUEEZY_STATUSES`, `verify_lemonsqueezy_signature` and
  `LEMONSQUEEZY_SIGNATURE_HEADER`. `BillingProvider` is `paddle` alone, and
  `WEBHOOK_MAPPERS` and `SIGNATURE_HEADERS` hold Paddle only. `"lemonsqueezy"` is no
  provider: `<APP>_BILLING_PROVIDER=lemonsqueezy` fails at start, `parse_webhook_event` and
  `verify_webhook_signature` raise `ValueError` for it as for `"stripe"`, and a route that
  types its path parameter as `BillingProvider` answers 422 for `/webhooks/lemonsqueezy`.
  The three apps read that parameter as text and answer 404 for any provider but their
  own, so their routes don't change; keksdose's test posting to `/webhooks/lemonsqueezy`
  still gets its 404. Switching billing on with a provider other than Paddle — an app's
  `billing_provider` field typed `str` and holding another name — now fails at start: it
  switched on without Paddle's checks before.
* **billing:** a price id is text. `billing_price_ids` refuses a JSON number (Lemon
  Squeezy's numeric variant ids: `{"year": 12345}` read as `"12345"` until now), and a
  webhook whose `customer_id` is a number is poison (`PoisonEventError`, answered 200) —
  no Paddle id is one.
* **mail:** the account-deletion mail's word is `account_deletion`
  (`AccountNoticeKind.ACCOUNT_DELETION`, below), keksdose's. Breaking for an app on
  adoption, not for the kit's surface: kastlan's `kind="deletion"` and Kurvenschmiede's
  `deletion_request` become `account_deletion`, in their log lines and in Resend's
  `Idempotency-Key`, and a log query or alert on the old word moves with it.

### Added

* **auth:** `absent_account_check(hash_password, verify_password, *, cost=None)`, the
  check for an address with no account (auth §5.2, KS S3): one verify against a dummy
  hash, then `False`, always, so an unknown address costs what a known one does
  (Kurvenschmiede measured 3.7 ms against 262.2 ms before its own). Built from the app's
  own two functions — the kit hashes nothing — and holding the rules the three apps each
  kept in their own way: the dummy hashes a random secret
  (`secrets.token_urlsafe(ABSENT_ACCOUNT_SECRET_BYTES)`, 32, keksdose's), never a string in
  a source file (kastlan's); it is built lazily, at the first unknown address, and again
  whenever `cost()` changes (Kurvenschmiede's per-cost cache), so it is at the cost the real
  rows are checked at; and it goes through the app's own `verify_password`, so an over-long
  password is refused without hashing on both paths. In `auth.passwords`, re-exported from
  `eifi1_server_kit.auth`. Lifted from keksdose `auth_service.py:129-140`.
* **auth:** the refresh's coded refusal (auth §11, decision 7; ui-kit 0.34's
  `attachSessionRefresh`): `AuthErrorCode.SESSION_ENDED` — `"session_ended"`, 401, "This
  session has ended. Please sign in again." (Kurvenschmiede's `TokenRefusal.ENDED`) — for
  every definitive refusal of `POST /auth/refresh`: an unknown, expired or revoked token,
  a deactivated account, a required password change. The client decides by the status,
  so an app that has not switched keeps working; each app switches its refusals together
  (keksdose's five, Kurvenschmiede's `TokenRefusedError`, kastlan's token and session
  checks). And `RefreshRequest {refresh_token}` in `auth.schemas`, the body each app
  defined for itself, with no length rule: an empty token is the route's 401, never a 422,
  which the client would read as transient.
* **mail:** `AccountNoticeKind` — `email_change_notice` (to the old address, user-admin
  §6.2; the three apps' word already) and `account_deletion` (the answer to a deletion
  request, §6.4) — the `kind` for the two account mails that carry no one-time token (KS
  S5). Not `MailKind`, which is `user_admin`'s word for the mail an admin sends again.
  `Mailer.send`'s docstring names every kind: `OneTimeTokenKind`, `AccountNoticeKind`,
  `BillingNoticeKind`.
* **jobs:** a new module for the scheduler's token routes (billing §14.7), lifted from
  kastlan's and Kurvenschmiede's `ops_router.py`: `require_jobs_token(token)`, the FastAPI
  dependency (`Depends(require_jobs_token(lambda: settings.jobs_token))`; the setting read
  at every call; Starlette's `Request`, so the kit still doesn't import FastAPI), over
  `check_jobs_token(presented, expected)` — `X-Jobs-Token` (`JOBS_TOKEN_HEADER`) compared
  in constant time on bytes, a `SecretStr` or text setting, blank is unset — and
  `JobsTokenError` (401 for a missing or wrong token and for none set, the last logged at
  WARNING: the apps' one answer). `JobsSettings`, a mixin, holds `jobs_token: SecretStr |
  None` (`<APP>_JOBS_TOKEN`). `JobsTokenError` joins `CONTRACT_ERRORS`, so
  `install_contract_error_handlers` answers it 401, not an app's `ValueError` 400. The API
  export lists `eifi1_server_kit.jobs` against billing §14.7.
* **uploads:** `content_disposition(…, *, fallback=None)` (KS S2, part 2): the plain
  `filename=` an app would rather offer — `curve-12.csv`, a record's id — narrowed as the
  original would be; `filename*` keeps the original either way.
* **user_admin:** groups in the audit (user-admin §11, KS S1; ui-kit 0.34's
  `AdminActionLog groupNoun`). One vocabulary for both kits: "group" in the words, each
  app's noun — team, company, budget — only in the labels.
  * `AdminAction` gains `group_create`, `group_rename`, `group_delete`, `membership_add`
    and `membership_role` (§11.3). `CONFIRMATION_LEVELS` gives `group_delete`
    `acknowledge` (decision 5) and the other four `none`, so a `levels` answer built from
    every entry grows by five. A `match` over `AdminAction` that ends in `assert_never`
    adds the five.
  * `admin_action_record(…, target_group_id=None, target_group_name=None)`: each key only
    when given, as `company_id`, so a table without the columns (kastlan's, keksdose's)
    takes the record as it is. `target_group_name`, a deleted group's name (decision 6),
    is written on its `group_delete` row only and beside its `target_group_id`; anywhere
    else it is a `ValueError`. The columns are the app's, nullable and with no foreign key.
  * `GroupRef {id, name}` and `AdminActionRow.target_group_id` / `.target_group`, joined by
    the app as `actor` is: from the live group, else from its `group_delete` row's stamp
    (kastlan: from `company_id`).
  * `require_confirmation(…, target_email: str | None)` (KS 10): `None` is a group, which
    has no address — `none` passes, `acknowledge` passes on `acknowledged` alone (and is
    `confirmation_required` without it), `type_email` raises `ValueError`.
  * An app writes no group row before it pins 0.8: a schema whose `action` is typed
    `AdminAction` (Kurvenschmiede's `AdminActionOut`) refuses a word it doesn't know when
    the row is read, so `GET /admin/actions` would answer 500 (KS 19).

### Fixed

* **uploads:** `content_disposition`'s plain `filename=` writes no `?` (KS S2, part 1;
  round 0.34 B2): accents fold (NFKD, the combining marks dropped:
  `Débattement-à-gauche.csv` → `Debattement-a-gauche.csv`, 0.7 wrote
  `D?battement-?-gauche.csv`), and what is still not safe ASCII — `ß`, `Ø`, a CJK name, and
  Windows' `<>:/|?*` — becomes `_` (`停车扫描-轮廓-1.csv` → `____-__-1.csv`). `?` is one of
  the nine characters Windows refuses in a file name, and a reader that takes only
  `filename=` (`curl -J`) wrote what it said. Quotes, backslashes and control characters
  are dropped as before; the cut to 100 characters comes after the folding. The browser's
  name, `filename*`, is unchanged; ui-kit 0.34's `filenameFromDisposition` reads it first.

### Docs

* **billing:** the docstrings, the README and the events table speak Paddle only; a
  notice (`status` `None`) stays the dispatch's rule for a mapper that answers one, though
  no Paddle event is one. `NoProviderClient` is no longer "a provider the kit has no
  client for": with billing on, the provider is Paddle.
* **auth:** `auth.tokens` states what a refresh answers (auth §11.6): every definitive
  refusal is `401 session_ended`, never a 403; the route's own failure (a database error,
  a timeout) stays a 5xx, never a 401; and a signed-in endpoint answers 401 only about the
  session, never for a wrong input — a wrong current password or 2FA code is a 400, or the
  client's replay signs the user out over a typo (kastlan moves `POST /auth/2fa/disable`
  to 400 before it adopts).
* **auth:** the README's sign-in recipe calls `check_absent(password)` for an unknown
  address.

## [0.7.1] (2026-10-12)

server-kit 0.7.1: a patch from the apps' 0.33 / 0.7 adoption reports (kastlan, keksdose).
No public name is removed or renamed. Three shapes grow where an app may notice:
`OwedNotice` carries a fifth field, `row` (a hand-built one — a test's expected value —
passes the row too, and unpacking it into four names no longer works);
`PlanChangeResponse(…)` built directly needs `comped_until` (`of()` fills it, as every app
builds it); and `resume_after_withdrawal` asks the provider for a row that doesn't say
`cancel_at_period_end`.

### Fixed

* **billing:** `resume_after_withdrawal` undoes the deletion's cancellation before Paddle's
  webhook, and with billing off. It answered `None` unless the row said
  `cancel_at_period_end`, which `cancel_for_deletion` never sets — only Paddle's
  `subscription.updated` does, and the webhook answers 404 while billing is off — so a
  reactivation before that webhook left the cancellation scheduled at Paddle while the
  app's audit said "cancelled" and the reactivation recorded nothing to undo. It now asks
  the provider whenever the row has a provider subscription that hasn't ended (not
  `canceled` or `expired`, its period not over); the request's audit stays the check that
  the deletion made the cancellation (§12.37, §14.8). Removing nothing is harmless:
  `scheduled_change: null` sets the field to what it is; Paddle refusing it as a
  subscription that has ended (`subscription_update_when_canceled`) or a scheduled change
  it won't take (`subscription_scheduled_change_invalid_update`) is `None`, logged at INFO,
  and any other failure stays `"failed"` at ERROR. A third argument, `now=None` (the
  current time), reads the period as `require_new_checkout` does. From keksdose's 0.33
  report.
* **billing:** the provider and Paddle's environment are compared by value, not identity:
  `billing_provider_client`, the switch-on check and `verify_webhook_signature` read
  `BillingProvider.PADDLE` and the plain text `"paddle"` alike, and
  `billing_api_environment()` a plain `"sandbox"` or `"live"` (an unknown one is 503
  `billing_not_configured`). Settings holding the text — a test's `monkeypatch.setattr`
  or `model_construct`, or an app's field typed `str` — got `NoProviderClient`, skipped
  Paddle's checks at start, or refused a sandbox key against `"sandbox"`. From kastlan's
  0.33 report.
* **billing:** `billing_app`'s shape (lowercase, a letter first) holds where the app sets
  its tag as the README shows, `billing_app: str | None = "keksdose"`: redeclaring the
  field replaced the mixin's annotation and its pattern with it, so `"Not Valid!"` passed.
  A model validator on the mixin checks it whatever the field's type, the subclass's
  default included. From keksdose's 0.33 report.
* **billing:** a hosted checkout's `locale` is Paddle's, not the app's: `PaddleClient`
  sent the app's `de-CH` as it was. It sends `paddle_locale(locale)` (below); a blank
  locale sends none. The pay page maps its own `lang` (ui-kit's `payPageUrl`). From
  keksdose's 0.33 report.
* **billing:** `PlanChangeResponse.comped_until` is required though it may be `null`: it
  is always sent, and its default made the generated TypeScript optional (keksdose
  redeclared it). From keksdose's 0.33 report.
* **mail:** `render_message`'s plain-text link line sets French's no-break space (U+00A0,
  as ui-kit's French catalogue) before the colon — `Choisir\u00a0: https://…` — for any
  French `lang` (`fr`, `fr-CH`); every other language keeps the plain colon. From
  keksdose's 0.33 report.

### Added

* **billing:** `paddle_locale(kit_locale)`, ui-kit's `paddleLocale` server-side: the kit's
  language → Paddle's checkout locale (`de-CH` → `de`, `zh` → `zh-Hans`, `hu` → `en`,
  Paddle having no Hungarian; the others as they are), any tag read as the kit reads it
  (`de-AT` the one German, `zh-TW` the one Chinese) and one the kit doesn't ship English.
* **billing:** `AdminPlan` `{code, limits, sort}` (`.from_spec(plan)`) and
  `admin_plans_out(catalogue)` for `GET /admin/plans` (§14.12), lifted from keksdose: every
  plan of the catalogue in `sort` order, the ones not sold any more included, no prices —
  the operator's plan picker and the roster's plan filter. From keksdose's 0.33 report.
* **billing:** `OwedNotice.row`, the candidate's subscription row, so the notice job sets
  `owed.row.billing_notice_sent = owed.key` without carrying `(user, row)` as the payer.
  `NoticeCandidate` and `OwedNotice` take the row's type as a second parameter, inferred
  from `row` and defaulting to `SubscriptionRow` (`NoticeCandidate[User]` still reads), so
  the row comes back as the app's own. From keksdose's 0.33 report.

## [0.7.0] (2026-10-10)

server-kit 0.7.0: the backend half of billing round 0.33 (ui-kit 0.33,
`docs/billing-harmonization.md` §14, decisions 18–25; §14.16 wins). One shared Paddle
client behind a provider-neutral port, the `app` tag for one account and three apps, the
codes the routes answer before and around the provider, the notice decision, the
deletion's cancellation and its undoing, and the test helpers that replace each app's
fixtures. Breaking for an app that switches billing on with Paddle (below).

### ⚠ BREAKING CHANGES

* **billing:** switching on with `billing_provider = paddle` also needs `billing_app` (the
  app's tag, set in code: `billing_app: str | None = "keksdose"` in the app's `Settings`)
  and an API environment that resolves and agrees with the key: `billing_environment`, or
  — unset — the key's prefix (`pdl_sdbx_apikey_`, `pdl_live_apikey_`). A legacy key without
  a prefix needs `billing_environment`; a sandbox key with `billing_environment=live` (or
  the reverse) fails at start. An app's test settings that switch billing on with Paddle
  add `billing_app` (§14.2, §14.3).
* **billing:** the `SubscriptionRow` protocol reads `provider_customer_id` (for
  `at_provider`, §14.5). Every app's row has the column; a hand-made fake without it no
  longer satisfies the protocol.
* **billing:** `PlanChangeResponse` gains `usage` (required: `of(previous_plan, plan,
  usage)` fills it from its third argument, as every app builds it), and `previous_plan`
  may be `None` — an account that had no subscription (§14.12).

### Added

* **billing:** the provider's port and the Paddle client (§14.2), lifted from kastlan
  c0b1a24. httpx is the new **`billing` extra** (`billing = ["httpx>=0.28.0"]`), imported
  lazily, so `import eifi1_server_kit.billing` never needs it.
  * **provider:** `BillingProviderClient` — `checkout_url(*, price_id, custom_data,
    customer_id=None, locale=None)`, `portal_url(*, customer_id, subscription_id=None,
    target="overview")` (`PortalTarget`: `overview`, `cancel`, `payment_method`),
    `cancel(*, subscription_id, immediately=False)`, `remove_scheduled_cancel(*,
    subscription_id)`; `NoProviderClient` (every call 503 `billing_not_configured`);
    `billing_provider_client(settings, *, client=None)`, which never raises for the
    settings; `sold_plan(catalogue, request, *, sold=None)` (422
    `billing_plan_not_sold`; kastlan answered 503); `require_new_checkout(row, now)` (409
    `billing_already_subscribed`, a payer who bought under a grant included);
    `cancel_for_deletion(row, client)` → `CancelOutcome` and
    `resume_after_withdrawal(row, client)` → `ResumeOutcome`, which never raise (§12.37,
    §14.8: at the period's end, a paused subscription at once; undone through Paddle's
    `PATCH /subscriptions/{id} {"scheduled_change": null}`); `CHECKOUT_RETURN_PARAM`,
    `CHECKOUT_RETURN_VALUE`, `checkout_return_url(app_base_url, path)` (§14.4).
  * **paddle:** `PaddleClient(api_key, *, environment, app=None, checkout_page_url=None,
    hosted_checkout_url=None, timeout=15.0, client=None)`: the transaction with the app's
    tag added by the client and the pay page as `checkout.url`, or the hosted checkout's
    `?transaction_id=…&locale=…`; the portal's `cancel` and `payment_method` links; one
    injected `httpx.AsyncClient` (else one per call); no retry; one log line per failure,
    never the body or the key. `PaddleError(BillingError)` with `status`, `paddle_code`,
    `paddle_detail`, `request_id`: 502 `billing_provider_unavailable`, or 503
    `billing_not_configured` for a 401/403 (logged at ERROR); a 2xx without the fields
    read is a 502, not kastlan's `KeyError`. `paddle_environment_of(api_key)`,
    `PADDLE_API_BASES` (the kit's constant: no base URL setting), `PADDLE_API_VERSION`,
    `PADDLE_TIMEOUT_SECONDS`.
* **billing:** four codes, each with the `billing_` prefix (decision 22), in
  `BILLING_ERROR_STATUS` and `BILLING_ERROR_DETAIL`: `billing_provider_unavailable` 502,
  `billing_not_at_provider` 409, `billing_already_subscribed` 409, `billing_plan_not_sold`
  422. ui-kit 0.33's `BillingErrorCode` reads the same words.
* **billing:** settings (§14.2): `PaddleEnvironment` (`sandbox`, `live`), `billing_app`,
  `billing_environment`, `billing_checkout_page_url` (the pay page on the app's pay host)
  and `billing_hosted_checkout_url` (kastlan's, same variable name; wins over the pay
  page), the URLs `https://` or `http://` on localhost; `billing_api_environment()` (503
  when unknown or disagreeing with the key) and `verify_billing_webhook(provider, raw_body,
  headers, *, now=None)`, the signature check with the deployment's secret AND its
  tolerance — kastlan and Kurvenschmiede called it without `tolerance=`.
* **billing:** the `app` tag (decision 18, §14.3): `APP_KEY = "app"`,
  `checkout_custom_data(payer_ref, *, app=None)`, `NormalisedEvent.app`, and
  `parse_webhook_event(provider, raw_body, *, app=None)`: given the app, another app's
  event and an untagged one are `None` (200, never recorded or dispatched), logged — the
  untagged at WARNING — and never matched by the provider's customer id.
* **billing:** `BillingOverview.at_provider`, from the row's `provider_customer_id`
  (§14.5), and `PortalRequest {target}` (`extra="forbid"`), the portal's optional body.
* **billing:** `PlanChangeResponse.kept_beta` and `comped_until`, and `of(…, *,
  kept_beta=False, comped_until=None)` (§14.12): what ui-kit's `usePlanChangeResult`
  reads.
* **billing:** notices (§12.22, §14.7): `billing_notice_due(row, now, *, launch, sent,
  ahead=NOTICE_AHEAD, late_limit=NOTICE_LATE_LIMIT)` → `BillingNotice(kind, ends_at,
  days_left)` with `.key`, the row's `billing_notice_sent` marker; `BillingNoticeKind`,
  `NOTICE_AHEAD` (7 days), `NOTICE_LATE_LIMIT` (3 days), `NOTICE_STATUSES`. A beta row's end
  is the launch plus 12 months (kastlan's `due_notices` read the stored end only); no grant
  notice while a paid period runs past it. `billing_notices_owed(candidates, now, *,
  settings)` → `OwedNotice(payer, kind, ends_at, days_left)` over `NoticeCandidate`s:
  nothing while billing is off, no deactivated account, none with a deletion request.
* **billing.testing** (§14.9), in the wheel, not re-exported: `paddle_event(step, *,
  payer_ref, price_id, app=None, at=None, subscription_id, customer_id, event_id=None,
  period_end=None)` with `PADDLE_STEPS` and `PADDLE_STEP_PERIODS` — keksdose's and
  Kurvenschmiede's five steps and the scheduled cancellation, the cancelled step without a
  period; `sign_paddle`, `signed_paddle_event`; `post_signed` (localhost only);
  `FakeBillingProvider` (records `checkouts`, `portals`, `cancels`, `resumes`; `fail=True`);
  `PaddleApiFake` (an `httpx.MockTransport` handler with `fail_with` and `unreachable`) and
  `PADDLE_API_EXAMPLES`, Paddle's documented answers.
* The API export lists `eifi1_server_kit.billing` against §10 and §14.

### Deprecated

* **billing:** Lemon Squeezy (decision 25, §14.13): `BillingProvider.LEMONSQUEEZY`,
  `map_lemonsqueezy_event`, `LEMONSQUEEZY_EVENT_KINDS`, `LEMONSQUEEZY_STATUSES`,
  `verify_lemonsqueezy_signature`, `LEMONSQUEEZY_SIGNATURE_HEADER`, and the numeric variant
  ids `billing_price_ids` accepts. Marked in the docstrings; still working, with no
  runtime warning (the apps run with `error::DeprecationWarning`); removed in 0.8.
  Kurvenschmiede's `/webhooks/lemonsqueezy` test answers 422 then.

### Docs

* The billing package's docstring: "one request each for checkout, portal, cancel and
  undoing a cancel, through `billing.paddle`, only with the `billing` extra". The webhook
  recipe uses `verify_billing_webhook` and `parse_webhook_event(…, app=…)`.

## [0.6.1] (2026-10-09)

From the apps' 0.32 adoptions (kastlan, keksdose, Kurvenschmiede). Additive: no public
name is removed or renamed, and every new argument and setting defaults to 0.6.0's
behaviour.

### Added

* **billing:** `PlanOut`, a plan on the wire for `GET /billing/plans` (§4): `{code, prices,
  limits, sort}` with the prices nested currency → interval → gross minor units — ui-kit's
  `PlanPrices`, which `BillingPlan.prices` takes as it is. `PlanSpec.prices`' `(currency,
  interval)` keys can't cross JSON, so each app invented its own list (kastlan sent
  `[{currency, interval, amount}]` and converted it in the page). A combination not sold
  is absent, never `0`; unlimited is `null`; names and feature lines stay the app's i18n
  (§3.1). `PlanOut.from_spec(plan)` nests the prices in a fixed order (CHF, EUR; month,
  year), and `plans_out(catalogue)` answers the route in `sort` order. From kastlan's 0.32
  report. The prices are typed `PlanPrices` and `PlanIntervalPrices`, TypedDicts with a
  key per currency and per period and no others, so openapi-typescript generates
  `{CHF?: {month?: number; year?: number}; EUR?: …}`, ui-kit's type, without a cast: a
  dict keyed by the enums carried them only as `propertyNames`, which it drops. From
  keksdose's 0.32 report.
* **billing:** `effective_comped_until(row, launch)`, when a row's free grant ends as the
  kit reads it — for a banner's "free until …" — and a `launch=None` keyword on
  `grant_holds`, `in_good_standing`, `dispatch` and `BillingOverview.from_row` (see
  Fixed).
* **billing:** `BillingSettings.billing_signature_tolerance`, Paddle's timestamp window in
  seconds, for the route to pass to `verify_webhook_signature(…, tolerance=…)`. The
  default stays Paddle's five seconds (its docs: "Our SDKs have a default tolerance of
  five seconds between the timestamp and the current time"); a scale-to-zero host, whose
  cold start can eat them, widens it in its environment — keksdose runs 60.
  `PADDLE_SIGNATURE_TOLERANCE` is unchanged. From keksdose's 0.32 report.
* **billing:** `DuplicateEventError`: `EventStore.record` may raise it when its insert hits
  the unique `(provider, event_id)` — a delivery that raced another past `seen` — and
  `dispatch` answers `DispatchOutcome.DUPLICATE`, as for an event seen before;
  `webhook_answer` answers it 200 wherever it is raised. It replaces the savepoint recipe,
  which can't nest on SQLite's driver in the apps' tests. The `seen` path is unchanged.
  From keksdose's 0.32 report.

### Fixed

* **billing:** a beta row stored without an end — the apps' beta migrations and every
  registration before the launch date is known write `comped_until = None` — no longer
  reads as free for good. Given the launch date it ends at `beta_comped_until(launch)`,
  resolved at read time, so a moved launch date needs no data change (§3.2).
  `BillingSettings.billing_standing` passes `billing_launch_at` itself, and
  `BillingOverview.from_row(…, launch=…)` shows the effective end. An explicit
  `comped_until` wins over the launch, an operator's grant (`manual`) without an end keeps
  none, and without a launch date — switching billing on does not require one — a beta
  row holds as in 0.6.0. From Kurvenschmiede's 0.32 report.
* **billing:** an empty `<APP>_BILLING_*` variable reads as unset, so an `.env` template
  can list them all empty: `BILLING_LAUNCH_AT=` was no datetime, and `BILLING_PRICE_IDS=`
  failed in pydantic-settings' JSON decoding before any validator ran. The mixin leaves
  its own blank fields at their defaults (an app's own fields are untouched), and the
  price ids carry pydantic-settings' `NoDecode` (imported where it is installed; the kit
  still doesn't depend on it) and are decoded by the mixin. pydantic-settings joins the
  dev dependencies, for the tests. From keksdose's 0.32 report.

### Docs

* README and `BillingSettings`: a test that monkeypatches `billing_price_ids` passes the
  parsed shape, lists of ids (`{"pro": {"CHF": {"year": ["pri_test"]}}}`). The string →
  list step, the keys' normalisation and the one-id check are the field's validation,
  which runs when the settings are built, never on assignment; a bare string is read
  character by character (`billing_price_id` answers `"p"`). From kastlan's 0.32 report.
* `row_changes` hands `status`, `source` and `provider` back as the kit's `StrEnum`s; they
  compare equal to and store as their string values, so an app writing `.value` sees no
  difference. From Kurvenschmiede's 0.32 report.
* `in_good_standing(None)` is true, so with RLS on the subscription table a guest who
  reads the payer's row back as nothing makes the gate FAIL OPEN: read the payer's row
  with the bypass, or treat a missing row as an error where one must exist. From
  keksdose's 0.32 report.
* `PlanChangeRequest`: a running beta grant given no `comped_until` keeps its beta — only
  the plan moves, and the beta still ends at the launch plus 12 months — or a pre-launch
  plan move would be free for good (keksdose's `kept_beta`). The kit writes no row, so the
  rule is the app's. From keksdose's 0.32 report.

## [0.6.0] (2026-10-08)

The backend half of the billing round and of the text-size round (ui-kit 0.32,
`docs/billing-harmonization.md` §10 with §12, and `docs/text-size-harmonization.md` §6
with §10.6). Additive but for the two notes under Changed.

### Added

* **billing:** a new subpackage, Layer 1 like the rest: no tables, no routes, no provider
  SDK, no request to a provider.
  * **settings:** `BillingSettings`, a mixin: `billing_enabled` off by default;
    `billing_provider` (`BillingProvider`: `paddle`, `lemonsqueezy`), `billing_api_key` and
    `billing_webhook_secret`, all three required to switch on; `billing_price_ids` keyed by
    plan, currency and interval (a list keeps retired price ids findable);
    `billing_launch_at`. `require_billing_enabled()` (404 `billing_disabled`),
    `billing_price_id()` (503 `billing_not_configured`), `billing_price_ref()` →
    `PriceRef`, `billing_plan_for_price()`, `billing_webhook_key()`, `billing_standing()`
    (everyone is in good standing while billing is off).
  * **plans:** `PlanSpec(code, limits, prices, sort)` with gross prices in strict integer
    minor units keyed by `(currency, interval)`; `plan_catalogue()` (no duplicate codes,
    the same dimensions in every plan); `normalize_plan()` (lowercase, so keksdose's
    uppercase history reads the same); `check_limit(plan, dimension, used, *, adding=1)`
    raising `PlanLimitError`, 402 `{detail, code: "plan_limit", dimension, plan, limit,
    used}`; `dimensions_over_limit()`; `BillingCurrency` (CHF, EUR), `BillingInterval`,
    `CURRENCY_EXPONENTS`, `minor_to_decimal()`.
  * **standing:** `SubscriptionStatus`, `SubscriptionSource`, the `SubscriptionRow`
    protocol; `in_good_standing(row, now, *, retry_grace=None)` per §3.3 with §12.7 (no
    row: always), §12.9 (an empty trial end waits) and §12.11 (after a grant, the
    provider's paid period); `grant_holds()`; `trial_ends_at()` (30 days),
    `beta_comped_until()` (12 calendar months), `is_beta()` by the invitation's date.
  * **gate:** `billing_write_allowed(method, path, *, standing, allow=frozenset())`, the
    demo's shape with the payer's standing as an input, and `refuse_billing_read_only(in_good_standing,
    what)` for an app's own choke points (§12.2).
  * **webhooks:** `verify_webhook_signature()` with `verify_paddle_signature()` (`ts`,
    `h1`, 5 s tolerance, secret rotation) and `verify_lemonsqueezy_signature()`, both with
    `hmac`; the normalised vocabulary `EventKind`, `NormalisedEvent`,
    `parse_webhook_event()` with `map_paddle_event()` and `map_lemonsqueezy_event()`,
    `PoisonEventError`, `checkout_custom_data()`; the `EventStore` port and
    `dispatch(event, store, apply, *, load, plan_for_price, now=None)` with the ordering
    guard, an operator's grant beating provider events (§12.11) and a replaced
    subscription's late end skipped; `row_changes()`; `webhook_answer()` (unknown and
    duplicate 200, poison 200 and logged, transient 500).
  * **schemas:** `BillingStatus`, `BillingOverview` (`from_row`), `CheckoutRequest`,
    `CheckoutAnswer`, `PlanChangeRequest`, `PlanChangeResponse` (`of`), `SyncRefusal`.
  * **errors:** `BillingError` (`billing_disabled` 404, `billing_read_only` 402,
    `billing_not_configured` 503, `invalid_signature` 400) and `PlanLimitError` join
    `CONTRACT_ERRORS`, so `install_contract_error_handlers` answers them.
* **user_admin:** `AdminAction.PLAN` (`"plan"`, keksdose's word) at the `acknowledge` level
  (billing §6). keksdose's stored rows read as the kit's action, and its type-ignore on
  `AdminActionRow` can go.
* **auth:** the account's text size and contrast (text-size §6, §10.6): `TEXT_SIZES`
  (`normal`, `large`, `xlarge`), `CONTRAST_MODES` (`system`, `standard`, `more`), their
  types `TextSize` and `ContrastMode`, and optional `text_size` and `contrast` on
  `UserResponse` (`None` = never chosen) and `ProfileUpdate`.
* The API export lists `eifi1_server_kit.billing` against `docs/billing-harmonization.md`
  §10.

### Changed

* **auth:** `PROFILE_NOT_NULLABLE` names `text_size` and `contrast` too, so an explicit
  `null` on them is refused like on a name ("System" is the stored way back). An app that
  passes `PROFILE_NOT_NULLABLE` to `apply_patch` with a model NOT derived from the kit's
  `ProfileUpdate` gets `no such field` until its model has both fields.
* **user_admin:** `AdminActionRow.action` reads `"plan"` as `AdminAction.PLAN` (equal to
  `"plan"` as before).

### Fixed

* **user_admin:** `admin_action_record` keeps an app's own action as written
  (`"reseed_demo"`), as `AdminActionRow` reads it back since 0.5.1; it used to raise
  `'…' is not a valid AdminAction`. A known value is still stored as the enum's value, and
  an empty or blank action is still a `ValueError`. Found by keksdose after adopting 0.5.1.

## [0.5.1] (2026-10-07)

From the apps' 0.31 adoptions (kastlan, keksdose).

### Fixed

* **user_admin:** `AdminActionRow.action` takes the app's own action as a string (keksdose's
  `plan`), as `admin_action_record` already did. `FACT_SUFFIXES` gains `revoked` and
  `valid` (`api_tokens_revoked` is a fact, not a secret), and `SECRET_VALUE_PATTERNS`
  catches a Web Push endpoint under any key (a capability URL). The README now
  recommends a planted-secret byte check in the export test as well.
* **limiter:** `client_ip` logs once per process when an `X-Forwarded-For` is shorter than
  `trusted_hops`, so a mis-measured hop count, which puts every caller into one window,
  shows up in the log.
* **auth:** `Budget.limiter()` defaults its clock to `time.monotonic`, like every other
  limiter in the kit, so a per-demo budget is one call.
* **demo:** `refuse_demo` says "Not possible for a demo account: …" (and `DEMO_REFUSED`'s
  default detail "Not possible for a demo account"). It also refuses an admin acting ON a
  demo account, and "in the demo" read wrongly from that side. The code is unchanged.

## [0.5.0] (2026-10-07)

The backend half of the settings round and of the landing and demo round (ui-kit 0.31,
`docs/settings-harmonization.md` §7.2 and `docs/landing-demo-harmonization.md` §7.2), the
feedback triage step READY (`docs/feedback-harmonization.md` §8.2), and the API export
the ui-kit showcase's "Server kit" group is built from. Additive, apart from the rework
status below: no public name is removed or renamed.

### Changed

* **feedback:** a rework sent by an admin goes back to `READY`, no longer to `OPEN`
  (`plan_update` decides it from `is_admin`); anyone else's still goes to `OPEN`. The
  author's lane is OPEN / READY / IN_PROGRESS, and the refusal says so.
  `AWAITING_STATUSES` gains `OPEN`, as the kit's does.
* **auth:** `TokenResponse`'s docstring no longer describes keksdose's 60-minute demo
  token: a demo's token lives to the account's end (`expires_at`).

### Added

* **user_admin:** `UserListResponse.levels` (action → `ConfirmationLevel`, so a roster
  renders the right confirmation before its first request) and `SUMMARY_ACTIVE_ADMINS`,
  the `summary` key the last-admin lock reads. kastlan's and Kurvenschmiede's list shape.
* **settings:** a new module (settings §6).
  * `apply_patch(obj, update, *, not_nullable, defaults=None)`: §6.1's rules 1–3 over a
    body's `model_fields_set`, for PATCH and PUT bodies alike — an omitted field keeps its
    value, a `null` clears (or resets to `defaults[name]`), a `null` on a `not_nullable`
    field raises `PatchNullError` before anything is written. Writes onto an object or a
    mapping; answers the fields written. A model without `extra="forbid"` and a guard name
    that is no field are programming errors.
  * `PatchNullError`: 422, `code: "not_nullable"`, `fields: [...]`; in `CONTRACT_ERRORS`.
  * `canonical_locale(tag, offered)`: case and `_` normalised, an exact offered tag, else
    the language's offered tag (`de`, `de-DE` → `de-CH`), else `None`.
    `parse_accept_language(header, offered)`: the best offered locale by q-value.
  * `profile_update_model(offered, name="ProfileUpdate")`, and the `offered_locales` knob
    on `auth.ProfileUpdate` it sets: the locale goes through `canonical_locale` before the
    pattern, and an unoffered language is a 422. Unset, nothing changes.
* **demo:** a new module (landing-demo §5–§7).
  * `DemoSettings` (`demo_session_enabled` False, `demo_user_max_age_hours` 24,
    `demo_session_max_live` 500, `demo_session_rate_max` 5,
    `demo_session_rate_window_seconds` 3600), for the app's settings to inherit.
  * `DemoGate(settings, reap_limit=20).admit(ip, *, reap, count_live, is_ready, now=None)`
    → `DemoAdmission(now, cutoff, reaped)`: §5.1's order around the app's async
    callbacks (`DemoReaper`, `DemoCounter`), the cap counting live users only.
  * `DemoErrorCode`, `DemoError(code, detail=None, *, retry_after=None)` with
    `DEMO_ERROR_STATUS` and `DEMO_ERROR_DETAIL`; in `CONTRACT_ERRORS`.
  * `demo_write_allowed(method, path, allow=frozenset())` (`READ_METHODS`; the allow-list
    is the app's, `"METHOD /path"` with `{name}` for a segment) and
    `refuse_demo(user_is_demo, what)`.
  * `demo_address(domain)`, `is_demo_address(email, domain=None)`, `demo_password()`,
    `DEMO_FIRST_NAME`, `demo_expires_at(created_at, settings)`, `stale_cutoff(now,
    settings)`.
* **limiter:** `client_ip(headers, peer, *, trusted_hops)`, counted from the right of
  `X-Forwarded-For` (landing-demo §5.1) — the left-most entry is the client's to write.
  `UNKNOWN_CLIENT`.
* **auth:** `TokenResponse.expires_at` and `UserResponse.demo_expires_at`, optional, of the
  new type `UtcDateTime` (ISO-8601 in UTC; a naive value is read as UTC).
* **errors:** `contract_error_response` puts a refusal's `headers` on the answer
  (`DemoError`'s `Retry-After`).
* **docs:** `scripts/export_api.py` writes `dist/server-kit-api.json` (format
  `eifi1-server-kit-api`, version 1: every module's members, signatures, docstrings,
  fields, enum values and methods, its ui-kit contract, and sample mails in `en` and
  `de-CH`); `check.sh` runs it after `uv build`, so every release attaches it.
  `limiter`, `cors`, `uploads` and `errors` gain an `__all__`.

* **feedback:** `FeedbackStatus.READY` (feedback contract §8.2, keksdose live #396), the
  triage step between `OPEN` and `IN_PROGRESS`: OPEN is "filed, not yet triaged", READY
  "released for implementation". `initial_status(author_is_admin=, crash=False)` → READY
  for an admin's own report, OPEN otherwise and for every crash; `rework_status(
  actor_is_admin=)`. `AUTHOR_EDITABLE_STATUSES` gains READY; the reworkable set is the
  same five. An app with a database enum adds the label (`ALTER TYPE feedbackstatus ADD
  VALUE 'READY' AFTER 'OPEN'`).

## [0.4.0] (2026-10-07)

The user-administration half of the user-management round (ui-kit 0.30.0,
`docs/user-admin-harmonization.md` §7): the admin rules and their confirmation levels,
the user list's query, the audit row, the wire shapes, the two-stage deletion, the
account export and the email change's token. With it, Kurvenschmiede's mail findings: a
whole HTML document, and a Reply-To.

### ⚠ BREAKING CHANGES

* **mail:** `render_message` takes `subject` and `lang` (keyword, required) and returns a
  whole HTML document; `MailText.render` takes `lang` (required), the language its row is
  written in. No app calls the kit's mail module yet. The one-call replacement for
  `pick(locale, texts).render(link=…)` is `render_mail(locale, texts, link=…)`, which
  passes the row's own language.

### Added

* **user_admin:** a new subpackage, Layer 1 like the rest.
  * **rules:** `refuse_self(actor_id, target_id)` and `refuse_last_admin(target_is_admin=,
    active_admins=, change_removes_admin=)` (Kurvenschmiede's rules; kastlan counts per
    company); `confirm_email_matches` (normalised, caseless, a `+tag` kept);
    `require_confirmation(level, target_email=, acknowledged=, confirm_email=)`:
    acknowledge takes the checkbox or the typed address, type_email the address only.
  * **actions:** `AdminAction`, the §4.3 vocabulary; `ConfirmationLevel` and
    `CONFIRMATION_LEVELS`, the §4.2 table: `type_email` for deactivate, erase, transfer
    and the user's own deletion request; `acknowledge` for a role or a forced password
    change. `confirmation_level(action, at_least=)` treats the contract's level as a
    floor, which an app may raise (keksdose's password-wrap rule) and never lower.
  * **roster:** `parse_roster_query(…)` → `UserListQuery`, or `RosterQueryError` (422).
    The sort keys are `SORT_KEYS`; the contract's `-key` and DataTable's `key.desc` both
    work, each key once, and the default is newest first. The states are
    `STATE_TOKENS`: §3.1's plus keksdose's `verified`, comma-separated or repeated, and
    an app may narrow or widen them. Roles can be checked against the app's own; limit
    1–200; `q` is trimmed, with `search_pattern` for `LIKE`.
  * **audit:** `admin_action_record(action, actor_id=, target_user_id=, target_email=,
    detail=, company_id=, now=)` returns the row's fields. `company_id` is included only
    when given, and `now` is stored as given. `audit_detail` refuses whatever could carry
    content or a secret (§9.6, Kurvenschmiede's encrypted columns): a string must be a
    short token, keys may not be named like secrets nor values shaped like them, and the
    rest is JSON scalars, lists and objects at most three deep and 2 KB.
  * **schemas:** `AdminUserRow` (the `UserResponse` core plus `last_login_at`,
    `password_change_required_at`, `deletion_requested_at`, `deletion_scheduled_at`, the
    reviewer scope and `extra`) and `UserListResponse[RowT]`. `ActionConfirmation
    {acknowledged, confirm_email?}` underlies `ActiveChange`, `RoleChange`, `RolesChange`
    and `MailRequest` (`MailKind`). `MailResult` refuses a link unless mail goes to the
    console. Also `InvitationCreate`, `InvitationRow`, `InvitationStatus`,
    `invitation_status(…)`, `ReviewerUpdate`, `PersonRef`, `AdminActionRow`,
    `EmailChangeRequest`, `EmailChangeConfirm` and `DeletionRequest`.
  * **deletion:** `DeletionMode` (`after_days`, `operator`) and
    `deletion_schedule(now, mode, days=30)`. `deletion_due(requested_at, days, now,
    scheduled_at=)` never erases before the promised date.
    `deletion_mail_retention_note(backup_days=7, log_days=30)` gives the mail's numbers.
  * **export:** `export_envelope(app, account, data, now)` (`"eifi1-account-export"`,
    version 1), `export_filename`, `EXPORT_PER_USER` and `NEVER_EXPORT`.
    `assert_no_secrets` / `secret_paths` → `ExportSecretError`, for the app's test over a
    full export; `allow=` covers a false positive.
  * **sensitive:** `looks_secret_key`, `looks_secret_value` and `looks_secret`, the one
    heuristic the audit detail and the export share.
  * **errors:** `AccountErrorCode` (`last_admin`, `self_action`, `other_companies`,
    `household_has_members`, `confirmation_required`, `confirmation_mismatch`, all 409;
    `password_incorrect`, 400, for a wrong current password on a signed-in route, so a
    client never reads it as an ended session) and `AccountError(code, detail=None,
    extra=None)`.
* **auth:** `AuthErrorCode.TOKEN_EXPIRED` (`token_expired`, 400), which the ui-kit has
  since 0.29.1. Also `EMAIL_CHANGE_TTL` (48 h), `OneTimeTokenKind` (`password_reset`,
  `verification`, `invitation`, `email_change`), `ONE_TIME_TOKEN_TTLS` and
  `EMAIL_CHANGE_TOKEN_KIND`.
* **mail:** `render_mail(locale, texts, link=, **values)` and `pick_entry(locale, texts)`
  → `(key, row)`. `ResendClient(reply_to=)` sends `"reply_to": [address]`.
  `support_address(from_address)` gives `support@<domain>`, the default of each app's
  `*_EMAIL_REPLY_TO` (Cloudflare Email Routing is live on all three domains).
* **errors:** `AccountError` and `RosterQueryError` join `CONTRACT_ERRORS`.
  `contract_error_response` writes a refusal's `extra` fields beside `detail` and `code`,
  never in their place.

## [0.3.0] (2026-10-06)

The account half of the sign-in and sign-up harmonisation (ui-kit 0.29.0,
`docs/auth-harmonization.md` §8). Additive: no name is removed or renamed.

### Added

* **auth:** a new subpackage, Layer 1 like the rest — no database, no app `User`, no
  routes, and no JWT signing (each app keeps its library).
  * **accounts:** `normalise_email` (trim + lower-case, never strips a `+tag`);
    `tagged_variant` (keksdose's `taggedEmail`); `invitation_accepts` (the exact address
    or the app's own tag on it); `verified_by_invitation` (the exact address only — a
    tagged sign-up verifies by its own mail); `addresses_for_reset` (the submitted address,
    then its tagged variant); `registration_decision` → `RegistrationDecision`
    (`FIRST_ADMIN` / `INVITED` / `CLOSED`) with `parse_env_list` / `env_list_match` — the
    environment list only guards the bootstrap: when set, the first account must be on it,
    and it grants nothing after; `full_name` ("First Last"; hu "Last First"; zh
    "LastFirst" for a name in CJK script, a Latin name as written); `name_incomplete` (never for a demo); `erasure_identifiers` (the email,
    the old display name, the full name in every order, longest first, never a bare first
    or last name) for `feedback.anonymise_feedback`.
  * **tokens:** `mint` → `MintedToken(raw, digest)`, `hash_token`, `is_expired`;
    `RESET_TTL` 1 h, `VERIFY_TTL` 48 h, `INVITE_TTL` 14 d. `access_claims`,
    `refresh_claims`, `challenge_claims` (`ChallengeKind`) build `{sub, type, iat, exp}`
    with a fractional `iat` and refuse an `extra` that overrides them or carries a name,
    an email or a locale; `token_is_revoked(iat, sessions_invalid_before)` is keksdose's
    exact, fail-closed check. `ACCESS_TOKEN_LIFETIME` 24 h and `REFRESH_TOKEN_LIFETIME`
    30 d as the settings' defaults.
  * **limits:** `AuthLimiters` — login, the 2FA / set-password steps (per IP and per
    challenge subject), registration, the reset request (10 / h per IP, 3 / h per address),
    verification resends — each a `Budget` an app may replace; `LoginFailureThrottle` and
    `login_failure_delay`: failures per address slow the answer down (five free, then 1 s
    doubling to 30 s) and never lock it out, because a lock per address is a
    denial-of-service lever.
  * **schemas:** `RegisterRequest`, `LoginRequest`, `TokenResponse[UserT]`,
    `TwoFactorChallenge`, `PasswordChangeChallenge`, `UserResponse` (computed, read-only
    `display_name` and `name_incomplete`; the `name_completion_exempt()` hook),
    `ProfileUpdate` (`extra="forbid"`, explicit nulls refused); the types `Email` (no
    `email-validator` needed), `NewPassword` (8 characters, 72 bytes), `ExistingPassword`,
    `PersonName` (1–120 after trimming), `LocaleTag`.
  * **errors:** `AuthErrorCode` (`invalid_credentials`, `registration_closed`,
    `email_taken`, `invitation_invalid`, `invitation_expired`, `token_invalid`) and
    `AuthError(code, detail=None)` with `status_code` and `code`, in `CONTRACT_ERRORS`.
* **mail:** a new module. `MailText`, `MailMessage`, `pick(locale, texts)` (the exact tag,
  its language, then `de-CH` → `de` → `en`), `render_message` (keksdose's layout, every
  part escaped, the link required http(s) and escaped in the `href`), the `Mailer`
  protocol, `ConsoleMailer` and `ResendClient` — behind the new optional `mail` extra
  (`httpx>=0.28`): injected key and sender, a timeout per attempt, one retry only on a
  transport error, 429 or 5xx under one `Idempotency-Key`, never raises, never logs the
  recipient. `List-Unsubscribe` waits for the notifications round.
* **errors:** `contract_error_response` adds `"code"` to the body for a refusal that
  carries one; every other refusal answers exactly as before.
* **translation_review:** `area_like_patterns(areas)` and `LIKE_ESCAPE` — `in_areas` as
  SQL `LIKE` patterns, for a listing that filters by area in the query (Kurvenschmiede's
  finding: its SQL filter bypassed the `kit.<area>.` arm).
* **limiter:** `SlidingWindowRateLimiter.count(key)` and `forget(key)`.

## [0.2.1] (2026-10-05)

The legal harmonization's backend half (ui-kit 0.28.0). A patch: no name is added,
removed or renamed.

### Fixed

* **translation_review:** `in_areas(key, areas)` also matches `kit.<area>.` — the kit's
  wording for an area, flattened under `kit.` in every app. ui-kit 0.28 moves the legal
  pages' shared sections into the kit, so a reviewer granted `["legal"]` was refused
  `kit.legal.*` (hidden rows, 403 on a verdict) and the lawyer could not review the text
  all three apps share. The same rule as the kit's `keyInArea`.
* **cors:** the module docstring no longer speaks of the SPA's refresh cookie; no app has
  one (the refresh token travels in the JSON body).

## [0.2.0] (2026-10-04)

What keksdose asked for on switching to 0.1.0. Additive: no name is removed or renamed,
and every new parameter defaults to the canon's behaviour.

### Added

* **errors:** `install_contract_error_handlers(app)` registers `contract_error_response`
  (`{"detail": str(exc)}` at `exc.status_code`) for every class in `CONTRACT_ERRORS`, so a
  kit refusal no endpoint caught keeps its 403 / 413 / 415 / 422 beside an app-wide
  `ValueError` → 400 handler (keksdose's and Kurvenschmiede's). Starlette resolves
  handlers along the MRO, so the order of registration does not matter.
* **uploads:** `read_capped_upload(file, max_bytes)` reads a Starlette `UploadFile` one
  byte past the cap and no further: over it `UploadTooLargeError` (413), empty
  `EmptyUploadError` (400). `check_upload`'s docstring points at it instead of telling
  each app to write the read itself.
* **uploads:** `ensure_decodable_image(data, media_type)` behind the optional `images`
  extra (`pillow>=11`): keksdose's dev#510 guard, lifted as it is — Pillow opens any
  `image/*` and `verify()`s it (no `load()`), every failure is `NotAnImageError` (400), the
  decompression-bomb limit is Pillow's own `MAX_IMAGE_PIXELS`, and non-image types and
  `UNDECODABLE_IMAGE_TYPES` (HEIC/HEIF) pass unparsed. A truncated PNG or WebP is refused;
  a JPEG or GIF cut off mid-raster still passes. Without the extra every call raises
  `ImportError` naming it.
* **translation_review:** `TranslationLocaleError` and `TranslationAreaError` carry
  `status_code = 422`, `TranslationAccessError` `403` (keksdose's mapping), and are in
  `CONTRACT_ERRORS`.

### Fixed

* **uploads:** declared `text/plain` without a NUL byte is text in any encoding again —
  keksdose's policy, which its support chat shares; 0.1.0 took Kurvenschmiede's UTF-8 rule
  and refused a Windows-1252 export with a 415. Text is only ever served as an
  `attachment`, so its encoding is no security property. `is_plain_text`, `sniffed_type`,
  `check_upload` and `store_attachment` take `require_utf8_text=False`;
  **Kurvenschmiede passes `True`** to keep its rule.

### Docs

* `decide_crash`'s candidate is the newest row with the fingerprint whose status is NOT
  terminal — the app's query filters `TERMINAL_STATUSES` (keksdose
  `feedback_service.py:312-318`); the newest row of any status filed a duplicate when an
  older row was re-opened after a newer one was settled (kastlan's finding).
* README: the 50 000-character `body` cap and the 8 KB `context` cap are behaviour changes
  for an app switching over (a rework on a long body answers 422; a huge URL in `context`
  can refuse a report — the ui-kit will cap it client-side); how each app installs the
  error handlers.

## [0.1.0] (2026-10-04)

Layer 1: the cross-app contracts as code (`docs/feedback-harmonization.md` §3 in
`Eifi1/ui-kit`), lifted from keksdose's backend with a `file:line` citation on every rule.

### Added

* **feedback:** the contract's schemas (`FeedbackCreate`, `FeedbackUpdate` with the
  explicit-null guard, `FeedbackResponse`, `FeedbackAttachmentResponse`,
  `CrashReportCreate` with `origin` / `environment`, `CrashReportResponse`), the 7
  statuses and 5 categories, the status sets and limits; `plan_update` (author lanes,
  server-side rework re-open, `resolved_at` enter/leave, CRASH refusal) as a pure
  function over the stored status and body; rework bodies (`append_rework`,
  `rework_count` anchored on `^---\s*REWORK\b`, `split_body_attachments`); crash filing
  (`crash_fingerprint` byte-identical to keksdose's, pinned by golden vectors;
  `decide_crash` fold-or-file; title, body and context builders); erasure
  (`FEEDBACK_CONTEXT_KEEP` with `environment`, `scrub_text`, `anonymise_feedback`,
  `attachment_keys_to_purge`); `AttachmentUrlPolicy` for `screenshot_url` AND
  `attachment_urls`, with each app's key pattern; `stamp_identity` and the 8 KB context cap.
* **uploads:** type detection by magic bytes (Kurvenschmiede's `sniffed_type`, no
  Pillow), `check_upload` with the contract's 400 / 413 / 415 refusals as exceptions,
  `store_attachment` over an app-supplied `save`, `inline_or_attachment`, a header-safe
  `content_disposition`.
* **limiter:** keksdose's `SlidingWindowRateLimiter` and a per-app `FeedbackLimiters`.
* **cors:** `ExtraOriginCorsMiddleware` with per-path methods and headers, never
  `Allow-Credentials`, stripping `CORSMiddleware`'s leak; `assert_outside_cors_middleware`;
  `parse_extra_origins`.
* **translation_review:** the review wire shapes, the `kit.` key scope, grants over an
  app's locales and areas, and the review-token format (per-app prefix, SHA-256 only).

### Fixed against keksdose (each app takes it with adoption)

* `screenshot_url` is validated like `attachment_urls` (contract §3.4 MUST).
* Attachment keys and URLs anchor with `\Z`: keksdose's `^…$` patterns accept a trailing
  newline.
* Erasure strips the body's rework `[screenshot]` lines and purges their objects under the
  same shared-key check as the two picture columns.

# eifi1-server-kit

The backend sibling of [`@eifi1/ui-kit`](https://github.com/Eifi1/ui-kit): the contracts
the three apps — keksdose, kastlan, Kurvenschmiede — share, as Python code, so each rule
is written once instead of three times.

The kit owns every visible word and every client part; this package owns the server side
of the same contracts. The source of every rule is keksdose's backend (the canon), cited
`file:line` in the docstrings; the contracts are
[`docs/feedback-harmonization.md`](https://github.com/Eifi1/ui-kit/blob/main/docs/feedback-harmonization.md)
§3, [`docs/auth-harmonization.md`](https://github.com/Eifi1/ui-kit/blob/main/docs/auth-harmonization.md)
§8, [`docs/user-admin-harmonization.md`](https://github.com/Eifi1/ui-kit/blob/main/docs/user-admin-harmonization.md)
§7, [`docs/settings-harmonization.md`](https://github.com/Eifi1/ui-kit/blob/main/docs/settings-harmonization.md)
§6, [`docs/landing-demo-harmonization.md`](https://github.com/Eifi1/ui-kit/blob/main/docs/landing-demo-harmonization.md)
§6, [`docs/billing-harmonization.md`](https://github.com/Eifi1/ui-kit/blob/main/docs/billing-harmonization.md)
§10 with §14, [`docs/text-size-harmonization.md`](https://github.com/Eifi1/ui-kit/blob/main/docs/text-size-harmonization.md)
§6, [`docs/notifications-harmonization.md`](https://github.com/Eifi1/ui-kit/blob/main/docs/notifications-harmonization.md)
§4.1, [`docs/top-bar-harmonization.md`](https://github.com/Eifi1/ui-kit/blob/main/docs/top-bar-harmonization.md)
§2.7 with §6.1–§6.3, [`docs/admin-harmonization.md`](https://github.com/Eifi1/ui-kit/blob/main/docs/admin-harmonization.md)
§9, [`docs/tours-harmonization.md`](https://github.com/Eifi1/ui-kit/blob/main/docs/tours-harmonization.md)
§10, [`docs/local-first-harmonization.md`](https://github.com/Eifi1/ui-kit/blob/main/docs/local-first-harmonization.md)
§1.5–§1.6 and [`docs/legal-harmonization.md`](https://github.com/Eifi1/ui-kit/blob/main/docs/legal-harmonization.md)
decision 10 in the ui-kit. The API reference is the ui-kit showcase's "Server kit" group, built
from the `server-kit-api.json` each release carries ([Developing](#developing)).

- Distribution `eifi1-server-kit`, import package `eifi1_server_kit`, Python ≥ 3.14.
- Dependencies: `pydantic>=2.10`, `starlette>=0.40` — both already in every app through
  FastAPI, with no ceilings to fight an app's own pins (keksdose holds FastAPI < 0.137).
  Fourteen optional extras: `images` (`pillow>=11`) for `uploads.ensure_decodable_image` only,
  `mail` (`httpx>=0.28`) for `mail.ResendClient` only, `billing` (`httpx>=0.28`) for
  `billing.PaddleClient` only, `fastapi` (`fastapi>=0.115`, `python-multipart>=0.0.18`)
  for the routers, `app_routes` and `database.dependencies` only, `sync` (`sqlalchemy>=2.0`) for `sync.mixin` only, `gcs`
  (`google-cloud-storage>=3.0`) for `objects.GcsObjectStore` only, `s3` (`minio>=7.2.20`) for
  `objects.S3ObjectStore` only (0.26), `sql` (`sqlalchemy[asyncio]>=2.0`) for `auth.sql` (and the
  tables beside it) and, since 0.33, `database` (the engine, the unit of work, the schema check and
  the PostgreSQL test plugin), and
  `passkeys` (`webauthn>=2.0`) for `auth.passkeys`' ceremonies (0.29), and `jwt`
  (`pyjwt>=2.10`) for `auth.jwt_signer` and `bcrypt` (`bcrypt>=4.0`) for
  `auth.bcrypt_hasher` only (0.30), and `seal` (`cryptography>=42`) for `auth.seal.SecretBox`
  (0.32) and encryption at rest, `at_rest` (0.34; its columns and rotation with `sql`), `otel`
  (`opentelemetry-sdk`, `opentelemetry-exporter-otlp-proto-http`) for `metrics` only (0.34), and `gemini`
  (`google-genai>=1.0.0`) for `assistant.gemini` only (0.34). No JWT library in the core: the kit builds and checks
  claims, and each app signs with its own or with the `jwt` extra's `JwtSigner`.
- Typed (`py.typed`, mypy `--strict`), 100 % line and branch coverage.

## Compatibility with ui-kit

The frontend half, [`@eifi1/ui-kit`](https://github.com/Eifi1/ui-kit), is a separate
package with its own version and changelog. **server-kit 0.34 ↔ ui-kit 0.68**, released together as
round B and the chosen round-C parts of the kit inventory: ui-kit 0.68's `/accounts` hooks read 0.34's
billing layer 2, notification settings, legal changes, demo start and tour routes, and its showcase
documents server-kit 0.33's API export until its next sync. server-kit 0.33 ↔ ui-kit 0.67 was
round A: ui-kit 0.67's `describeApiFailure` reads 0.33's `error_id`. ui-kit 0.65 was
tested against server-kit 0.32's API export, and its `@eifi1/ui-kit/accounts` reads
the account routes (0.29), the admin half (`user_admin_router`, 0.30), the daily jobs and the
feedback tables (0.31), and the two-factor sign-in with its backup codes and the opt-in teams
(0.32). The ui-kit showcase's Server kit pages and its vocabulary test,
`showcase/src/__tests__/server-kit-vocabularies.test.ts`, check the vocabularies the ui-kit
writes a second time in TypeScript against `server-kit-api.json`.

## Layering

| Layer | What | Status |
|---|---|---|
| **1 — contracts as code** | pure functions, Pydantic models, small classes, Starlette middlewares (CORS; the request log, 0.33). **No** database models, migrations, sessions, repositories or routes | **0.1.0** |
| **2 — services behind ports** | the feedback service written once against a repository / storage / clock port each app implements (`feedback.ports`, `feedback.service`), and the router factory `feedback_router(FeedbackDeps(…))` (`feedback.router`, the `fastapi` extra). The app's hooks: its own demo guard factory and admin guard as route dependencies, `foreign_row` (403 or 404), the actor on the ports (`get(id, *, viewer)`, `apply(row, changes, *, actor)`), its schema subclasses and `to_response`. The kit never commits. The translation review the same way: the reviewer view carrying the app's grant (`TranslationReviewer`), the store port (`TranslationReviewStore[RowT]`: `verdicts`, `put`, `clear`, `by_reviewer`), `TranslationReviewService` and `translation_review_router(TranslationReviewDeps(…))` (`translation_review.router`); no route guards: the grant decides, and a demo's is empty. Public feedback grows the feedback service: four more ports (`FeedbackReplyStore`, `FeedbackCommentStore`, `FeedbackVoteStore`, `PeopleLookup`) beside the repository, which implements `PublicFeedbackRepository` too; the app's predicate `public_viewer` on the viewer; one write per store, the report last | **0.9.0**; translation review **0.10.0**; public feedback **0.11.0** |

Layer 1 never imports an app's `User`: the rules take plain values (`is_admin`,
`is_author`, the row's stored status and body, `is_first_user`, a token's `iat` and the
account's `sessions_invalid_before`), refusals are plain exceptions carrying a
`status_code`, and the queries — RLS, kastlan's `company_id`, the invitation rows — stay in
the app. Layer 2 doesn't either: the app builds a `FeedbackActor` from its `User`, its
adapters keep the queries, and a layer-2 module may import FastAPI and Starlette, never
SQLAlchemy or an app's model ([`docs/server-services-harmonization.md`](https://github.com/Eifi1/ui-kit/blob/main/docs/server-services-harmonization.md)).

## What is in it

### `eifi1_server_kit.feedback`

| Area | Names |
|---|---|
| Enums and sets | `FeedbackStatus` (9; `READY` between `OPEN` and `IN_PROGRESS`, `REWORK` after `READY`), `FeedbackCategory` (5, CRASH first), `FeedbackEntryKind` (`reply`, `rework`), `PICKABLE_CATEGORIES`, `AUTHOR_EDITABLE_STATUSES`, `TERMINAL_STATUSES`, `REWORKABLE_STATUSES` (the five answered statuses and `REWORK`), `AWAITING_STATUSES`, `QUEUE_STATUSES` (`READY`, `REWORK`, `IN_PROGRESS`: the loops' queue) |
| Schemas | `FeedbackCreate`, `FeedbackUpdate`, `FeedbackResponse`, `FeedbackAttachmentResponse`, `CrashReportCreate`, `CrashReportResponse` — subclass them; the knobs are class variables (`attachment_url_policy`, `max_context_size`) |
| Limits | `MAX_ATTACHMENT_URLS` (5), `MAX_ATTACHMENT_BYTES` (10 MB), `ACCEPTED_MEDIA_TYPES`, `MAX_TITLE_LENGTH` (255), `MAX_BODY_LENGTH` (50 000), `MAX_CONTEXT_SIZE` (8 KB), `NOT_NULLABLE_FIELDS` |
| Statuses the server decides | `initial_status(author_is_admin=, crash=False)` (READY for an admin's own report, OPEN otherwise and for every crash); `rework_status(actor_is_admin=)` (a rework goes back to REWORK from an admin, to OPEN from anyone else; READY before 0.13) |
| PATCH rules | `plan_update(status=, body=, changes=, is_admin=, is_author=)` → `UpdatePlan(changes, reworking)`; an append to an answered report raises `LegacyReworkAppendError` (since 0.16); `reject_manual_crash`, `check_author_edit`, `reopens`, `resolved_at_change` |
| Rework entries (0.13) | `plan_rework(*, status, is_author, actor_is_admin, now=)` → `ReplyPlan` (403 `REWORK_AUTHOR_ONLY` for anyone but the author, 403 outside `REWORKABLE_STATUSES`); `FeedbackReworkCreate(body, attachment_url)`; `split_rework_blocks(body, *, prefix=)` → `(description, [ReworkBlock(stamp, note, url)])` for the migrations (`REWORK_BLOCK_RE`; a rule that is no block, `--- REWORK ANSWERED … ---` or date-only, raises `ValueError`; split `body` only, never `outcome`) |
| Rework bodies (legacy) | `append_rework`, `rework_count` (anchored on `^---\s*REWORK\b`), `is_rework_append`, `split_body_attachments`, `body_attachment_urls`, `rework_stamp` — the old append's 422, a migration's downgrade, a client's fallback count |
| Crash filing | `crash_fingerprint(payload, user_id)` (byte-identical to keksdose's), `decide_crash(candidate_status)` → `CrashDecision.FOLD` / `FILE` (the candidate is the newest row with the fingerprint whose status is NOT in `TERMINAL_STATUSES` — filter that in the query, as keksdose does), `fold_crash_context`, `crash_title`, `crash_body`, `crash_context`, `crash_seen_at`, `crash_reference` |
| Erasure | `FEEDBACK_CONTEXT_KEEP`, `ERASED_MARK`, `scrub_text`, `scrub_context`, `anonymise_feedback`, `anonymise_reply` (an entry kept, un-named and scrubbed, its rework file answered for the purge), `feedback_attachment_urls`, `attachment_keys_to_purge` |
| Attachment URLs | `AttachmentUrlPolicy(key_pattern, prefix)`, `OPAQUE_KEY_PATTERN` (default), `SHA12_KEY_PATTERN` (keksdose), `UUID32_SHA12_KEY_PATTERN` (kastlan) |
| Context | `stamp_identity` (the server writes `user_*` from the session), `context_size`, `CONTEXT_KEYS` |
| Errors | `FeedbackError` → `FeedbackValidationError` (422: `CrashCategoryNotAssignableError`, `UnknownAttachmentUrlError`, `LegacyReworkAppendError` with `code` `LEGACY_REWORK_APPEND`, since 0.16), `FeedbackForbiddenError` (403) — all `ValueError`s with a `status_code` |
| Public feedback (0.11) | `public_body(body, *, policy)` (no file line, no attachment URL anywhere, kastlan's folded `--- COMMENT <stamp> · <name> ---` without the name), `public_text(text, *, policy)` (the URL removal alone, `REMOVED_URL` "[…]"), `is_public(category, public)` (never a CRASH), `feedback_recipients(*, author_id, commenter_ids, writer_id)`; `FEEDBACK_ANSWERED`, `FEEDBACK_COMMENT`, `COMMENT_MAX` (4000), `REPLY_MAX` (8000), `PUBLIC_PAGE_SIZE` (50), `PUBLIC_PAGE_MAX` (100); `PUBLIC_REPORT_FIELDS`, `PUBLIC_COMMENT_FIELDS`, `PUBLIC_REPLY_FIELDS` (what leaves for others, §9.10; `kind` since 0.13, never `attachment_url`); `DECIDED_STATUSES`; `plan_reply(*, status, new_status, now=)` → `ReplyPlan(changes, status_from, status_to)`; `plan_update(…, filed_private=False)` (`public` is the author's while the report is open, at any status when `filed_private`) |
| Public schemas (0.11) | `FeedbackResponse` gains `author_name`, `mine`, `public`, `filed_private`, `votes`, `voted`, `comment_count`, `replies` (all optional); `FeedbackUpdate` gains `public`, and **`outcome` is frozen**: a PATCH naming it is 422 `OUTCOME_READ_ONLY` ("outcome is read-only; post a reply"); `FeedbackReplyCreate`, `FeedbackReplyResponse` (`FeedbackPublicReplyResponse` + `status_from`, + `attachment_url` since 0.13; `kind` on both), `FeedbackPublicListItem`, `FeedbackPublicResponse` (separate models, so nothing added to `FeedbackResponse` reaches the public), `FeedbackCommentCreate`, `FeedbackCommentResponse`, `FeedbackCommentHide`, `FeedbackVoteResponse`, `PublicSort` |
| Notice links (0.25, feedback §9.11, §13.7) | `feedback_inbox_href(ids, *, app_base_url=None)` (`feedback_received`: `/feedback?ids=123&row=123`, a crash bundle `/feedback?ids=7,8,9`), `my_feedback_href(ids, *, app_base_url=None)` (`/my-feedback?ids=12&row=12`, a bundle `?ids=12,14`), `public_feedback_href(ids, *, app_base_url=None)` (`/all-feedback?row=12`, several `?sort=updated`), `feedback_notice_href(ids, *, mine, app_base_url=None)` (one of the last two by whose report it is: `feedback_answered`, `feedback_comment`); `ids` one int or several, named once each in the order given, each a positive safe integer (`TypeError`, `ValueError`); past `FEEDBACK_LINK_IDS_MAX` (50) the bare list; a path, or with `app_base_url` (an http(s) origin, perhaps with a path) a mail's absolute link; `FEEDBACK_INBOX_PATH`, `MY_FEEDBACK_PATH`, `PUBLIC_FEEDBACK_PATH` |

**READY, the triage step** (feedback contract §8.2): OPEN means "filed, not yet triaged",
and an admin releases a row for implementation by setting READY. The server decides the
first status at submit — `initial_status(author_is_admin=…)` — and the client never sends
one with a new row. The author may edit while OPEN, READY or IN_PROGRESS. An app whose
status column is a database enum adds the label first
(`ALTER TYPE feedbackstatus ADD VALUE 'READY' AFTER 'OPEN'`); existing OPEN rows stay OPEN.

**Rework as an entry** (0.13, feedback contract §10): a rework is the author's own dated
entry in `feedback_replies` (`kind = 'rework'`, its one file in `attachment_url`), no
longer a block appended to the body. `POST /feedback/{id}/rework` takes it from the
report's author only (an admin answers with a reply, whose status may be `REWORK`); an
admin author's lands in `REWORK` ("Rework requested", in the loops' queue), anyone else's
in OPEN for the triager. **A rework entry notifies nobody**: the reply store's `add` fires
`feedback_answered` for `kind = 'reply'` only, `feedback_recipients` is never asked for
one, and no admin mail is sent; the REWORK status (or the chip on an OPEN row) is the
inbox's signal. `outcome` answers as the newest entry of kind `reply`. An old client's body
append to an answered report (its rework before ui-kit 0.40), by the author or an admin, is
a coded 422 since 0.16: `{"detail": …, "code": "legacy_rework_append"}`, nothing written, so
a tab open across the deploy shows the detail until it reloads (0.13–0.15 converted it into
an entry). Inside OPEN / READY / IN_PROGRESS an append stays a body edit. Each
app migrates its `--- REWORK <stamp> ---` blocks with `split_rework_blocks` and adds the
enum label (`ADD VALUE IF NOT EXISTS 'REWORK' AFTER 'READY'`) and the columns
`kind VARCHAR(12) NOT NULL DEFAULT 'reply'`, `attachment_url VARCHAR(500) NULL`.

### `eifi1_server_kit.feedback` — layer 2

The flows the three apps each wrote around the rules — the lookups, the demo refusal, the
limiters, reading an upload, the download's headers, the 404 or 403, the erasure's loop —
written once (server-services §2, §4.1). The ports and the service come with
`eifi1_server_kit.feedback` and need no FastAPI; the routes are
`eifi1_server_kit.feedback.router`, the fakes and checks `eifi1_server_kit.feedback.testing`.

| Area | Names |
|---|---|
| Ports | `FeedbackActor(id, email, display_name, is_admin, is_demo=False)`; `FeedbackRow` (read-only: an app's mapped row satisfies it as it is); `NewFeedback`; `FeedbackRepository[RowT]` (`get(id, *, viewer)`, `list_mine`, `inbox(status)`, `open_crash`, `add`, `apply(row, changes, *, actor)`, `by_author`, `urls_named_except`); `AttachmentStorage` (`save(data, upload, *, uploader, filename)` → key, `read(key, *, viewer)`) and `StoredAttachment`; `Clock`, `utc_now` |
| Service | `FeedbackService(repository, *, policy, foreign_row="forbidden", now=utc_now)`: `create`, `report_crash(…, limiter=)`, `list_mine`, `inbox`, `update`, `erase_author(user_id, identifiers)` → `ErasedFeedback(reports, keys)`; `throttle_upload(limiter, user_id)`, `upload_attachment(…)` → the URL, `download_attachment(…)` → `AttachmentDownload(data, media_type, headers)` |
| Routes (`feedback.router`) | `FeedbackDeps(actor=, repository=, storage=, demo_guard=, admin_guard=, policy=, create_model=, update_model=, response_model=, to_response=, foreign_row=, decode_images=, require_utf8_text=, limiters=, now=)`, `feedback_router(deps, *, prefix="/feedback", tags=("feedback",))`, `app_state_limiters` |
| Refusals | `FeedbackNotFoundError` (404 "Feedback not found"), `AttachmentNotFoundError` (404 "Attachment not found"), `FeedbackThrottledError` (429, `Retry-After`, `THROTTLED_DETAIL`, `COMMENTS_THROTTLED_DETAIL`, `VOTES_THROTTLED_DETAIL`), `FeedbackConflictError` (409) — answered by `install_contract_error_handlers` |
| Testing (`feedback.testing`) | `InMemoryFeedbackRepository` (records each write in `writes`; `replies=` for the rework files in `urls_named_except`), `InMemoryAttachmentStorage`, `MemoryFeedbackRow`, `actor(**overrides)`, `fixed_clock(at)`; `check_repository`, `check_storage`, `check_round_trip`; `InMemoryReplyStore.notified` (reply-kind adds only) and `check_reply_store` covering both kinds and an explicit `created_at` (0.13); (0.15) `InMemoryFeedbackRepository.count_by_status` (`demo_authors=` left out), checked by `check_repository`; (0.18) `check_repository(…, replies=, comments=)` checks `urls_named_except` names every entry's and comment's file, on the excepted reports too |
| Attention (0.15) | `FeedbackRepository.count_by_status()` → `{FeedbackStatus: int}` (one `GROUP BY status` in the request's scope, as `inbox`: crash reports in, demo authors out, an erased author's report in; **every app repository adds it**); `feedback_attention(counts)` → `FeedbackAttention(to_triage, awaiting_verdict, released_for_work)` — `to_triage` is `AdminAttention`'s `feedback_waiting`, the other two `extra` keys (`awaiting_verdict`, `released_for_work`) |
| Public ports (0.11) | `FeedbackActor.role` (for the app's predicate); `NewFeedback.public` (True; False for a crash); `PublicFeedbackRow`; `FeedbackReplyRow`, `FeedbackCommentRow`; `NewFeedbackReply`, `NewFeedbackComment`; `PublicListEntry(row, votes, voted, comment_count)`; `PublicFeedbackRepository[RowT]` (`public_page(*, viewer_id, sort, status, category, q, limit, offset)` with the counts in SQL, `get_public(id)`); `FeedbackReplyStore` (`for_reports`, `add(new, *, actor)` fires `feedback_answered` for a reply only, `by_author`, `apply`); since 0.13 `FeedbackReplyRow` reads `kind` and `attachment_url`, `NewFeedbackReply` carries `kind`, `attachment_url` and an optional `created_at` (the migration's stamp), and `urls_named_except` names other reports' rework files too; `FeedbackCommentStore` (`for_report`, `counts(ids, *, include_hidden)`, `commenters`, `add(new, *, actor)` fires `feedback_comment`, `get`, `apply`, `delete`, `by_author`, `clear_hidden_by`), and since 0.18 the optional `FeedbackCommentFilePurge` (`purge_files(keys)`, a runtime-checkable protocol a comment store may also implement); `FeedbackVoteStore` (`counts(ids, *, viewer_id)`, `put`, `delete`, `delete_by_author`); `PeopleLookup` (`names(ids)` → `(first, last)`, the one read of `users`). `AttachmentStorage.read` states the files predicate: the uploader, the author of a report naming the file, an admin |
| Public service (0.11) | `FeedbackService(…, replies=None, comments=None, votes=None, people=None, public_viewer=None, public_search=True, last_name_required=True)` (the knob 0.36: `False` shows others the first name of a person who gave one name, `first_name_of(…, last_name_required=False)`; `FeedbackDeps(last_name_required=)`, its own choice beside `AuthDeps.last_name_required`, so an app whose migration moved old display names into `first_name` keeps it `True` until they are settled): `reply`, `list_public`, `get_public`, `comments`, `comment(…, limiter=)`, `hide_comment`, `delete_comment`, `vote(…, limiter=)`, `unvote(…, limiter=)`, `sees_public(actor)`; the page views `admin_view(actor, pairs)`, `author_view(actor, rows)`, `public_item(actor, entries)`, `public_view(actor, row)` (one call per store a page); `create` casts the author's vote; `erase_author` → `ErasedFeedback(…, comments, votes, replies)`; 0.13: `rework(actor, id, payload)`, `update` converts the legacy append, the views carry `kind` (and `attachment_url` for the admin and the author), `erase_author` un-names rework entries and purges their files; 0.18: `delete_comment` answers the bare keys of the deleted comment's file nothing else names, and hands them to a comment store that is a `FeedbackCommentFilePurge` (`purge_files(keys)`, before the commit) — keep or purge, the app decides |
| Public testing (0.11) | `InMemoryReplyStore`, `InMemoryCommentStore`, `InMemoryVoteStore`, `InMemoryPeopleLookup` (each logs `calls`; the reply and comment stores record `added` with the actor), `MemoryReplyRow`, `MemoryCommentRow`; `check_reply_store`, `check_comment_store` (`attachment_url=` one of `policy=`'s URLs, required since 0.19), `check_vote_store`, `check_public_repository`; `assert_public_view(payload, *, policy=)` |
| Admin alerts (0.16, feedback §11) | `FEEDBACK_RECEIVED` (the type every app declares, on by default, `quiet`); `FeedbackAlert(kind, feedback_id, category, actor_id, company_id=None)`, `FeedbackAlertKind` (`report`, `rework`, `crash`); the port `FeedbackAlerts` (`async filed(alert, row)`); `FeedbackService(…, alerts=None)` tells it after `create`, after a NEW crash row (never a fold) and after a rework's `apply` when it lands OPEN — `None` (a loop's service) tells nobody; `FeedbackDeps(alerts=)`; `admin_alert_recipients(admin_ids, *, actor_id)` (the actor never told), `mails_at_once(alert)` (False for a crash: mailed only in the queue's bundle); testing `RecordingAlerts` |

| Route | Endpoint | Guard (the app's) | Answer |
|---|---|---|---|
| `POST /feedback/attachments` | `upload_attachment` | `demo_guard("uploads")` | 201 `{url}` |
| `GET /feedback/attachments/{key}` | `download_attachment` | — | 200, the bytes |
| `POST /feedback` | `create` | `demo_guard("feedback")` | 201 |
| `POST /feedback/crash` | `report_crash` | — | 202, always |
| `GET /feedback/my` | `list_my` | — | the caller's own |
| `GET /feedback` | `list_all` (`status_filter`) | `admin_guard` | each with `user_email` |
| `GET /feedback/public` | `list_public` (`sort`, `status_filter`, `category`, `q`, `limit`, `offset`) | — (`public_viewer`, else 404) | titles only, the counts |
| `GET /feedback/public/{feedback_id}` | `get_public` | — (the same; the report public) | the public body and the replies |
| `GET /feedback/{feedback_id}/comments` | `list_comments` | — (who sees the report) | oldest first |
| `POST /feedback/{feedback_id}/comments` | `create_comment` | `demo_guard("feedback")` | 201 |
| `PATCH /feedback/{feedback_id}/comments/{comment_id}` | `hide_comment` | `admin_guard`, `demo_guard("feedback")` | the comment |
| `DELETE /feedback/{feedback_id}/comments/{comment_id}` | `delete_comment` | `demo_guard("feedback")` (the writer, else 404) | 204 |
| `PUT /feedback/{feedback_id}/vote` | `vote` | `demo_guard("feedback")` | `{votes, voted}` |
| `DELETE /feedback/{feedback_id}/vote` | `unvote` | `demo_guard("feedback")` (the author: 409) | `{votes, voted}` |
| `POST /feedback/{feedback_id}/replies` | `create_reply` | `admin_guard`, `demo_guard("feedback")` | 201, the row with its replies |
| `POST /feedback/{feedback_id}/rework` | `create_rework` (0.13; with `replies`) | `demo_guard("feedback")` only (the author, else 403) | 201, the row with its replies |
| `PATCH /feedback/{feedback_id}` | `update` | `demo_guard("feedback")` | the row |

- **The guards are the app's own**, first in each route's `dependencies=[…]`: FastAPI runs
  them before the body is validated (a demo's `json={}` is 403 `demo_refused`), the 403's
  words stay the app's, and each app's route walk finds them by its own names. The service
  keeps the rule too, for a caller without the router (`refuse_demo`, "Insufficient role").
- **keksdose's endpoint names**, the upload's `file` field and `status_filter`, so its
  operation ids and its `Body_upload_attachment_api_v1_feedback_attachments_post` stay.
  `policy.prefix` must be the mounted path; `create_model.attachment_url_policy` must be
  `policy` (else `ValueError`). An app's own extra routes go after the kit's router.
- **The kit never commits.** Each flow makes at most one repository write (`add` or
  `apply`), as its last step; the app's session or adapter commits.
- **The limiter is charged before the work** (feedback §3.5, §3.6 as amended): an upload
  before it is read, a crash before the lookup. The windows are read per request from
  `app.state.feedback_limiters`.
- **The download** reads the type off the bytes (the signature, else text when stored as
  text and still text, else `application/octet-stream`), always sends
  `Content-Disposition` (`inline` for the four pictures only, the stored name or
  `attachment.<ext>`) and `X-Content-Type-Options: nosniff`.
- **The erasure deletes no file**: `erase_author` anonymises each row with `actor=None`
  and answers the bare keys no other row names, sorted; the app deletes them at its commit.
- **The create stamps the identity** (`stamp_identity`) and decides the first status;
  `attachment_urls` is `None` for none, never `[]`.
- **Public feedback (0.11, feedback §9).** `create_reply` is mounted with `deps.replies`
  (all three apps); the other eight with `deps.public_viewer` (keksdose and Kurvenschmiede:
  everyone signed in), which needs `comments`, `votes` and `people`
  (else `ValueError` at build time). An admin always sees the public parts; a demo never
  does (404 on the reads, the app's demo refusal on the writes); a CRASH is never public.
  Others read first names only, and every body that leaves for them passes `public_text`.
  The existing answers fill the new fields from the stores given, one call per store a
  page; an app that gives none answers them `null`. A reply with a status adds the reply,
  then applies the row (one write per store, the report last); a status `PATCH` alone
  writes no reply and sends nothing. `outcome` is frozen for this release.

### `eifi1_server_kit.feedback.loop` — the feedback loop as a command

Kurvenschmiede's `feedback_loop.py` (0.34, round B of the kit inventory) on the kit's
`FeedbackService` and the app's stores: read what people reported, then write back what was done,
as a command rather than SQL typed by hand. keksdose's `scripts/feedback-live-*.sh` and kastlan's
`scripts/feedback-db.sh` typed that SQL over a Cloud SQL proxy; the proxy, the role and the
password stay the app's operations, and the command runs on whatever database the app's session
factory opens. No FastAPI, no SQLAlchemy of its own.

```text
python -m <app>.feedback_loop                         # the queue
python -m <app>.feedback_loop --all                   # every report
python -m <app>.feedback_loop --show 13 [--save-attachments /tmp]
python -m <app>.feedback_loop --resolve 13 --outcome "…" [--status POSTPONED] [--page /path]
python -m <app>.feedback_loop --file --title "…" [--body "…"] [--category BUG] [--page /path]
```

The app's module is its binding and one call:

```python
from eifi1_server_kit.dev_switch import database_is_local
from eifi1_server_kit.feedback.loop import FeedbackLoopDeps, mail_reaches_nobody, run_feedback_loop
from eifi1_server_kit.feedback.sql import first_admin_actor

DEPS = FeedbackLoopDeps(
    session=database.sessions,
    ready=lambda: database.ensure_reachable(hint="Run once: npm run db:setup"),
    close=database.dispose,
    service=loop_feedback_service,  # its FeedbackService on the session, WITHOUT alerts
    acting_admin=lambda session: first_admin_actor(session, User, role="ADMIN"),
    files=lambda session: feedback_storage(session),  # its SqlAttachmentStorage
    mail_guard=lambda: mail_reaches_nobody(
        mailer.backend,
        database_url=settings.database_url,
        database_is_local=database_is_local(settings.database_url),
        app="kurvenschmiede",
    ),
    mails_sent=sent_after_commit,  # optional: [(kind, sent)] for --resolve's line
    queue=QUEUE_STATUSES | {FeedbackStatus.OPEN},  # Kurvenschmiede's documented difference
)

if __name__ == "__main__":
    run_feedback_loop(DEPS)
```

| Rule | What |
|---|---|
| Whom it acts as | `acting_admin`; `feedback.sql.first_admin_actor(session, accounts, *, role)` is the active account holding `role` with the lowest id, as a `FeedbackActor`. No sign-in, no token in a script |
| The queue | `queue`, by default the contract's `QUEUE_STATUSES` (released for work or being worked on); Kurvenschmiede adds OPEN. `--all` lists every report |
| `--resolve` | A reply through `FeedbackService.reply`: the kit's bounds (1–8000 characters after trimming, checked before anything is read), its status plan (`resolved_at` too), the reply store's `feedback_answered` armed for the commit. **IN_EVALUATION by default**: the reporter looks next; DONE is never the loop's. `--page` corrects the context's `url` and `route` through the repository |
| The mail guard | `mail_reaches_nobody(backend, *, database_url, database_is_local, app)`: while the mail goes to the console and the database is not this machine's own, `--resolve` refuses with a sentence naming `<APP>_EMAIL_BACKEND` and the database without its user or password |
| `--file` | Under the first admin through `FeedbackService.create`, with `{"url": page, "route": page without its query, "ua": "feedback-loop"}` (`LOOP_USER_AGENT`) as its context |
| `--show` | The head (browser, build, a crash's count), the body, the replies, reworks and comments merged oldest first (`[hidden]` marked), and the report's files with their sizes, read through the app's `AttachmentStorage` as the admin; `--save-attachments DIR` writes them as `feedback-<id>-<n><suffix>` (the suffix only up to 8 characters), a file whose bytes are gone as `(missing)`. Without `files` they are listed "not read" |
| The screen | Never an address: names through the app's `PeopleLookup`, `?` for one it does not name, "a deleted user" for an erased one |
| The rest | One commit, at the end of a write (`commit`); every refusal a `SystemExit` with its sentence before anything is written; `ready`'s `DatabaseUnreachableError` printed as its sentence. `feedback_loop(deps, args)` is the async core, `feedback_loop_parser()` the command line; `page_of`, `queue_line`, `report_text`, `save_attachments`, `mail_line`, `LoopThread`, `LoopFile` are public for an app's own command |

| App | Deletes | Calls instead |
|---|---|---|
| Kurvenschmiede | `backend/kurvenschmiede/feedback_loop.py` down to its binding: `_rows`, `_authors`, `page_of`, `rework_counts`, `Thread`/`thread_of`, `_line`, `_full`, `save_attachments`, `mail_reaches_nobody`, `_mail_line`, `_first_admin`, `resolve`, `file_report`, `main`, `_parser` | the binding above (`queue=QUEUE_STATUSES \| {OPEN}`); `read_files` stays only while its pre-0061 sealed column holds bytes the object store does not |
| keksdose | the SQL in `scripts/feedback-live-read.sh` and `feedback-live-write.sh` | a `keksdose/feedback_loop.py` binding, run over the proxy that `feedback-live-lib.sh` and `-setup.sh` keep starting (with the least-privilege `keksdose_feedback` role); its `KeksdoseMailer`'s backend in the guard |
| kastlan (after its pause) | `scripts/feedback-db.sh`'s raw SQL | the same binding, the script still starting its proxy and reading the password from Secret Manager, the RLS bypass on the session (`session.info`) |

### `eifi1_server_kit.uploads`

`check_upload(data, declared_type)` → `CheckedUpload(media_type, extension, disposition,
size)`, deciding by the bytes (PNG, JPEG, GIF, WebP, `%PDF-`; text = declared `text/plain`
without a NUL byte, in any encoding — keksdose's policy, since text is only ever served as
an `attachment`; `require_utf8_text=True` adds Kurvenschmiede's UTF-8 rule); refusals `EmptyUploadError` (400),
`UploadTooLargeError` (413), `NotAnImageError` (400), `UnsupportedUploadTypeError` (415).
`await read_capped_upload(file, max_bytes)` reads a Starlette `UploadFile` one byte past
the cap and no further, refusing over it (413) or empty (400) — read every upload with it.
`store_attachment(data, declared_type, save=…, mint_key=…)` adds keksdose's
content-addressed key and hands the bytes to the app's `save`. Also `sniffed_type`,
`signature_type`, `inline_or_attachment`, `content_addressed_key`,
`media_type_for_extension`, and `content_disposition(filename, disposition="attachment", *,
fallback=None)`: the original name in the RFC 5987 `filename*`, and a plain `filename=`
that every system will write — accents folded (`Débattement-à-gauche.csv` →
`Debattement-a-gauche.csv`), `_` for what stays outside safe ASCII and for Windows'
`<>:/|?*` (never `?`), quotes and backslashes dropped, 100 characters at most — or the
app's own ASCII name, `fallback="curve-12.csv"`, narrowed the same way.

`ensure_decodable_image(data, media_type)` — the **`images` extra** — is keksdose's
dev#510 guard: after `check_upload`, with the detected type, Pillow opens any `image/*` and
`verify()`s it (no `load()`), refusing what it cannot parse as `NotAnImageError` (400) — a
PNG with only its signature, a truncated PNG or WebP, a decompression bomb past Pillow's own
`MAX_IMAGE_PIXELS`. A JPEG or GIF cut off mid-raster still passes (`verify()` does not
decode). Other types and `UNDECODABLE_IMAGE_TYPES` (HEIC/HEIF) pass unparsed. Pillow is
imported lazily; without the extra every call raises `ImportError` naming it.

### `eifi1_server_kit.objects`

Where the apps' stored files live (0.26), lifted from keksdose's `InvoiceFileStore`
(`adapters/external/invoice_file_store.py`). The port `ObjectStore` has six async methods —
`save(key, data, *, content_type=None)`, `read(key) -> bytes`, `remove(key)`,
`list_objects(prefix="") -> list[StoredObject(key, modified)]` in key order, and since 0.27
`exists(key) -> bool` and `check()` — and three backends:

| Backend | For | Needs |
|---|---|---|
| `LocalObjectStore(root)` | development and tests: each object a file at its key under `root`, written to a temporary file and renamed in place | nothing |
| `GcsObjectStore(bucket, *, client=None)` | a Cloud Storage bucket without a key: `storage.Client()` on the first call reads Application Default Credentials, on Cloud Run the runtime service account (`roles/storage.objectUser` on the bucket) | the **`gcs` extra** (`google-cloud-storage`) |
| `S3ObjectStore(bucket, *, endpoint=, access_key=, secret_key=, region=None)` or `(bucket, *, client=)` | any S3 API through minio: keksdose's HMAC pair against `https://storage.googleapis.com` today, a development MinIO | the **`s3` extra** (`minio`) |

The app mints the key (keksdose `feedback/<sha12>.<ext>`, Kurvenschmiede its keyed digest);
the store makes none, keeps the bytes as given (no sealing: the provider's encryption at
rest) and never creates a bucket on its own. A key is what every backend can hold — at most 1024 bytes
of UTF-8 (`MAX_KEY_BYTES`), `/`-separated segments of at most 255 (`MAX_SEGMENT_BYTES`), none
empty or starting with a dot, no backslash or control character — so nothing climbs out of
the local root and a key that works in development works in the bucket; anything else is a
`ValueError` before the store is asked. Every failure is an `ObjectStoreError`, an
`OSError` with the backend's exception chained (keksdose's `_as_os_error`: minio's and
urllib3's errors are none); `read` of a missing object is `ObjectNotFoundError`, a
`FileNotFoundError` too, the app's 404; `remove` of a missing object is no failure. The cloud
clients are synchronous and imported lazily: each call runs in a worker thread, and a missing
extra is an `ImportError` naming it. Build one store per process and share it.

**Asking without reading** (0.27, keksdose's `object_exists` and `healthcheck`):
`exists(key)` reads the object's metadata, never its bytes (a stat, `blob.exists()`,
`stat_object`) — for a key the client sent before a row is hung on it — and answers `False`
for absent only: a store that cannot say raises `ObjectStoreError`, never "absent".
`check()` is one cheap request for a readiness probe or an admin page, raising
`ObjectStoreError` unless the store is reachable and its bucket is there: the local root (or,
before the first save made it, the directory above it) writable; Cloud Storage lists at most
one object, which `roles/storage.objectUser` allows where the bucket's own metadata is not;
S3 is keksdose's `bucket_exists`, with a missing bucket a failure. It makes nothing.
**`ensure_bucket()`**, on `LocalObjectStore` and `S3ObjectStore` only, makes the root or the
bucket when the app asks — a development MinIO's at the app's start, where keksdose made it
on the first upload; no save ever does, so production never creates one. A Cloud Storage
bucket is its deploy's, and `GcsObjectStore` has none.

`await purge_objects(store, keys, *, reason, concurrency=PURGE_CONCURRENCY)` removes many,
16 in flight, each key once, and never raises: it returns the keys it left, in the order
given, and logs each with its exception and all of them in one line with `reason`
(keksdose's `purge_objects`).

### `eifi1_server_kit.limiter`

`SlidingWindowRateLimiter(max_hits=, window_seconds=, clock=)` with `hit(key) -> float |
None` and `reset()`; `FeedbackLimiters` (20 uploads and 20 crashes per user per hour;
since 0.11 also `.comment`, 20, and `.vote`, 60 — `comments_per_hour=`, `votes_per_hour=`);
`retry_after_header` (whole seconds, rounded up past the wait, at least `1`). **Process-local**:
each worker and each Cloud Run instance counts on its own. Build limiters per app (`app.state`), never as module globals. When to charge —
before or after validation, before or after the crash dedupe — is the caller's choice;
the module docstring records keksdose's order and the contract's recommendation. `count(key)` reads a key's live window without charging it,
`forget(key)` drops one key's window. The sign-in budgets are
[`auth.AuthLimiters`](#eifi1_server_kitauth).

**Refuse with `charge(limiter, key, detail)`** (0.21): one hit charged, and when the window
is full `ThrottledError(detail, retry_after)` — a `ValueError`, status 429 — which
`install_contract_error_handlers` answers `{"detail": <the app's sentence>}` with
`Retry-After` (`retry_after_header`): the body the apps' hand-raised `HTTPException`s sent,
and **no `code`** (Marcel, 2026-11-04). `detail` may be a function of the header's seconds,
so the sentence can say them. A `hit()` of `0.0` is a refusal (`is not None`, never
truthiness), its header `1`. It replaces kastlan's `auth_helpers.throttle`, keksdose's
`auth_router._throttle` and Kurvenschmiede's `auth_router._hold`:

```python
charge(limiters.login, ip, "Too many sign-in attempts — please try again in a moment.")
charge(
    limiters.register, ip, lambda seconds: f"Too many new accounts from this address. Try again in {seconds} seconds."
)
```

**Key every per-IP window by `client_ip(headers, peer, *, trusted_hops)`** (landing-demo
§5.1). Every proxy appends the address it was connected from, so `X-Forwarded-For` is
counted from the RIGHT, as many entries as the app has proxies; the left-most entry is
whatever the client sent, and a random one per request would buy a fresh window per
request (keksdose's and Kurvenschmiede's own helpers read it). `trusted_hops=0` ignores
the header and answers the peer; a header shorter than the hops counted answers the peer
too, never the left-most entry. Measure `trusted_hops` once per environment: send
`X-Forwarded-For: 203.0.113.7` and log what arrives.

```python
ip = client_ip(
    request.headers, request.client.host if request.client else None, trusted_hops=settings.trusted_proxy_hops
)
```

**A public backend URL needs the edge token: `vouched_hops(headers, *, trusted_hops,
edge_header, edge_token)`** (0.28, keksdose's audit B-1). The hop count describes one path
(Google's front end, the edge Caddy, the backend's own front end), but a Cloud Run backend's
`run.app` URL is public too. A request sent there directly gets ONE appended entry, so with
three hops trusted the entry the window keys on is one the caller wrote itself: Staunlabor
measured 150 of 150 forged requests through the sign-in window (2026-11-13), and the same
held for every app without keksdose's fix. The edge proves itself with a secret header it
SETS, and only a request that carries it is counted with every hop; any other is counted from
the one entry its own front end appended, the caller:

```python
hops = vouched_hops(
    request.headers,
    trusted_hops=settings.trusted_proxy_hops,
    edge_header="x-keksdose-edge",  # the app's own name
    edge_token=settings.edge_token,  # a secret, from the secret store
)
ip = client_ip(request.headers, request.client.host if request.client else None, trusted_hops=hops)
```

```caddyfile
reverse_proxy {$BACKEND_URL} {
    header_up X-Keksdose-Edge {$EDGE_TOKEN}  # sets the header: replaces what the browser sent
}
```

- Zero or one hop needs no token. Above one without a token configured, every request counts
  one hop and the kit logs a warning once: all callers share the edge's window, which limits
  too much, never too little.
- The value must arrive exactly once (Caddy's `header_up` without `+` replaces), compared in
  constant time.
- **Measure it** after a deploy: send more requests than a window allows (the sign-in's 30 in
  5 minutes) straight to the backend's `run.app` URL, each with a fresh made-up
  `X-Forwarded-For: 203.0.113.N, 198.51.100.N`. Unprotected, none is refused; protected, the
  requests past the budget answer 429. Then the same through the public address: the
  person's own window, not the edge's.

**The two in one call: `request_client_ip(request, settings, *, edge_header)`** (0.33), on the
app's settings, and `caller_address(settings, *, edge_header)`, the same as the one-argument
function `AuthDeps.client_address` and an app's own windows take — the wrapper every app wrote
(keksdose `rate_limit.client_ip`, Kurvenschmiede and Staunlabor `security.caller_address`,
kastlan `auth_helpers.client_ip`). The settings are the **`EdgeSettings`** mixin:
`trusted_proxy_hops` (0, the TCP peer; 0–10) and `edge_token` (a `SecretStr`, unset by
default; set, 32 or more URL-safe characters, `EDGE_TOKEN_PATTERN`, or the settings refuse to
load without quoting it — 0.34, the token Caddy would mangle); an app's own settings with the same two names work too (`EdgeConfig`, a plain `str`
token included). `settings` may be a function answering them (`get_settings`), asked at every
request, so a test that changes them is heard:

```python
class Settings(BaseSettings, EdgeSettings):  # STAUNLABOR_TRUSTED_PROXY_HOPS, STAUNLABOR_EDGE_TOKEN
    model_config = SettingsConfigDict(env_prefix="STAUNLABOR_")


caller = caller_address(get_settings, edge_header="x-staunlabor-edge")  # the header the app's Caddy sets
deps = AuthDeps(..., client_address=caller)
charge(request.app.state.experiments_limiters.runs, caller(request), "Too many calculations from this address.")
```

### `eifi1_server_kit.cors`

`ExtraOriginCorsMiddleware(app, origins=, routes={path: ExtraOriginRoute(methods, headers)})`
— exact extra origins on listed paths, preflight 204, never `Allow-Credentials` (and strips
the one Starlette's `CORSMiddleware` adds to every response with an `Origin`).
Add it **after** `CORSMiddleware` and call `assert_outside_cors_middleware(app)`.
`parse_extra_origins(raw, own_origin=)` reads the setting; `TRANSLATION_REVIEW_ROUTES` are
the showcase's three paths.

### `eifi1_server_kit.errors`

`install_contract_error_handlers(app)` registers `contract_error_response` — `{"detail":
str(exc)}` at the exception's `status_code`, plus `"code"` for a refusal that has one (and
whose `coded` is not false, 0.35: the assistant's `coded_refusals=False`) — for
each of `CONTRACT_ERRORS`: `FeedbackError`, `UploadRejectedError`, the translation review's
`TranslationLocaleError` (422), `TranslationAreaError` (422) and `TranslationAccessError`
(403), `auth.AuthError` (`{"detail": "Invalid credentials", "code":
"invalid_credentials"}` at 401, …), user administration's `AccountError` (409) and
`RosterQueryError` (422), `settings.PatchNullError` (422, `not_nullable`),
`demo.DemoError` (403 / 404 / 429 / 503), the dev switch's `dev_switch.DevSwitchError` (404 / 409 / 422), and billing's `BillingError` (400 / 402 / 404 /
409 / 422 / 502 / 503) and `PlanLimitError` (402), and `jobs.JobsTokenError` (401), and
`limiter.ThrottledError` (429, uncoded, with `Retry-After`; 0.21). An `AccountError`'s or a `PlanLimitError`'s `extra`
fields go beside `detail` and `code`, as in kastlan's `{"detail": …, "code": "last_admin",
"companies": [...]}` or `{"detail": …, "code": "plan_limit", "dimension": "budgets", "plan":
"free", "limit": 1, "used": 1}`; a refusal's `headers` go on the answer (`DemoError`'s and `ThrottledError`'s
`Retry-After`). See
[the refusals](#the-refusals).

On a FastAPI app it also registers `validation_error_response` for `RequestValidationError`
(0.17.0): FastAPI's 422 shape, `{"detail": [{"type", "loc", "msg"}, ...]}`, without each
error's `input`, `ctx` or `url` — so a too-long password in `LoginRequest`,
`EmailChangeRequest` or `DeletionRequest`, an `EmailChangeConfirm` token, any body's values
no longer come back in the 422 or land in request and response logs. Every route, no app
code. An app's own `RequestValidationError` handler wins: registered before the call the
kit leaves it in place, registered after it replaces the kit's;
`install_contract_error_handlers(app, redact_validation_errors=False)` keeps FastAPI's
echoing answer. The push routes' `parse_push_body` / `parse_push_replace` (0.17.0) stay
valid — their coded `push_body_invalid` 422 is unchanged — and are no longer needed just to
keep `old_auth` out of a 422. A body that isn't valid JSON never reaches them: FastAPI refuses
it first in the redacted shape above (`json_invalid`), so one push route answers two 422
shapes, and neither echoes the body. `documented_body(model)` (0.18) as the route's
`openapi_extra` puts the untyped body's schema back in OpenAPI.

**The app's own errors, by option** (0.33): the three handlers every app registered beside the
kit's (Kurvenschmiede's `_unhandled_to_500`, `_invalid_server_data_to_500` and
`_value_error_to_400`, Staunlabor's `_unhandled`, keksdose's `_schema_failure_is_a_crash`). All
off by default, so an app calling it as before answers as before:

```python
install_contract_error_handlers(
    app,
    unhandled_errors=True,  # a crash: 500 {"detail": SERVER_ERROR_DETAIL, "error_id": "3f9c0a1b"}
    value_errors=True,  # any other uncaught ValueError: 400 {"detail": str(exc)}
    expose_error_detail=settings.show_error_detail,  # the type and message in the 500: a laptop's choice
    error_logger=logging.getLogger("kurvenschmiede"),  # the line's logger; the kit's own otherwise
)
```

- **A crash** answers JSON a client can read (Starlette's own 500 is the bare text "Internal
  Server Error") with an 8-hex `error_id`, and the traceback is logged at ERROR as `[<error_id>]
  unhandled error on <METHOD> <route template>` — the template (`/api/v1/feedback/{feedback_id}`,
  also for an included router on FastAPI 0.15x), never the path as sent, which may carry a token.
  `server_error_handler(expose_detail=, error_logger=)` is the handler, for an app that
  registers it itself; `SERVER_ERROR_DETAIL` its sentence.
- **A `ValueError`** nobody caught is the domain's "this combination cannot be"
  (`value_error_response`); the kit's refusals, `ValueError`s too, keep their own status.
- **With either, the server's own data refused by its own models is a crash, never a 400**
  (`SERVER_DATA_ERRORS`: pydantic's `ValidationError` raised in a route's body, and
  `PydanticSerializationError`): the caller's input never gets there — FastAPI refuses it as a
  422 first — so a 400 would blame the caller and log nothing.
- An app's own handler for `Exception` (or `500`), `ValueError` or a server-data error,
  registered before the call, is kept.

### `eifi1_server_kit.translation_review`

The wire shapes (`TranslationReviewsResponse`, `TranslationReviewBatch`,
`TranslationReviewClear`, `TranslationReviewOut`, `TranslationVerdict`, the token
responses), the `kit.` scope (`is_kit_key`, `require_kit_keys`), grants over the app's own
locales and areas (`review_grant(…, is_demo=False)` — a demo is granted nothing,
`can_review_kit`, `assert_allowed`, `normalize_locales`, `normalize_areas`,
`ReviewerProfile`), and the review token format (`new_review_token(prefix)`
= prefix + 43 URL-safe characters, `hash_review_token` = SHA-256, `tokens_to_retire`,
`review_token_is_live`, `review_token_expiry`). The four request bodies refuse unknown
fields (0.10): a misspelt `suggestion` is a 422. `TranslationReviewOut` carries
`reviewer_first_name` and `reviewer_last_name` beside `reviewer_name` (0.10).

**A key lies in an area** when it is the area, continues it with `.` or `:` (kastlan's
`ns:key`, 0.10), or is the kit's wording for it under `kit.<area>.` — `in_areas`, and
ui-kit's `keyInArea` on the page. **An app that filters a listing by area in SQL** builds
the filter from `area_like_patterns(grant.areas)` — the four arms per area (`["legal"]` →
`["legal", "legal.%", "legal:%", "kit.legal.%"]`, `None` = no filter) — and never by hand:

```python
from eifi1_server_kit.translation_review import LIKE_ESCAPE, area_like_patterns

patterns = area_like_patterns(grant.areas)
if patterns is not None:
    query = query.where(or_(*(Row.key.like(p, escape=LIKE_ESCAPE) for p in patterns)))
```

Kurvenschmiede found its listing narrowing with `key LIKE 'legal.%'` beside the kit's
`in_areas`, so 0.2.1's `kit.<area>.` arm reached the verdict check and not the list. Name
`LIKE_ESCAPE` in the query (SQLite has no default escape); `LIKE` is case-sensitive in
PostgreSQL, as `in_areas` is.

### `eifi1_server_kit.translation_review` — layer 2

H1's three routes, the area filter, the reviewer's name and the export, written once
(server-services §6, 0.10.0). The ports and the service come with
`eifi1_server_kit.translation_review` and need no FastAPI; the routes are
`eifi1_server_kit.translation_review.router`, the fake and the checks
`eifi1_server_kit.translation_review.testing`.

| Area | Names |
|---|---|
| Ports | `TranslationReviewer(id, first_name, last_name, locale, grant, kit_only=False)` (the app's `review_grant(…)`; keksdose's review token is the same view with `kit_only=True`); `TranslationReviewRow` (read-only: an app's mapped row satisfies it); `ReviewerName`; `NewVerdict`; `TranslationReviewStore[RowT]` (`verdicts(locales, areas)` with the reviewer's name, `put(verdicts)` an upsert per `(locale, key)`, `clear(pairs)` → how many existed, `by_reviewer(id)` oldest first); `Clock`, `utc_now` from `eifi1_server_kit.clock` |
| Service | `TranslationReviewService(store, *, locale_codes, now=utc_now)`: `scope(viewer)` → the grant (403 `NO_REVIEW_ACCESS` without a locale; a token's areas `("kit",)`, 403 `NO_KIT_REVIEW_ACCESS` on a grant with an area limit), `list_reviews`, `save`, `clear`, `export(reviewer_id)`; `VERDICTS_EXPORT_KEY` (`"translation_verdicts"`) |
| Routes (`translation_review.router`) | `TranslationReviewDeps(reviewer=, store=, locale_codes=, now=)`, `translation_review_router(deps, *, prefix="/translations", tags=("translations",))` |
| Testing (`translation_review.testing`) | `InMemoryTranslationReviewStore` (records each write in `writes`), `MemoryVerdict`, `reviewer(**overrides)`; `check_store`, `check_round_trip` |

| Route | Endpoint | Answer |
|---|---|---|
| `GET /translations/reviews` | `list_translation_reviews` | the caller's locales, areas and verdicts; 403 with no locale |
| `PUT /translations/reviews` | `save_translation_reviews` | the rows written, with the caller's name |
| `POST /translations/reviews/clear` | `clear_translation_reviews` | `{cleared}` |

- **No route guard**: every route is "any signed-in", and the viewer's grant decides. A
  demo is granted nothing (`review_grant(…, is_demo=True)`).
- **The refusals are layer 1's**, answered by `install_contract_error_handlers`; in order:
  the body (422, an unknown field too), a token naming a key outside the kit (403),
  `assert_allowed` (422 for a locale the app does not ship, 403 outside the grant).
- **The store filters by area with `area_like_patterns`**, and the service filters its
  answer again with `in_areas`. **`reviewer_name` is in the reader's order**
  (`full_name(first, last, viewer.locale)`), beside the two parts.
- **The kit never commits.** Each request makes at most one store write (`put` or
  `clear`), as its last step. An app's own routes (keksdose's review tokens, kastlan's
  `GET /translations/documents`, which calls `scope(viewer)` for the same 403) go after
  the kit's router.
- **The export is keksdose's shape** for every app, under `data["translation_verdicts"]`:
  `locale`, `string`, `text`, `verdict`, `suggestion`, `note`, `reviewed_at`, oldest first.

### `eifi1_server_kit.auth`

Sign-in, sign-up and the account (auth contract §3–§6, §8). keksdose is the reference.

| Area | Names |
|---|---|
| Addresses | `normalise_email` (trim + lower-case, never strips a `+tag`); `tagged_variant(email, tag)` (keksdose's `taggedEmail`: `None` when there is already a `+` or nothing to split); `invitation_accepts(invited, registered, tag)` (the exact address or the app's own tag on it); `verified_by_invitation(invited, registered)` (the exact address only — a tagged sign-up verifies by its own mail); `addresses_for_reset(email, tag)` (the submitted address, then its tagged variant) |
| The gate | `registration_decision(is_first_user=, on_env_list=, has_valid_invitation=)` → `RegistrationDecision.FIRST_ADMIN` / `INVITED` / `CLOSED` (`.allowed`, `.first_admin`); `parse_env_list`, `env_list_match` (`None` = no list set) |
| Names | `full_name(first, last, locale)` ("First Last"; hu "Last First"; zh "LastFirst" for a CJK name, a Latin one as written; a missing part leaves the other), `first_name_of(first, last, *, last_name_required=True)` (0.11: the first name others see, `None` while the last name is blank — no first-word guessing; 0.36: with `last_name_required=False`, for an app that lets a person give one name, the first name whatever the last), `name_incomplete(first, last, *, is_demo=False, last_name_required=True)` (0.36: `False` asks for a first name only), `erasure_identifiers(email, first, last, old_display_name)` |
| One-time tokens | `mint(prefix="")` → `MintedToken(raw, digest)`, `hash_token` (SHA-256 hex), `is_expired(issued_at, ttl, now)`; `RESET_TTL` 1 h, `VERIFY_TTL` 48 h, `INVITE_TTL` 14 d, `EMAIL_CHANGE_TTL` 48 h; `OneTimeTokenKind` (`password_reset`, `verification`, `invitation`, `email_change` — the mail kinds too) with `ONE_TIME_TOKEN_TTLS`, `EMAIL_CHANGE_TOKEN_KIND` |
| Session claims | `access_claims(sub, now=, lifetime=, extra=)`, `refresh_claims(…)`, `challenge_claims(sub, ChallengeKind, now=, extra=)` (`{sub, type, iat, exp}`, `iat` fractional; `extra` may not override those nor carry a name, email or locale; a challenge's `extra` since 0.21: a passkey ceremony's `challenge`, the 2FA step's `totp_step`); `ChallengeKind` `2fa_challenge` (5 min), `password_change` (10 min), and since 0.21 the passkey ceremonies `webauthn_register` and `webauthn_auth` (5 min each, keksdose's and kastlan's strings; `CHALLENGE_LIFETIMES`); (0.27) `challenge_claims(…, shared_device=True)` carries the sign-in's "This is a shared computer" to the step that starts the session (`SHARED_DEVICE_CLAIM` `"shared_device"`, written only when ticked), `shared_device_of(claims)` reads it back (missing, `null` or `false` is a normal session; anything else, shared); `token_is_revoked(iat, sessions_invalid_before)`; `ACCESS_TOKEN_LIFETIME` 24 h, `REFRESH_TOKEN_LIFETIME` 30 d (also `*_EXPIRE_MINUTES`) |
| Limits | `AuthLimiters(clock=)`: `login` (30 / 5 min per IP), `challenge` (20 / 5 min per IP), `challenge_subject` (10 / 15 min per user), `register` (5 / 5 min per IP), `reset_ip` (10 / h), `reset_address` (3 / h), `verification_resend` (10 / h per recipient), `login_failures` (`LoginFailureThrottle`); each a `Budget` an app may replace |
| Sessions (0.27) | `SessionPolicy(access_lifetime=24 h, refresh_lifetime=30 d, shared_idle=15 min, shared_absolute=4 h, shared_access_lifetime=5 min)` (frozen; one per app, the two normal lifetimes its settings; a shared access token as long as the idle limit is refused); `session_expired(policy, *, shared, started_at, last_active, now)` (shared: `shared_idle` since the last refresh or `shared_absolute` since the start; normal: `refresh_lifetime` since the last refresh, never for its age; ended AT the limit; a `now` behind either instant ends nothing), `session_expires_at(policy, *, shared, started_at, last_active)` (the `expires_at` column), `refresh_lifetime(policy, *, shared, started_at, now)` (shared: `shared_idle`, never past the absolute end, zero there), `access_lifetime(…)` (shared: at most `shared_access_lifetime`, never past the end); `SHARED_IDLE`, `SHARED_ABSOLUTE`, `SHARED_ACCESS_LIFETIME` |
| Schemas | `RegisterRequest`, `LoginRequest` (`shared_device`, `false` when left out, since 0.27; from the mixin `SharedDeviceChoice`, which an app adds to its passkey finish), `RefreshRequest` (`{refresh_token}`, any text: an empty one is the route's 401), `TokenResponse[UserT]` (`expires_at`, set for a demo), `TwoFactorChallenge`, `PasswordChangeChallenge`, `UserCore` (0.32: `UserResponse`'s fields and `name_completion_exempt()` without the derived names, the base of `user_admin.AdminUserRowBase`; 0.36: the knob `last_name_required`, which `name_incomplete` follows on `/auth/me` and the roster, and `feature_level` / `feature_areas`, `None` = never chosen, read from the app's columns or `None` without them), `UserResponse` (on `UserCore`, its answers and schema unchanged; computed `display_name`, `name_incomplete`, the `name_completion_exempt()` hook; `role` may be `null` since 0.21 — always answered, `null` for an account with no role, a kastlan user in no company; a subclass that narrows it to the app's enum keeps it a string; `demo_expires_at`; `text_size` and `contrast`, `None` = never chosen), `ProfileUpdate` (the `offered_locales` knob, settings §6.2; `text_size` and `contrast`, never `null`; 0.36: `feature_level` and `feature_areas`, never `null`, from the knobs `feature_levels` and `feature_area_ids` — a value outside them a 422, the areas each once and stored in the app's order, and while a knob is `None` the field itself a 422 and out of the JSON schema); one name may be enough (0.36, keksdose): the knob `last_name_required` on `RegisterRequest`, `ProfileUpdate` and `UserCore`, `True` by default — `False` takes `""` as the last name (the sign-up still sends the key; the profile clears it), `True` refuses it as 0.35 did, the same `string_too_short` at `last_name` and the same `minLength` 1 in the schema; (0.16, notifications §10.3, automatic only) the zone on the account: `UserResponse.device_timezone` and `ProfileUpdate.device_timezone` (the device's report, never `null`; one this server doesn't know is dropped — left unset, never written — as at sign-up, 0.17.0; no pick: a `timezone` is a 422 from 0.18, as any unknown field — ignored in 0.16 and 0.17; breaking for a stale ≤0.45 bundle only), a `ZoneName` (an IANA zone `zoneinfo` knows, `MAX_ZONE_LENGTH` 64), `RegisterRequest.device_timezone` (an unknown one dropped, never a 422), `apply_zone_update(user, patch, *, is_demo)` (nothing for a demo; pass `skip=PROFILE_ZONE_FIELDS` to `apply_patch`); `TEXT_SIZES` (`normal`, `large`, `xlarge`) and `CONTRAST_MODES` (`system`, `standard`, `more`), with their types `TextSize` and `ContrastMode` (text-size §6, §10.6); the types `Email`, `NewPassword` (8 characters, 72 bytes), `ExistingPassword`, `PersonName` (1–120 trimmed), `LocaleTag`, `UtcDateTime` (always ISO-8601 in UTC; a naive value is read as UTC) |
| The second factor (0.21) | `totp_matched_step(secret, code, *, now, window=1)` → the time step the code matches, one either side of now, the latest match winning, every step compared in constant time (stdlib `hmac`, no pyotp; a malformed code or a backup code is `None`; an empty or non-base32 secret raises); `totp_step_accepted(matched, last_step)` → only a step AFTER the account's last accepted one (RFC 6238 §5.2, keksdose AU-10); `two_factor_challenge_claims(sub, *, last_step, now, shared_device=False)` (the 2FA challenge, five minutes, the last accepted step under `TOTP_STEP_CLAIM` `"totp_step"`; the shared-computer choice since 0.27) and `two_factor_challenge_is_spent(claims, last_step)` (a code was accepted since it was minted: one challenge, one sign-in); `TOTP_DIGITS` 6, `TOTP_STEP_SECONDS` 30, `TOTP_WINDOW` 1; (0.32) `new_totp_secret()` (160 random bits, 32 base32 characters), `totp_uri(secret, *, account, issuer)` (pyotp's `provisioning_uri`, byte for byte) and `totp_code(secret, *, now)` (the code an authenticator shows, for tests) |
| Sign-in timing | `absent_account_check(hash_password, verify_password, *, cost=None)` → the check for an address with no account: one verify against a dummy hash of a random secret (`ABSENT_ACCOUNT_SECRET_BYTES` 32), built lazily and again when `cost()` changes, through the app's own `verify_password`; answers `False`, always (§5.2) |
| Refusals | `AuthErrorCode` (`invalid_credentials` 401, `registration_closed` 403, `email_taken` 409, `invitation_invalid` / `invitation_expired` / `token_invalid` / `token_expired` 400, `session_ended` 401 — every definitive refusal of `/auth/refresh`, auth §11), `AuthError(code, detail=None)` |

**The kit signs no JWT.** Each app keeps its library and secret and hands the claim dicts
to it: `jwt.encode(kit.access_claims(user.id, now=now, extra={"role": user.role}), …)`.
On every request and on refresh: `if kit.token_is_revoked(claims.get("iat"),
user.sessions_invalid_before): …401`. The comparison is exact, so a token minted after a
cut-off in the same second survives. On refresh, every refusal is
`AuthError(AuthErrorCode.SESSION_ENDED)`, and the route's own failure stays a 5xx; a
signed-in endpoint answers 401 only about the session, never for a wrong input (ui-kit's
`attachSessionRefresh` signs out on a second 401; the rule is `auth.tokens`' docstring).

**One-time tokens are stored hashed** — reset, verification and invitation alike (keksdose
kept its verification token in plaintext). Mail `raw`, store `digest`, look up by
`hash_token(submitted)`, delete the row when it is redeemed, and delete the account's
earlier rows when minting a new one.

**A TOTP code is accepted once** (RFC 6238 §5.2; keksdose's audit AU-10, kastlan's reuse
audit): a code stays valid for about 90 seconds, so without a record of the step it was
accepted for, the same code signs in again. Keep the last accepted step on the account
(`users.totp_last_step`, `NULL` until a code is accepted, cleared with the secret), and on
every path that accepts a code — the sign-in, the setup's first code, the disable:

```python
matched = kit.totp_matched_step(secret, payload.code, now=datetime.now(UTC))
if not kit.totp_step_accepted(matched, user.totp_last_step):  # wrong, malformed or spent: one answer
    ...
user.totp_last_step = matched  # same transaction; lock the row first (SELECT … FOR UPDATE)
```

The 2FA challenge is a stateless JWT, so the code alone cannot make it single-use: mint it
with `two_factor_challenge_claims(user.id, last_step=user.totp_last_step, now=now)`, and at
`POST /auth/login/2fa` refuse it as `token_invalid` when
`two_factor_challenge_is_spent(claims, user.totp_last_step)` — read with the row locked.

**A shared computer's session is short on the server, and every sign-out ends it** (0.27;
Marcel, 2026-11-12). A browser restores a closed tab WITH its `sessionStorage`, so a
shared computer's tokens outlive the tab the client keeps them in, and every refresh used to
re-mint 30 days (kastlan's finding). The sign-in carries the choice (`LoginRequest`'s
`shared_device`; the app's passkey finish mixes in `SharedDeviceChoice`), a challenge
carries it to the step that starts the session, and the app's session row keeps it
(`shared_device`, `expires_at`). Then three call sites, each with the row's
`shared_device`, `created_at` and `last_active`:

```python
policy = kit.SessionPolicy(access_lifetime=timedelta(minutes=settings.access_token_expire_minutes))

# /login: the form's choice into the 2FA challenge, or into the session
kit.two_factor_challenge_claims(user.id, last_step=user.totp_last_step, now=now, shared_device=body.shared_device)
# /login/2fa, a passkey's finish: on to the password change's challenge, or into the session
shared = kit.shared_device_of(claims)
kit.challenge_claims(user.id, kit.ChallengeKind.PASSWORD_CHANGE, now=now, shared_device=shared)

# 1. minting a pair, at sign-in and at every refresh
kit.access_claims(
    user.id,
    now=now,
    lifetime=kit.access_lifetime(policy, shared=row.shared_device, started_at=row.created_at, now=now),
    extra={"sid": row.id},
)
kit.refresh_claims(
    user.id,
    now=now,
    lifetime=kit.refresh_lifetime(policy, shared=row.shared_device, started_at=row.created_at, now=now),
    extra={"sid": row.id},
)
# 2. /auth/refresh: refuse, else stamp
if kit.session_expired(
    policy, shared=row.shared_device, started_at=row.created_at, last_active=row.last_active, now=now
):
    raise kit.AuthError(kit.AuthErrorCode.SESSION_ENDED, "Session expired")
row.last_active = now
row.expires_at = kit.session_expires_at(policy, shared=row.shared_device, started_at=row.created_at, last_active=now)
# 3. every request (get_current_user): the route's 401 when the row has ended — `expires_at > now` in SQL
```

A shared session ends 15 minutes after its last refresh and 4 hours after it started; a
normal one, 30 days after its last refresh, as its refresh token would. The idle limit
counts from the refresh, so no request writes; that is why a shared access token lives 5
minutes, shorter than the refresh token: the client refreshes on the first 401 after its
access token ends, and an access token as long as the idle limit (kastlan's 15 minutes)
would end with its refresh token and sign a busy person out. A session left alone ends 10
to 15 minutes after its last request.

**Every sign-out ends the session on the server, shared or not**: the client calls the
app's revoke for its own session (the session the access token's `sid` names) before it
drops its tokens, and the server marks the row ended. A sign-out that cannot reach the
server still signs out on the device; the limits above end the row. The table, its
migration and the routes stay in the app. keksdose and Kurvenschmiede, which kept no
session rows, add them (`user_sessions`, kastlan's shape).

**Per IP a hard limit, per address only a delay** (§5.2). A lock per address would let
anyone lock a known user out by failing on purpose, so `LoginFailureThrottle` counts
failures per submitted address — known or not — and slows the answer down: five free,
then 1 s doubling to 30 s, cleared by a success. Wait BEFORE the password check on every
attempt, or a fast "right" answer tells a guesser that the slow ones were wrong:

```python
limiters = app.state.auth_limiters  # AuthLimiters(), built in create_app
ip = client_ip(request.headers, request.client.host if request.client else None, trusted_hops=HOPS)
if (wait := limiters.login.hit(ip)) is not None:
    raise HTTPException(429, headers={"Retry-After": retry_after_header(wait)})
await asyncio.sleep(limiters.login_failures.delay(payload.email))
user = await authenticate(session, payload.email, payload.password)  # check_absent(password) for unknown addresses
if user is None:  # unknown, wrong password, deactivated — one answer
    limiters.login_failures.record_failure(payload.email)
    raise kit.AuthError(kit.AuthErrorCode.INVALID_CREDENTIALS)
limiters.login_failures.clear(payload.email)
```

**An address with no account costs what one with an account costs** (§5.2): the one 401
must not come back in microseconds for an unknown address and in a quarter of a second for
a known one (Kurvenschmiede measured 3.7 ms against 262.2 ms). Build the check once from
the app's own hasher — the kit hashes nothing — and call it where the real check would be:

```python
check_absent = kit.absent_account_check(hash_password, verify_password, cost=lambda: settings.bcrypt_rounds)


async def authenticate(session, email, password):
    user = await get_user_by_email(session, email)
    if user is None:
        check_absent(password)  # False, after the same work a real check does
        return None
    password_ok = verify_password(password, user.password_hash)  # checked even when deactivated
    ...
```

**The gate.** `registration_decision` makes the first account the admin and then lets in
only a valid invitation — an allow-list entry is one (§2.12). The environment list does
one job now: when it is set, the first account must be on it, so a stranger cannot claim a
fresh deployment; after that it grants nothing. Pass `on_env_list=env_list_match(email,
settings_list)`; `None` (no list) keeps keksdose's open first registration.

**Erasure.** `anonymise_feedback(…, identifiers=kit.erasure_identifiers(user.email,
user.first_name, user.last_name, old_display_name))`: the email, the old display name and
the full name in every order `full_name` writes — never a bare first or last name, which
would shred a report mentioning "Mai" or "Bank" — longest first, so `scrub_text` cannot
leave half a name behind.

**Subclass the schemas**: the app's fields (kastlan's company, keksdose's currency and its
challenge's `encrypted`), its `role` enum, and `name_completion_exempt()` returning
`self.is_demo` for keksdose's demo. `TokenResponse[MyUserResponse]` types the user.

### `eifi1_server_kit.auth` — layer 2: the account routes

Sign-up, sign-in, the session and the account's own settings, written once (auth §12, 0.29):
the routes every app served from its own 6–12k-line copy, whose drift was where the faults
were. The ports (`auth.ports`), the service (`auth.service`), the mails (`auth.mails`) and
the passkey helpers (`auth.passkeys`) need no FastAPI; the routes are `auth.router`, behind
the `fastapi` extra, and the passkey routes need the `passkeys` extra (py_webauthn) too.
The admin half, `user_admin_router` with its scope, came in 0.30 (below), with
`AccountService.start_session` for an app's demo route, and two-factor sign-in in 0.32
(below). Not in the kit yet: a company scope (kastlan writes its own `AdminScope`); the hooks
are generic so it can come later.

**Mounting it**, once per app, beside the app's own routers:

```python
from eifi1_server_kit.auth import AuthLimiters
from eifi1_server_kit.auth.passkeys import RelyingParty
from eifi1_server_kit.auth.router import AuthDeps, auth_router, current_user, invitations_admin_router
from eifi1_server_kit.auth.service import AccountLinks, AccountPolicy

deps = AuthDeps(
    users=user_store,
    sessions=session_store,
    tokens=token_store,
    invitations=invitation_store,
    log=admin_action_log,
    after_commit=after_commit,
    hooks=account_hooks,  # dependencies
    signer=jwt_signer,
    hasher=bcrypt_hasher,
    mailer=mailer,
    mail_backend=settings.mail_backend,
    policy=AccountPolicy(
        app="staunlabor",
        app_name="Staunlabor",
        contact="support@staunlabor.app",
        links=AccountLinks(base_url=settings.app_base_url),
        bootstrap=parse_env_list(settings.admin_emails),
    ),
    passkeys=passkey_store,
    relying_party=RelyingParty(rp_id="staunlabor.app", rp_name="Staunlabor", origins=("https://staunlabor.app",)),
    client_address=caller_address,  # the app's client_ip(..., trusted_hops=vouched_hops(...))
)
app.include_router(auth_router(deps), prefix="/api/v1")
app.include_router(invitations_admin_router(deps), prefix="/api/v1")
app.state.auth_limiters = AuthLimiters()
install_contract_error_handlers(app)
```

`current_user(deps)` is the dependency every other router reuses (`FeedbackDeps.actor`, the
review's reviewer: a mapping from that user, never a second bearer check), and
`admin_guard(deps)` is built on it; `account_service(deps)` answers the request's
`AccountService` for an app's own routes beside the kit's. Each is one callable per
`AuthDeps`, so FastAPI runs it once per request.

| Area | Names |
|---|---|
| Ports (`auth.ports`) | `AccountRow` (read-only; `is_demo`, the `iat` cut-off `sessions_invalid_before` and (0.36) `feature_level` and `feature_areas` optional, `OPTIONAL_ACCOUNT_FIELDS` with what the kit reads instead; the feature fields are in `ACCOUNT_FIELDS` and written only for an app that offers them), `UserStore[UserT]` (`get`, `by_email`, `by_emails`, `count_people`, `count_active(role=)` (0.29), `add(NewAccount)`, `apply(row, changes)` with `ACCOUNT_FIELDS` keys only, `delete`); `SessionRow`, `SessionStore` (`start(NewSession)`, `get`, `touch`, `end`, `end_all(user_id, keep=)`, `live`); `OneTimeTokenRow`, `OneTimeTokenStore` (`put`, `take`, `pending`, `drop`); `InvitationRow`, `InvitationStore` (`get`, `by_token_hash`, `open_for`, `listing(*, accepted=False)` (0.32: `accepted`), `add(NewInvitation)`, `remint(invitation, *, token_hash, expires_at, locale=UNCHANGED, note=UNCHANGED, invited_by_user_id=UNCHANGED)` (0.32: the fields a re-used invitation takes, `UNCHANGED` / `Unchanged` keep the row's), `accept`, `revoke`); `PasskeyRow`, `PasskeyStore` (`for_user`, `by_credential_id`, `add(NewPasskey)`, `used`, `rename`, `remove`, `spend_challenge`); `AdminActionLog`; `AfterCommit` (`later`, `commit_now`); `TokenSigner` (`sign`, `verify`); `PasswordHasher` (`hash`, `verify`); (0.32) `TwoFactorState(enabled, secret, pending_secret, last_step, backup_codes)`, `TwoFactorStore` (`state(user_id, *, lock=False)`, `save(user_id, state)`), `SecretSeal` (`seal(plaintext, *, aad)`, `unseal(sealed, *, aad)`) |
| Service (`auth.service`) | `AccountService(*, users, sessions, tokens, invitations, log, after_commit, signer, hasher, mailer, policy, limiters, hooks=None, passkeys=None, relying_party=None, two_factor=None, secret_seal=None, mail_texts=…, absent_check=None, now=utc_now, sleep=asyncio.sleep, timer=time.monotonic)`, one per request; `AccountPolicy(app, app_name, links, contact, admin_role="ADMIN", default_role="MEMBER", invitable_roles=None, reuse_open_invitations=False, list_accepted_invitations=False, bootstrap=None, sessions=SessionPolicy(), deletion_mode=AFTER_DAYS, deletion_days=30, retention=…, answer_floor=timedelta(seconds=3), mail_date=mail_date)` — `mail_date` writes a mail's `{date}` (0.32: keksdose's day as a sentence), `list_accepted_invitations` adds the accepted invitations to the admin's list (0.32, keksdose's); `AccountLinks(base_url, reset_password="/reset-password", verify_email="/verify-email", confirm_email="/confirm-email", register="/register", settings="/settings", home="/")`; `AuthHooks`; `SessionsEndedReason`; the results `IssuedSession`, `ChallengeIssued`, `TwoFactorChallengeIssued` (0.32), `SignedIn`, `IssuedInvitation`; `AUTH_THROTTLED` (the 429 sentences); `withdraw_deletion(user, *, actor_id)` for 0.30's admin route |
| Routes (`auth.router`) | `AuthDeps` (below), `auth_router(deps, *, prefix="/auth", tags=("auth",))`, `invitations_admin_router(deps, *, prefix="/admin/invitations", tags=("admin",), guard=None)`, `current_user(deps)`, `admin_guard(deps)`, `account_service(deps)`, `app_state_limiters`, `peer_address`, `no_hooks` |
| Mails (`auth.mails`) | `AccountMailText` (`password_reset`, `verification`, `email_change`, `email_change_notice`, `invitation`, `account_deletion`, `account_deletion_operator`, `passkey_added_notice`), `ACCOUNT_MAIL_TEXTS` (seven languages each, `de-CH` formal with "ss"), `ACCOUNT_MAIL_KINDS` (the `kind` each is sent under), `ACCOUNT_MAIL_VALUES` (the placeholders each fills), `account_mail_texts(overrides)`, `mail_date(when, locale)` |
| Passkeys (`auth.passkeys`) | `RelyingParty(rp_id, rp_name, origins)` (0.30: an origin that does not fit the RP id is logged once as a WARNING naming it; the construction stands), `rp_id_fits(rp_id, origin)` (0.30: the origin's host or a suffix of it at a dot, the browser's rule), `registration_options`, `authentication_options`, `verify_registration` → `VerifiedPasskey`, `verify_authentication`, `credential_id_of`, `user_handle_of`, `PasskeyCheckError`, `DEFAULT_PASSKEY_NAME`, `base64url_encode` / `_decode`; py_webauthn imported only here, lazily |
| Tables and stores (`auth.sql`, the `sql` extra) | the mixins `AccountColumns` (with `DemoAccountColumn`, `SessionCutoffColumn`, and (0.36) `FeatureColumns`: `feature_level` `String(16)` and `feature_areas` JSON, both `NULL` until chosen), `SessionColumns`, `OneTimeTokenColumns`, `InvitationColumns`, `PasskeyColumns`, `SpentChallengeColumns`, `AdminActionColumns`, `TwoFactorColumns` (0.32: `totp_enabled`, `totp_secret`, `totp_pending_secret`, `totp_last_step` on the account model); the stores `SqlUserStore`, `SqlSessionStore`, `SqlOneTimeTokenStore`, `SqlInvitationStore`, `SqlPasskeyStore`, `SqlTwoFactorStore` (0.32), `SqlAdminActionLog`, `SqlAfterCommit`; `UtcDateTime` (public in 0.30, `_UtcDateTime` still answers); `alembic_render_item` (0.30); `prune(*, before, now=None)` on the session, link, invitation and passkey stores and `prune_account_rows(*, before, now=None, sessions=, passkeys=, links=, invitations=)` → `AccountPrune` (0.30; `before` must have passed by `now`, the kit's clock unless a test hands its frozen one) |
| Seal (0.32) | `SecretBox(keys, *, label=DEFAULT_SEAL_LABEL)` (`auth.seal`, the `seal` extra: keksdose's `secret_box`, AES-256-GCM, `enc:v1:` values, several keys newest first as a sequence or one string split at whitespace and commas, `key_is_configured`); `SecretSealError` with `SecretKeyMissingError` and `SecretUnreadableError`; `totp_secret_aad(user_id)` and `totp_pending_secret_aad(user_id)` (keksdose's bytes: its values open with `label=b"keksdose.secret_box.v1"`); `SEALED_PREFIX` |
| Signer and hasher (0.30) | `JwtSigner(secret)` (`auth.jwt_signer`, the `jwt` extra: HS256 pinned, `exp` required, `None` for any fault; `JWT_ALGORITHM`), `BcryptHasher(rounds=DEFAULT_BCRYPT_ROUNDS)` (`auth.bcrypt_hasher`, the `bcrypt` extra: 4–31 rounds, past 72 bytes or a malformed hash is no match, never an exception) |
| Wire shapes (`auth`, 0.29) | `SetPasswordRequest`, `PasswordChangeRequest`, `TokenRequest`, `PasswordResetRequest` / `Confirm` / `State`, `EmailVerificationStatus`, `EmailChangeState`, `EmailChangeConfirmed`, `InvitationCheck`, `InvitationAccepted`, `SessionInfo`, `DeletionTerms`, `DeletionResult`, `PasskeyOptions`, `PasskeyRegistrationBegin` / `Finish`, `PasskeyLoginFinish`, `PasskeyRename`, `PasskeyResponse`; `user_admin.InvitationIssued` (0.32: `resent`, true when the invitation was sent again); (0.32) `TwoFactorLogin`, `TwoFactorSetupRequest`, `TwoFactorSetup`, `TwoFactorConfirm`, `TwoFactorDisableRequest`, `TwoFactorCodeText` |
| Limits (0.29) | `AuthLimiters(…, redeem=REDEEM_PER_IP, refresh=REFRESH_PER_IP, password_check=PASSWORD_CHECK_PER_ACCOUNT, email_change=EMAIL_CHANGE_PER_ACCOUNT, export=EXPORT_PER_ACCOUNT)`; the old windows as they were |

**`AuthDeps`** (frozen, compared by identity): the dependencies `users`, `sessions`, `tokens`,
`invitations`, `log`, `after_commit`, `hooks` (default `no_hooks`), `passkeys` (mounts the
passkey routes, with `relying_party`; one without the other is a `ValueError`) and
`two_factor` (0.32: mounts the two-factor routes, with `secret_seal`; the same rule); the
objects `signer`, `hasher`, `mailer`, `mail_backend` (an admin's answer carries a link only
while it is `"console"`), `policy`, `relying_party`, `secret_seal`; `demo_guard` (the app's factory for the
never-list routes, as `FeedbackDeps` takes it); the app's bodies `register_model`,
`profile_model`, `password_change_model`, `set_password_model`, `email_change_model`,
`deletion_model`, `invitation_create_model`, `passkey_login_model`; the app's answers
`me_model`, `token_model` (default `TokenResponse[me_model]`), `challenge_model` (0.34.1: these
three any pydantic model, the kit's subclass or one the app writes out — Kurvenschmiede's, for its
mirror test — with no `# type: ignore`; a `token_model` without `access_token`, `refresh_token` or
`user`, or a `challenge_model` without `challenge_token` or `requires_password_change`, is a
`TypeError` when the router is built), `reset_state_model`, `invitation_check_model`, `invitation_accepted_model`,
`invitation_row_model`, `invitation_issued_model`, `deletion_terms_model`,
`deletion_result_model`; and `mail_texts` (the app's table in place of a kind; checked when
the router is built), `client_address`, `limiters`, `now`, `sleep` and `timer` (0.31: the
monotonic clock the reset request's floor is measured on; a test passes a fake one with a fake
`sleep`). The app's choices, each set on the bodies that read it (a body of the app's that
already says the same taken as it is, one that says otherwise refused when the router is
built): `offered_locales` (0.30: the sign-up's, the invitation's and the profile's locale);
`last_name_required` (0.36, `True`: `False` lets one name be enough — `register_model` and
`profile_model` take `""`, and `name_incomplete` asks for a first name only; while it is `True`,
a body that says `False` is refused); `feature_levels` and `feature_areas` (0.36, `None`:
keksdose's `("simple", "enhanced")` and `("shopping", "assets", "tax")`, set on `profile_model`
as `feature_levels` and `feature_area_ids`, so `PATCH /auth/me` writes them; the rows need
`FeatureColumns`). **The answers about a person say `last_name_required` themselves**:
`me_model`, the `user` in `token_model` and `user_admin_router`'s `row_model` are refused when
built unless their knob is `AuthDeps.last_name_required` — an app with `False` answers its own
subclasses (`class Me(UserResponse): last_name_required = False`). They are checked, not
derived as the bodies are, because the same class is answered elsewhere too (the demo's start
answers `me_model`, an app's own routes its user), and a derived class of the same name beside
it would rename both in the OpenAPI (`…__UserResponse__1`, `…__2`). A `me_model` the app wrote
out without the knob answers `name_incomplete` its own way.

**One name, and the feature level** (0.36, keksdose's Simple/Enhanced round; both opt-in, an app
that sets nothing answers as in 0.35). `PATCH /auth/me` writes `feature_level` and
`feature_areas` for a demo too, unlike its language and appearance: they are what `/auth/me`
answers the shell from, so a demo that could not write them could never look at Enhanced, and
the demo account is erased with them. The account export names them where the row has them.
**A migrated name**: with `last_name_required=False` an empty last name no longer marks an
account whose `first_name` holds a whole old display name (keksdose 0114, Kurvenschmiede), so
such an account is no longer asked to complete its name and, with
`FeedbackDeps.last_name_required=False`, shows that old name whole to others. An app with such
accounts settles them in its migration first, or keeps the feedback's knob `True` meanwhile.

**Two-factor sign-in** (0.32, keksdose's KG-1, its rules exactly): with
`two_factor=two_factor_store, secret_seal=SecretBox(settings.totp_keys)` the router mounts

| Route | What it does |
|---|---|
| `POST /auth/login` | an account with 2FA on answers `{requires_2fa: true, challenge_token}` (five minutes, the last accepted step and the shared-computer choice in it); no session, no `last_login_at` yet |
| `POST /auth/login/2fa {challenge_token, code}` | the per-IP and per-account challenge windows, then: active, 2FA still on, the secret readable, the challenge unspent, the code (its step spent, the row locked) — or a backup code in the same field, spent, its challenge with it — then a forced password change's challenge, then the session; a dead challenge is `token_invalid` |
| `POST /auth/me/2fa/setup {password}` | the password every time; a new secret, sealed as the PENDING one beside the live one, answered as `{secret, otpauth_url}` (the page draws the QR); nothing signs in differently yet |
| `POST /auth/me/2fa/enable {code}` | a code from the pending secret, charged to the password-check window: it becomes the live secret and its step is spent; answers ten backup codes once (`{backup_codes}`); `404 two_factor_not_pending` without a setup |
| `GET /auth/me/2fa` | `{enabled, backup_codes_left}` |
| `POST /auth/me/2fa/backup-codes {password}` | a new set of ten, the old ones dead; `409 two_factor_not_enabled` while off |
| `POST /auth/me/2fa/disable {password, code}` | the password and a live code, then every field cleared; a secret this server cannot open goes by the password alone |

A wrong, malformed or replayed code is `400 two_factor_invalid` (never a 401: two of the routes
are signed in); a secret no key opens, or a setup without a key, is `503
two_factor_unavailable`, and the sign-in says so at `/login`, before a code is typed. A
passkey sign-in counts as both factors. **Backup codes and an admin reset** (Marcel
2026-11-14, over keksdose's "none": a lost phone with no passkey locked the account out for
good): ten codes `ABCD-EFGH-JKLM-NPQR` (no I, O, 0, 1) when it is switched on, kept as digests
(`TwoFactorState.backup_codes`, `TwoFactorColumns.totp_backup_codes`), each good once in place of
the code; and `user_admin_router`'s `POST /admin/users/{id}/two-factor-reset` (mounted with the
store: acknowledged, never one's own, logged as `two_factor_reset`, the account told by the
`two_factor_reset_notice` mail; the roster's `totp_enabled` reads the store). With 2FA off it
asks nothing, logs nothing and mails nobody, but drops a setup left pending (0.37, keksdose:
a `totp_pending_secret` no key opens stops the rotation at its row, and only its owner could
replace it); `AccountService.reset_two_factor` answers `False` for it, nothing live reset, and
writes nothing when none is pending. The route calls it with `pending_only=True` (0.37), which
never touches a live factor: one switched on after the route's check stays, decided under the
row's lock, for a live factor goes only with the confirmation. A password reset
leaves 2FA on, and a new setup from a signed-in session is the way back from a lost
authenticator too. `/auth/me` answers `totp_enabled` from the store. The setup, the
confirmation and switching off are behind the app's `demo_guard`, and the service refuses a
demo itself. `auth.testing` has `InMemoryTwoFactorStore`, `check_two_factor_store` and
`totp_code`.

**`AuthHooks`** — what differs between the apps (§12.2's six seams), every member an optional
coroutine but `observe`, a plain function (0.32); the `hooks` dependency answers them per
request, on the request's own session, so a hook writes in the request's transaction. Each may
raise a kit refusal; a mapping it answers rides on the route's answer, which the app's answer
model declares.

| Hook | Called | Seam |
|---|---|---|
| `on_register(user, invitation \| None, body)` | a sign-up, with its invitation (`None` for the first account) and the app's `register_model` body | 1 |
| `on_invitation_redeemed(user, invitation)` | `/invitations/accept`; an address confirmation's open invitations | 1 |
| `on_email_changed(user, old, new)` | `/auth/me/email/confirm`, after the switch and the new address's invitations (0.31; Kurvenschmiede's pending shares) | 1 |
| `describe_invitation(invitation)` → extras | the check, the accept and the admin's rows (a team's name) | 1 |
| `invitation_scope(admin, scope)` → stored mapping | an admin's `scope`; without it a scope is `invitation_scope_invalid` | 1 |
| `claims(user, session)` → extra claims | every access token minted; may refuse a refresh | 2 |
| `bind(user, claims)` | every signed-in request, after the kit's checks; may refuse | 2 |
| `password_changing(user, body)` → extras | before a voluntary or forced change (keksdose's key wrap); the extras ride on both answers, and the hook may refuse with a kit refusal or the app's own exception, which its own handler answers (keksdose's `wrap_required` 409) | 3 |
| `challenge_extras(user)` → extras | the forced change's challenge (keksdose's `encrypted`) | 3 |
| `reset_extras(user, confirmed)` → extras | the reset's check (`False`) and confirm (`True`) | 3 |
| `passkey_extensions(user \| None, ceremony)` → extensions | both ceremonies' options (keksdose's `prf`) | 3 |
| `passkey_removing(user, passkey)` | before a passkey goes; may refuse | 3 |
| `sessions_ended(user, reason)` | every "every session ends": `logout_everywhere`, `password_changed`, `password_reset`, `forced_change`, `deletion_requested` (and 0.30's `deactivated`) | 4 |
| `deletion_terms(user)` → extras | `GET /auth/me/deletion` (Kurvenschmiede's hand-over count) | 5 |
| `on_deletion_requested(user)` → extras | after the deactivation, before the mail; the extras are the `deletion_request` row's detail too (0.31) | 5 |
| `on_deletion_withdrawn(user)` → extras | `withdraw_deletion` (0.30's admin); the extras are the `deletion_cancel` row's detail (0.31) | 5 |
| `export_data(user)` → `data` | the export's `data` | 5 |
| `erase(user, *, actor_id)` → extras | the erasure (0.30; the actor since 0.31: the admin, `None` for the job) | 5 |
| `purge_files(keys)` | after an erasure's commit: the files nobody names any more (0.30), as bare keys (the store's path is the attachment storage's `object_key(key)`); an app with feedback files sets it, since without it they stay in the store and the erasure logs a WARNING (0.32) | 5 |
| `erasure_identifiers(user)` | an erasure that anonymises the feedback: the app's own strings for the person, added to the kit's `erasure_identifiers` (0.32; keksdose's `legacy_display_name`); never a bare first or last name | 5 |
| `to_me(user)` → the app's `me_model` | `/auth/me` and every token answer's user | 6 |
| `observe(event, outcome)`, synchronous | every decision of the signed-out flows and the refresh (0.32, keksdose's review of 0.32.0.dev4): an `AuthEvent` and a short stable outcome (the table below); an exception it raises is logged at WARNING and changes no answer | — |

**What an app counts** (`AuthHooks.observe`, 0.32; keksdose's review of 0.32.0.dev4). The
answers fold reasons into one code on purpose (`invalid_credentials` for an unknown address, a
wrong password and a deactivated account), and the other hooks never see a refusal, so the
service tells the observer each decision as `(event, outcome)`: an `AuthEvent` (a `StrEnum`,
exported by `eifi1_server_kit.auth`) and a short stable string, never an address, an id or a
token. The outcome is `ok` on success; the internal reason where the answer is one code for
several (or a success with more to say); otherwise the refusal's own code. Every event may also
be `throttled` (its `429`), and a kit refusal raised by one of the app's hooks (`claims` at a
refresh, `invitation_accepting`, `on_register`) is told by its code. A fault, or an exception
without a code (the app's own), is no decision and is told nothing. The observer runs at the
end of the flow, once; the reset request tells it after its floor on every path, so it adds the
same time account or not. Map the pairs onto the app's own counter:

```python
AuthHooks(observe=lambda event, outcome: AUTH_EVENTS.labels(event, outcome).inc())
```

| `AuthEvent` | Route | Outcomes besides `throttled` |
|---|---|---|
| `register` | `POST /auth/register` | `ok`; the invitation's `invalid` (unknown or spent), `expired`, `email_mismatch` (for another address) — all `invitation_invalid` but `expired`; `registration_closed`, `email_taken` |
| `login` | `POST /auth/login` | `ok`; `totp_required` (the code's challenge), `password_change_required` (the forced change's challenge); `unknown_email`, `bad_password`, `inactive_user` (all `invalid_credentials`); `secret_unreadable` (`503 two_factor_unavailable`) |
| `login_2fa` | `POST /auth/login/2fa` | `ok` (an authenticator's code), `backup_code` (a backup code), either way also when a forced change follows (`login_set_password` tells it); `invalid_code`, `replayed_code` (both `two_factor_invalid`); `secret_unreadable`; the dead challenge's `challenge_invalid`, `inactive_user`, `two_factor_off`, `challenge_spent` (all `token_invalid`) |
| `login_set_password` | `POST /auth/login/set-password` | `ok`; `challenge_invalid`, `inactive_user` (both `token_invalid`); `password_change_not_required`, `password_unchanged` |
| `passkey_login` | `POST /auth/passkey/login/finish` | `ok`, `password_change_required`; `challenge_invalid`, `unknown_passkey` (a malformed credential id too), `user_handle_mismatch`, `not_verified` (the assertion: signature, origin, user verification), `challenge_spent`, `inactive_user` (all `passkey_refused`) |
| `refresh` | `POST /auth/refresh` | `ok`; `invalid_token` (not this app's refresh token), `session_ended` (the row ended, gone or someone else's), `session_expired`, `inactive_user`, `revoked` (the cut-off), `password_change_required` (all `session_ended`) |
| `password_reset_request` | `POST /auth/password-reset/request` | `sent`, `send_failed` (the mail failed or was cut at the floor), `unknown_email`, `inactive_user`, `demo_user` — all `204` |
| `password_reset_check` | `POST /auth/password-reset/check` | `ok`; `invalid` (`token_invalid`: unknown, spent, or its account gone), `expired` (`token_expired`); `inactive_user`, `email_changed` (both `token_invalid`) |
| `password_reset_confirm` | `POST /auth/password-reset/confirm` | as the check |
| `email_verify` | `POST /auth/verify-email` | `ok`; `invalid`, `expired`, `email_changed` |
| `email_change_confirm` | `POST /auth/me/email/confirm` | `ok`; `invalid`, `expired`, `inactive_user`; `email_taken` |
| `invitation_check` | `POST /auth/invitations/check` | `ok`; `invalid`, `expired` |
| `invitation_accept` | `POST /auth/invitations/accept` | `ok`; `invalid`, `expired`, `email_mismatch`; `demo_refused` |

**The work after the commit** (`AfterCommit`, §12.5 item 2): the kit never commits but where
a route's answer says whether its mail went out (an address change and its re-send, the
verification's re-send, an invitation and its re-send, a deletion request): there it calls
`commit_now()` and then sends, so a rollback never mails a dead link and the answer is true.
The reset request does the same inside its floor (below). Every other mail (the sign-up's
verification, the passkey notice) goes to `later()`. The app's adapter commits the request's
session in `commit_now` and runs the `later` queue from its session's commit event, each item
on its own, dropping it on a rollback (Kurvenschmiede's `send_after_commit`).

**The reset request answers in the same time, account or not** (0.31, security;
Kurvenschmiede's audit F29). Its answer is `204` either way, and its time must not tell either:
with the unit of work function-scoped (below), a mail queued with `later()` went out inside the
request, so an address with an account answered a provider's round trip later than one
without. Since 0.31 the route charges its windows (a `429` answers at once: they key on the IP
and the typed address, never on the account), then commits its link (`commit_now`) and mails it
inline, and every path, the absent account's, a deactivated one's and a demo's included, commits
too and answers when `AccountPolicy.answer_floor` (default 3 s) has passed since the charge. The
send stays before the answer, so Cloud Run's request-based CPU allocation does not starve it, as
it would a background task after the response. It gets the time left to the floor: a send still
running there (a provider that has stopped answering; Resend times out after 10 s, then retries)
is cut and logged at ERROR, and the person asks again, rather than the answer coming late and
telling. Raise `answer_floor` if the app's provider is slower than about 2.5 s at its slowest.
The kit's other routes need no floor: the sign-up answers `email_taken` by design (after the
invitation and the gate), the invitation's check answers `account_exists` to the link's holder,
the sign-in's absent account is hashed like a present one, and every other anonymous route needs
a link's secret.

| Route | Answer | Codes | Limit |
|---|---|---|---|
| `POST /auth/register` | 201 `token_model` | `invitation_invalid`, `invitation_expired`, `registration_closed`, `email_taken` | `register` (IP) |
| `POST /auth/login` | `token_model` or `challenge_model` | `invalid_credentials` | `login` (IP), `login_failures` (delay) |
| `POST /auth/login/set-password` | `token_model` | `token_invalid`, `password_change_not_required`, `password_unchanged` | `challenge` (IP), `challenge_subject` |
| `POST /auth/refresh` | `token_model` | `session_ended` | `refresh` (IP) |
| `POST /auth/logout` | 204 | bearer | — |
| `GET /auth/sessions` | `[SessionInfo]`, `current` marked | bearer | — |
| `DELETE /auth/sessions/current` | 204, also when ended | `not_signed_in` | — |
| `DELETE /auth/sessions/{session_id}` | 204 | `session_not_found` | — |
| `GET` / `PATCH /auth/me` | `me_model` (0.36: the feature level and areas where the app offers them) | bearer, 422 | — |
| `POST /auth/me/password` | `token_model` (a fresh pair) | `password_incorrect`, `password_unchanged`, `demo_refused` | `password_check` |
| `GET /auth/me/email` | `EmailChangeState` | bearer | — |
| `POST /auth/me/email` | 202 `EmailChangeState` with `sent` | `password_incorrect`, `email_unchanged`, `email_taken`, `demo_refused` | `email_change`, `password_check`, `verification_resend` (recipient) |
| `POST /auth/me/email/resend` | `EmailChangeState` with `sent` | `email_change_not_pending` | `email_change`, `verification_resend` |
| `DELETE /auth/me/email` | 204 | bearer | — |
| `POST /auth/me/email/confirm` | `EmailChangeConfirmed` | `token_invalid`, `token_expired`, `email_taken` | `redeem` (IP) |
| `GET /auth/me/deletion` | `deletion_terms_model` | bearer | — |
| `POST /auth/me/deletion` | 202 `deletion_result_model` | `password_incorrect`, `confirmation_required`, `confirmation_mismatch`, `last_admin`, `demo_refused` | `password_check` |
| `GET /auth/me/export` | the JSON download | `demo_refused` | `export` |
| `POST /auth/verify-email` | `EmailVerificationStatus` | `token_invalid`, `token_expired` | `redeem` |
| `POST /auth/resend-verification` | `EmailVerificationStatus` | `mail_not_sent` (503) | `verification_resend` |
| `POST /auth/password-reset/request` | 204, always, at `answer_floor` (0.31) | — | `reset_ip`, `reset_address` |
| `POST /auth/password-reset/check` / `confirm` | `reset_state_model`, no tokens | `token_invalid`, `token_expired` | `redeem` |
| `POST /auth/invitations/check` | `invitation_check_model` | `invitation_invalid`, `invitation_expired` | `redeem` |
| `POST /auth/invitations/accept` | `invitation_accepted_model` | `invitation_invalid`, `invitation_expired`, `demo_refused` | `redeem` |
| `POST /auth/passkey/register/begin` | `PasskeyOptions` | `password_incorrect`, `demo_refused` | `password_check` |
| `POST /auth/passkey/register/finish` | 201 `PasskeyResponse` | `passkey_registration_refused` (400) | — |
| `POST /auth/passkey/login/begin` | `PasskeyOptions` | — | — |
| `POST /auth/passkey/login/finish` | `token_model` or `challenge_model` | `passkey_refused` (401) | `login` (IP) |
| `GET /auth/passkeys`, `PATCH` / `DELETE /auth/passkeys/{passkey_id}` | `[PasskeyResponse]`, `PasskeyResponse`, 204 | `passkey_not_found` | — |
| `GET /admin/invitations` | `[invitation_row_model]`, the accepted ones too with `list_accepted_invitations` (0.32) | `admin_required` | — |
| `POST /admin/invitations`, `POST /admin/invitations/{id}/resend` | 201 / 200 `invitation_issued_model` (`link` on the console only; `resent` on a re-send and where `reuse_open_invitations` re-used the address's row, which then takes the new request's language, note and inviter, 0.32); logged `invite` / `invite_resend` with `sent` after the commit and the mail (0.32), as the admin's mails are | `invitation_scope_invalid`, `invitation_not_found`, `invitation_closed` | `verification_resend` (recipient) |
| `DELETE /admin/invitations/{id}` | 204 (also when revoked before) | `invitation_not_found`, `invitation_closed` | — |

"Bearer" is `401 not_signed_in` (with `WWW-Authenticate: Bearer`) without a usable access
token and `401 session_ended` once its session is over; nothing else on a signed-in route
answers 401.

- **What the kit settles** (§12.5): session rows and a `sid` in both tokens; sign-up checks the
  invitation, then the gate, then `email_taken`; the first account is the admin, an
  invitation names the role, its exact address counts as verified (a tagged one gets its own
  link); every refusal is coded; every anonymous redemption, the refresh and every signed-in
  password check is limited, charged before the work; a forced change and a reset end every
  session; a reset also verifies the address and answers no tokens; only open, unexpired
  invitations attach at an address confirmation; every pending address change ends with the
  sessions; passkeys are usernameless with user verification required (so a passkey sign-in
  counts as both factors), and each challenge answers once (`spend_challenge`, after the
  signature: only a genuine answer learns it is spent).
- **The `iat` cut-off** is stamped only where the app's row has `sessions_invalid_before`
  (keksdose, Kurvenschmiede, until every token carries a `sid`); a new app ends sessions
  through the rows alone. Tokens minted in the same flow as a cut-off are stamped a
  millisecond after it.
- **The edge and the per-IP windows** are the limiter's (`client_ip`, `vouched_hops`): the
  router keys every IP window by the app's `client_address` and needs nothing else.

### `eifi1_server_kit.user_admin` — layer 2: the admin routes

The admin half of the account layer (auth §12.3–§12.4, user-admin §3–§6, admin §2.4 and §9.2;
0.30): the roster, the four actions, the reviewer scope, the log, the overview, the mail
routes and the operator's erasure, which every app served from its own copy. On layer 1's
rules (`parse_roster_query`, `refuse_self`, `refuse_last_admin`, `confirmation_level`,
`require_confirmation`, `admin_action_record`, `AdminAttention`) and on 0.29's `AuthDeps`: the
same stores, the same `current_user`, and `admin_guard(auth)` unless the app passes its own
guard. The ports (`user_admin.ports`), the scope (`user_admin.scope`) and the service
(`user_admin.service`) need no FastAPI; the routes are `user_admin.router`, behind the
`fastapi` extra.

**Mounting it** (the global scope: keksdose, Kurvenschmiede, Staunlabor), beside 0.29's routers:

```python
from eifi1_server_kit.auth.sql import SqlRosterStore
from eifi1_server_kit.user_admin.router import UserAdminDeps, user_admin_router
from eifi1_server_kit.user_admin.service import AdminPolicy


async def roster_store(session: AsyncSession = Depends(db_session)) -> SqlRosterStore[User]:
    return SqlRosterStore(session, User)


admin = UserAdminDeps(
    auth=deps,  # the app's AuthDeps
    roster=roster_store,
    hooks=admin_hooks,  # optional: a dependency answering UserAdminHooks
    feedback=feedback_service,  # optional: the erasure anonymises the person's feedback
    policy=AdminPolicy(review_locales=UI_LOCALE_CODES, review_areas=REVIEW_AREAS),
)
app.include_router(user_admin_router(admin), prefix="/api/v1")
app.include_router(invitations_admin_router(deps), prefix="/api/v1")  # 0.29's: the same guard
```

A custom guard goes to both: `UserAdminDeps(guard=g)` and `invitations_admin_router(deps,
guard=g)`. kastlan (later) mounts it twice: its company admin with `scope=` its company scope,
`guard=` its company-admin check and `role_sets=True`, and its platform with the global scope
under `prefix="/platform"`.

| Route | Answer | Codes | Limit |
|---|---|---|---|
| `GET /admin/users?limit&offset&sort&q&role&state` (and `roster_query_model`'s fields, 0.32) | `UserListResponse[row_model]` with `summary.active_admins` (and the `summary` hook's counts, typed by `summary_model`, 0.32) and `levels` | 422 (`RosterQueryError`, the app's filter model) | — |
| `POST /admin/users/{id}/active {active, confirm_email?}` | the row | `user_not_found`, `demo_refused`, `self_action`, `other_companies` (a scope's), `last_admin`, `confirmation_required`, `confirmation_mismatch`, the `activating` hook's | — |
| `POST /admin/users/{id}/role {role}` (`role_sets`: `PUT …/roles {roles}`) | the row | `role_not_grantable` (422), `self_action`, `last_admin`, `confirmation_*`, the `role_changing` hook's | — |
| `POST` / `DELETE /admin/users/{id}/password-change` | the row | `account_inactive` (`POST`, 0.32), `other_companies`, `confirmation_*` (a body a proxy dropped fails closed) | — |
| `POST /admin/users/{id}/mail {kind}` | `MailResult` (`link` on the console only) | `account_inactive`, `email_already_verified`, `confirmation_*` (an app's raised level) | `verification_resend` / `reset_address` (recipient) |
| `PUT /admin/users/{id}/reviewer {locales, areas}` (with `review_locales`) | `ReviewerResult` | `reviewer_is_admin`, 422 (unknown locale or area) | — |
| `POST /admin/users/{id}/erase {confirm_email}` (`operator` mode only) | `erasure_result_model` | `self_action`, `other_companies`, `deletion_not_requested`, `confirmation_*` | — |
| `GET /admin/actions?limit&offset&target` | `AdminActionPage[action_row_model]` (actor and target as people) | 422 | — |
| `GET /admin/attention` | `attention_model` | — | — |
| `GET /admin/mail` | `MailBackendInfo` (`{mail_backend}`) | — | — |
| `POST /admin/mail/test` | `MailTestResult` | `demo_refused` | `mail_test` (3 in 10 minutes per admin) |

Every route is behind the guard: `401 not_signed_in` / `session_ended`, `403 admin_required`.
**New codes for the ui-kit's words (ui-kit 0.65):** `user_not_found` (404),
`role_not_grantable` (422), `reviewer_is_admin`, `email_already_verified`,
`deletion_not_requested` (409), and `account_inactive` (409, already in the ui-kit's union) as
the admin mail's answer.

**What the kit settles where the apps differed** (each app's adopt note names its own):
- **No change, no row**: deactivating an inactive account, the role it has, a password change
  already required, the same review scope: the row as it is, no confirmation asked, no log row.
- **The order**: the account (`user_not_found`, then `demo_refused` for a demo account), then
  `self_action`, the scope's account-wide refusal, `last_admin`, then the confirmation the
  server decided (with the app's raised level, `UserAdminHooks.confirmation`).
- **Deactivating** ends every session (`AccountService.end_sessions`: the rows, the `iat`
  cut-off where the row has one, the pending address change, `sessions_ended(user,
  DEACTIVATED)`), logs `{sessions_ended: true}`, and clears nothing else. **Reactivating**
  withdraws a pending deletion first (`deletion_cancel`, the `on_deletion_withdrawn` hook),
  then logs `reactivate`.
- **A role change** gives only grantable roles (`AdminPolicy.grantable`, else
  `AccountPolicy.invitable_roles`, else every role but the reviewer role: one source with the
  invitations), never takes your own admin role away nor the last active admin's, is
  acknowledged, logs `{from, to}` (`{added, removed}` for sets), clears the review scope with
  the role, and keeps the sessions.
- **A forced password change** ends every session (`PASSWORD_CHANGE_REQUIRED`), also on
  oneself, and refuses a deactivated account with the admin mails' `account_inactive` (0.32,
  keksdose's; nothing changed or logged); withdrawing it keeps them ended.
- **The admin's mail** refuses a deactivated account and a verified address's verification,
  is charged to the recipient's public window, commits its link before mailing it, and logs
  `{sent}` after.
- **The reviewer scope** gives the reviewer role with the locales (the app's, `normalize_locales`)
  and takes it away with none (the default role); an admin is refused. Logged `{from: {locales,
  areas}, to: {locales, areas}}`, the scope before and after (0.32; `{locales, areas}` before).
- **The overview** counts the people, the new ones of seven days and the open invitations; the
  deletion requests only in `operator` mode; the app's `attention` hook adds `feedback_waiting`
  and its `extra` tiles; a demo admin sees no count.

**The erasure** (user-admin §6.4), `AccountService.erase(user, *, actor_id, feedback=None)`,
for the operator's route and the job alike: the `AuthHooks.erase(user, *, actor_id)` hook (0.31:
the admin who erased, `None` for the job; the app's own rows: what an erasure deletes or hands
over stays the app's; its counts ride on the answer and the row),
the feedback through `FeedbackService.erase_author` with `erasure_identifiers` (its files to
`AuthHooks.purge_files` after the commit), the invitations the account accepted deleted where
the store has `forget_accepted`, the log scrubbed of the account's address and those
invitations' and, where the log has `scrub_account` (0.31: `[sql]`'s and the in-memory one),
of every row about the account whatever address it names (an address changed since), before
the row goes, every session and link ended, an `erase` row (the admin or no actor, no target,
`{feedback_anonymised, …}`), and the row deleted (`[sql]`'s sessions, links and passkeys
cascade; the log's keys are `SET NULL`). **The `after_days` job** is the app's scheduled job:

```python
async def erase_one(user_id: int) -> bool:  # one transaction per account
    async with sessions() as session, session.begin():
        return await accounts_on(session).erase_if_due(user_id, feedback=feedback_on(session))


async with sessions() as session:
    ids = await SqlRosterStore(session, User).deletion_requested()
run = await erase_due_accounts(ids, erase_one)  # ErasureRun(erased, skipped, failed)
```

`erase_if_due` re-reads the row and erases only a deactivated account whose request is due
(`deletion_due`, the mail's date included), never in `operator` mode; a failure is logged and
holds back no other.

**A demo** (auth §12.6): `AccountService.start_session(user, *, expires_at, refresh=False,
shared_device=False, ip=None, device=None)` → `StartedSession(user, session, access_token,
refresh_token, expires_at)` starts a session row that ends at `expires_at`, with an access token
(its `sid`, the `claims` hook's) living to that end and no refresh token unless asked; with one,
no refresh moves the session past its end. Only `/auth/refresh` moves a row's `expires_at`, and
since 0.30 a signed-in request and the sessions list refuse a row past it. The demo routes stay
the app's (Kurvenschmiede's `demo_router`, keksdose's demo).

| Area | Names |
|---|---|
| Ports (`user_admin.ports`) | `RosterStore` (`page(query, *, admin_role, reviewer_role, filters=None)` — `filters` passed only where the app has a `roster_query_model`, 0.32; `SqlRosterStore.filter_clause(filters)` applies them in a subclass —, `counts(*, since)` → `RosterCounts(people, new, deletion_requests)`, `deletion_requested()`), `AcceptedInvitations` (`forget_accepted(user_id)`, optional, runtime-checkable), `AccountLogScrub` (`scrub_account(user_id)`, optional, runtime-checkable; 0.31) |
| Scope (`user_admin.scope`) | `AdminScope` (`find`, `roster(query, *, filters=None)`, `counts`, `roles_of`, `grantable_roles`, `set_roles`, `active_admins`, `refuse_last_admin`, `refuse_account_wide`, `record_fields`), `GlobalScope` |
| Service (`user_admin.service`) | `UserAdminService`, `AdminPolicy(roles, grantable, reviewer_role, review_locales, review_areas, states, sort_keys, app_actions)`, `UserAdminHooks(to_row, to_rows, attention, confirmation, role_changing, activating, group_names, summary)` (0.32: `summary(admin)` → the roster summary's app counts, under the kit's `active_admins`), `ADMIN_ACTIONS`, `erase_due_accounts`, `ErasureRun` |
| Routes (`user_admin.router`) | `UserAdminDeps(auth, roster, scope, hooks, feedback, guard, policy, role_sets, row_model, action_row_model, attention_model, erasure_result_model, active_change_model, role_change_model, roles_change_model, mail_request_model, summary_model, roster_query_model)` (0.32: the roster summary's model, with `active_admins`; the app's own roster filters, `GET /admin/users` alone, never naming the kit's parameters; a `row_model` on `AdminUserRowBase`, without `display_name`; 0.36: a `row_model` whose `last_name_required` is not `auth.last_name_required` refused when built), `user_admin_router(deps, *, prefix="/admin", tags=("admin",))`, `no_admin_hooks` |
| Account layer (0.30) | `AccountService.start_session`, `end_sessions`, `send_account_mail`, `erase`, `erase_if_due`; `StartedSession`; `AuthHooks.erase`, `purge_files`; `SessionsEndedReason.PASSWORD_CHANGE_REQUIRED`; `AccountPolicy.invitable_roles`; `AuthDeps.offered_locales`; `AuthLimiters(mail_test=MAIL_TEST_PER_ACCOUNT)` |
| Answers (`user_admin`) | `AdminActionPage[RowT]`, `AdminActionRow.target`, `ReviewerResult`, `MailBackendInfo`, `ErasureResult`; `AccountErrorCode` `user_not_found`, `role_not_grantable`, `reviewer_is_admin`, `account_inactive`, `email_already_verified`, `deletion_not_requested` |
| Testing (`user_admin.testing`) | `InMemoryRosterStore(rows)`, `check_roster_store(roster, users, *, admin_role, member_role, reviewer_role, add_demo=None)`, `check_accepted_invitations(store, *, inviter_id, user_id, other_user_id)`, `check_account_log_scrub(log, *, actor_id, user_id, other_user_id)` (0.31) |

**On `[sql]` (Staunlabor):** 0.30 adds **no table and no column**, so the 0.29 migration
needs nothing new. It adds `SqlRosterStore(session, User)` (the roster, the overview's counts
and the job's candidates, over `AccountColumns` as it is; demo accounts left out where the
model has `DemoAccountColumn`) and `SqlInvitationStore.forget_accepted` (deletes rows of the
invitations table as it is). Run `check_roster_store(SqlRosterStore(session, User),
SqlUserStore(session, User))` and `check_accepted_invitations(SqlInvitationStore(session,
Invitation), …)` beside 0.29's suites, and since 0.31
`check_account_log_scrub(SqlAdminActionLog(session, AdminAction), …)`. No 0.29 Protocol gained a
method.

**Stays app-side:** what an erasure deletes or hands over (the `erase` hook), keksdose's API
tokens and push devices at a deactivation (the `sessions_ended` hook), plans and billing,
Kurvenschmiede's transfer (its teams: the opt-in `eifi1_server_kit.teams`, 0.32), keksdose's health, jobs, metrics, push, legal changes,
support, demo budget and user message routes, kastlan's company routes (membership removal,
the user PATCH) and its RLS, the demo routes, the scheduler's wiring of the job, and a row lock
for the job (the port has none; keksdose's `with_for_update` is its own).

### `eifi1_server_kit.user_admin`

User administration and the account's own settings (user-admin contract §3–§7).
keksdose and Kurvenschmiede are the reference. The tables (`admin_actions`, the token
rows), the queries, RLS and company scoping, what an erasure deletes and what an export
holds stay in the app.

| Area | Names |
|---|---|
| Rules | `refuse_self(actor_id, target_id)`; `refuse_last_admin(target_is_admin=, active_admins=, change_removes_admin=)` (kastlan counts per company); `confirm_email_matches(target_email, typed)` (normalised, so case and spaces never fail it and a `+tag` is part of it); `require_confirmation(level, target_email=, acknowledged=, confirm_email=)` (`target_email=None` is a group: the tick alone, never `type_email`) |
| Actions and levels | `AdminAction` (the §4.3 list: `deactivate`, `reactivate`, `role`, `membership_remove`, `password_change_require` / `_withdraw`, `mail_verification` / `mail_reset`, `reviewer`, `invite`, `invite_resend`, `invite_revoke`, `transfer`, `deletion_request`, `deletion_cancel`, `erase`, billing §6's `plan` at `acknowledge`, and §11's group words `group_create`, `group_rename`, `group_delete` (at `acknowledge`), `membership_add`, `membership_role`, and (0.15) `group_deactivate`, `group_reactivate` (a whole company switched off and on); a team's `group_rename` detail is `{}`, a company's `{from, to}`); `ConfirmationLevel` (`none` / `acknowledge` / `type_email`), `CONFIRMATION_LEVELS`, `confirmation_level(action, at_least=)` |
| User list | `parse_roster_query(limit=, offset=, sort=, q=, role=, state=, sort_keys=, accepted_states=, roles=)` → `UserListQuery` (`.search_pattern` for `LIKE`), `parse_sort`, `parse_tokens`, `RosterSort`, `SORT_KEYS`, `STATE_TOKENS`, `DEFAULT_ROSTER_SORT` (newest first), `DEFAULT_PAGE_SIZE` 25, `MAX_PAGE_SIZE` 200 (each with its `value` in the API export since 0.21, for a TypeScript pager to be held to), `RosterQueryError` (422), `LIKE_ESCAPE`; the sort grammar is keksdose's `key[.asc\|.desc]` (a bare trailing dot ascending, since 0.21) plus the contract's `-key` |
| Audit | `admin_action_record(action, actor_id=, target_user_id=, target_email=, detail=, company_id=, target_group_id=, target_group_name=, now=)` → the row's fields (`target_group_name` on a `group_delete` row only) (an `AdminAction`, or the app's own action kept as written); `audit_detail(detail, action=)` (ids, roles, flags and counts only; 0.16: a `group_rename`'s top-level `from` / `to` are names, free text cleaned to at most `DETAIL_NAME_MAX_LENGTH` 200, never refused), `group_name_problem(name)` → `GroupNameProblem` (`blank` / `too_long` / `control_character` / `secret_shaped`) or `None`, the same rule for the app's request schema (0.16), `AuditDetailError`, `DETAIL_TOKEN_MAX_LENGTH` 64, `DETAIL_MAX_BYTES` 2048, `DETAIL_MAX_DEPTH` 3 |
| Schemas | `AdminUserRow` (never the person's `device_timezone`, 0.17.0), `AdminUserRowBase` (0.32: the same row without `display_name`, keksdose's rule that an answer about another person carries first and last name only; `AdminUserRow` is it plus `UserResponse`'s `display_name`, unchanged; `UserAdminDeps.row_model` takes either), `UserListResponse[RowT]`, `ActionConfirmation` → `ActiveChange`, `RoleChange`, `RolesChange`, `MailRequest` (`MailKind`); `MailResult` (a link only on the console, `MAIL_BACKEND_CONSOLE`); `InvitationCreate`, `InvitationRow`, `InvitationStatus`, `invitation_status(…)`; `ReviewerUpdate`; `PersonRef`; `GroupRef`; `AdminActionRow` (`target_group_id`, `target_group`); `EmailChangeRequest`, `EmailChangeConfirm`, `DeletionRequest` |
| Deletion | `DeletionMode` (`after_days`, `operator`), `deletion_schedule(now, mode, days=30)`, `deletion_due(requested_at, days, now, scheduled_at=)`, `deletion_mail_retention_note(backup_days=7, log_days=30)` → `RetentionNote` |
| Export | `export_envelope(app, account, data, now)` (`"format": "eifi1-account-export"`, `"version": 1`), `export_filename`, `EXPORT_PER_USER` (once a minute), `NEVER_EXPORT`; `assert_no_secrets(obj, allow=)` / `secret_paths` → `ExportSecretError`; `looks_secret`, `looks_secret_key`, `looks_secret_value` |
| Attention | `AdminAttention` (`GET /admin/attention`: `feedback_waiting` = OPEN, crashes included, in the admin's scope; `deletion_requests`, `invitations_pending`, `users_total`, `users_new_7d`, `extra`; each `AttentionCount` = `int ≥ 0` or `None` for "no such thing here"; demo accounts never count), `AdminAttention.of(…, demo=)` (every count passed in), `AdminAttention.for_demo(*extra_keys)` (all `None`) |
| Refusals | `AccountErrorCode` (`last_admin`, `self_action`, `other_companies`, `household_has_members`, `confirmation_required`, `confirmation_mismatch`, all 409; `password_incorrect` 400, so a wrong current password never reads as an ended session), `AccountError(code, detail=None, extra=None)` |

**An admin action, in order**: the guards, the confirmation the server decided, the change,
and its `admin_actions` row in the same transaction:

```python
from eifi1_server_kit import user_admin as kit

kit.refuse_self(actor.id, target.id)
kit.refuse_last_admin(
    target_is_admin=target.role is Role.ADMIN and target.is_active,
    active_admins=await count_active_admins(session),  # kastlan: in this company
    change_removes_admin=not body.active,
)
kit.require_confirmation(
    kit.confirmation_level(kit.AdminAction.DEACTIVATE),
    target_email=target.email,
    acknowledged=body.acknowledged,
    confirm_email=body.confirm_email,
)
target.is_active, target.sessions_invalid_before = False, now
record = kit.admin_action_record(
    kit.AdminAction.DEACTIVATE,
    actor_id=actor.id,
    target_user_id=target.id,
    target_email=target.email,
    detail={"sessions_ended": True},
    now=now,
)
session.add(AdminActionModel(**record))  # the app's own model, in the same transaction
```

**The confirmation level is a floor.** `confirmation_level` answers the contract's level;
`at_least=` raises it and never lowers it. keksdose raises the reset mail and the forced
password change to `type_email` for an account whose key a password opens.

**The detail never holds content.** Kurvenschmiede encrypts its content at rest (a
project's name, description and inputs, its gear, a translation's text and note), and a
plaintext copy in `detail` would carry them past the encryption, into a
table every admin reads and past the erasure scrub. So `audit_detail` accepts only short
tokens: a role, a locale, an ISO date. It refuses sentences, addresses, secrets and
anything that is not JSON. A refusal is a bug in the app, and its tests catch it.
One exception (0.16): a company's name is business data, so a `group_rename` detail's
top-level `from` and `to` are free text. They are cleaned, never refused, so the log
cannot turn a rename into a 500, even for a stored name from before the rule: control and
format characters go (a tab or line break becomes a space, a soft hyphen or zero-width
space vanishes), whitespace collapses, and a name over 200 characters is cut, ending in
`…`. A blank or secret-shaped name is left out with its key. The seam is
`audit_detail(detail, action=)`, and `admin_action_record` passes its own action. The rest
of that detail is still tokens, and every other action still refuses a name. A team's
rename keeps `{}`. A NEW name is the app's to refuse, with a 422 at the edge, by the same
rule:

```python
@field_validator("name")
@classmethod
def _name(cls, name: str) -> str:
    if problem := kit.group_name_problem(name):  # "blank", "too_long", ...
        raise ValueError(f"name: {problem}")
    return name.strip()
```

**The user list** takes the contract's `-key` and DataTable's `key.desc` alike. An app
narrows or widens the state vocabulary: Kurvenschmiede has no `invited` rows, and keksdose
keeps `allowlisted`. It also adds its own sort keys. An unknown token is a 422, never an
empty page.

**The export check is a test.** Build the export of a fixture account with every table
filled, then run `kit.assert_no_secrets(export)`. It flags keys named like a secret and
values shaped like one: hashes, JWTs, digests, links with a token. It walks into
containers, so `api_tokens: [{name, scopes}]` passes. `allow=` names a field it flags
wrongly. A feedback file's storage `key` (a keyed digest) is flagged, and rightly left
out rather than allowed: it is an address inside the app, not the user's data
(Kurvenschmiede's 0.30 adoption; keksdose has the same field).

**Plant a secret, too.** The shape check can't know every secret: a value under a harmless
key that has no secret's shape passes it. keksdose's export test also plants known secret
values (a token, a push endpoint, a key wrap) in the fixture and asserts their bytes appear
nowhere in the serialised export. Do the same.

**Deletion** is two-stage: deactivated at once, erased later. In `after_days` mode the
erasure is a Cloud Scheduler → Cloud Run Job, one account per transaction, which
re-checks `deletion_due(…, scheduled_at=row.deletion_scheduled_at)` on the locked row. In
`operator` mode an operator erases from the platform. The email change's link lives
`auth.EMAIL_CHANGE_TTL` (48 h) as a `OneTimeTokenKind.EMAIL_CHANGE` row holding the new
address.

### `eifi1_server_kit.teams` — Teams (opt-in)

Kurvenschmiede's teams, lifted (0.32, Marcel 2026-11-14; user-admin §11): named groups of
accounts, the managers an admin names in each, and invitations into them — with
Kurvenschmiede's tables column for column and its wire shapes field for field, so the app adopts
them with no data migration and no change on the wire. **Opt-in**: an app that mounts neither
router and uses no mixin of `teams.sql` sees nothing change; the account layer and the admin's
routes behave as before unless teams are given. The refusals, the shapes, the port and the
service need no FastAPI or SQLAlchemy; the routes are `teams.router` (the `fastapi` extra), the
tables `teams.sql` (the `sql` extra), the in-memory store and its suite `teams.testing`.

**Mounting it**, beside the account layer's routers and on its `AuthDeps`:

```python
from eifi1_server_kit.teams.router import TeamsDeps, teams_admin_router, teams_router
from eifi1_server_kit.teams.service import TeamAccountHooks, TeamHooks
from eifi1_server_kit.teams.sql import SqlTeamInvitationStore, SqlTeamStore


async def team_store(session: AsyncSession = Depends(db_session)) -> SqlTeamStore[Team, TeamMember]:
    return SqlTeamStore(session, Team, TeamMember, users=User, invitations=Invitation)


async def team_hooks(session: AsyncSession = Depends(db_session)) -> TeamHooks[User]:
    return TeamHooks(
        deleting=lambda ids: grant_counts(session, ids),  # {team_id: grants}, in one call
        member_added=lambda actor, team, user: tell_team_added(session, actor, team, user),
        billing_gate=lambda manager, what: refuse_unpaid(session, manager, what),  # "add" | "resend"
        refuse_address=refuse_demo_address,  # by shape, before the lookup
    )


teams = TeamsDeps(auth=deps, teams=team_store, hooks=team_hooks)  # the app's AuthDeps
app.include_router(teams_router(teams), prefix="/api/v1")
app.include_router(teams_admin_router(teams), prefix="/api/v1")
```

The invitation store is `SqlTeamInvitationStore(session, Invitation, teams=Team)` (an
invitation whose scope names a team gets its `team_id` and `team_role` columns too), and the
joins and the admin log's team names are the ready `TeamAccountHooks`, wired into the app's
hooks:

```python
async def account_hooks(session: AsyncSession = Depends(db_session)) -> AuthHooks[User, Invitation]:
    teams = TeamAccountHooks(team_store_on(session), SqlAdminActionLog(session, AdminActionRecord))
    return AuthHooks(
        on_register=teams.on_register,  # a sign-up through a team invitation joins the team
        on_invitation_redeemed=teams.on_invitation_redeemed,  # /invitations/accept, an address confirmation
        invitation_group=teams.invitation_group,  # the team on the invitation's log rows and in its mail
        invitation_scope=teams.invitation_scope,  # an admin's scope on POST /admin/invitations: a team
        describe_invitation=teams.describe_invitation,  # {scope, team_name, team_role}
    )


# and UserAdminHooks(group_names=teams.group_names): the live name, else the group_delete row's
```

| Route | Answer | Codes | Guard |
|---|---|---|---|
| `GET /teams` | `list[TeamOut]`, the caller's teams by name; the invitations only where they manage | — | signed in (no demo guard) |
| `POST /teams/{id}/members {email, locale?, role}` (`If-Match` optional) | `TeamOut` (`invited` when the address had no account) | `team_not_found` (404), `team_changed`, `manager_named_by_admin`, `manager_kept_by_admin` (`email`), the `billing_gate`'s, the `refuse_address`' | a manager of the team; `demo_guard("teams")` |
| `DELETE /teams/{id}/members/{user_id}` (`If-Match` optional) | `TeamOut` | `team_not_found`, `team_changed`, `manager_removed_by_admin` | the same |
| `POST /teams/{id}/invitations/{inv}/resend` | `TeamOut` with `invited` | `team_not_found`, `invitation_closed`, the `billing_gate`'s | the same |
| `DELETE /teams/{id}/invitations/{inv}` | `TeamOut` | `team_not_found`, `invitation_closed` | the same |
| `GET /admin/teams` | `AdminTeamsResponse {teams, levels}`: each `AdminTeamOut` with its `grant_count`, the levels `CONFIRMATION_LEVELS`' | — | `admin_guard` or `TeamsDeps.guard` |
| `POST /admin/teams {name}` | `TeamOut`, `201` | `team_name_taken` (`name`), 422 (blank) | the same |
| `PATCH /admin/teams/{id} {name}` (`If-Match` optional) | `TeamOut` | `team_not_found`, `team_changed` (`name`), `team_name_taken` | the same |
| `DELETE /admin/teams/{id}` (body `ActionConfirmation`, optional) | `204` | `team_not_found`, `confirmation_required` (a body a proxy dropped fails closed) | the same |
| `POST /admin/teams/{id}/members {email, locale?, role}` | `TeamOut` (`invited` when it invited) | `team_not_found`, the `refuse_address`' | the same |
| `PATCH /admin/teams/{id}/members/{user_id} {role}` | `TeamOut` | `team_not_found` | the same |
| `DELETE /admin/teams/{id}/members/{user_id}` | `TeamOut` | `team_not_found` | the same |

Every answer to a change is the whole team again. **New codes for the ui-kit's words:** a
team's own family, `TeamError(TeamErrorCode)` — `team_not_found` (404; Kurvenschmiede answered
it uncoded), `team_name_taken`, `team_changed`, `manager_named_by_admin`,
`manager_kept_by_admin`, `manager_removed_by_admin` (409) — Kurvenschmiede's spellings, in
`CONTRACT_ERRORS`.

**The rules** (Kurvenschmiede's review of the plan):
- **The version** moves with a rename and every change of who is in the team: an add, a role
  change, a removal, an invitation into it, a join by one. `If-Match` (`3`, `"3"`, `W/"3"`) is
  checked when sent and never demanded; one that names no number is `team_changed`.
- **A re-add is a role change** (`membership_role`); the role a member has, or a team's own name,
  changes nothing and **writes no row**.
- **A manager's reach** is one query: a team they manage, never a system team. They add members
  only, never change or remove a manager, and are asked through the `billing_gate` before an add
  or a re-send (never a removal, a withdrawal or an admin's).
- **An address** is trimmed and lower-cased and offered to `refuse_address` before it is looked
  up. One with no account is **invited into the team** through the account layer
  (`AccountService.create_invitation` with the team in its `scope`, `team_scope(team_id, role)`:
  `{"team_id", "team_role"}`), in the language picked or the inviter's; an open invitation of
  the address into the same team is sent again instead (`invite_resend`), in the role asked for.
  The link is answered only while mail goes to the console.
- **The log** names the team as `target_group_id`: `group_create` and `group_rename` (`{}`),
  `group_delete` (`{members, grants, invitations}` — the open ones — and `target_group_name`),
  `membership_add` (`{role}`), `membership_role` (`{from, to}`), `membership_remove` (`{role}`),
  `invite` (`{invitation_id, role, team_role}`). A join by invitation is a `membership_add`
  whose actor is the invitee; an account already in the team changes nothing.
- **The views**: teams by name; members by last name, first name, id, each with
  `display_name` in the viewer's language; the invitations neither accepted nor withdrawn,
  oldest first, `open` or `expired`, for an admin and the team's managers only; an admin's
  `my_role` is `null`.
- **The system team** (`is_system`, a demo's) is a 404 everywhere and never listed; a demo is put
  in it with `add_system_member(teams, team, user)`: no row, no notice, no new version. No
  self-join and no leave.

| Area | Names |
|---|---|
| Refusals and shapes (`teams`) | `TeamError`, `TeamErrorCode`, `TEAM_ERROR_STATUS`, `TEAM_ERROR_DETAIL`; `TeamRole`, `TeamOut`, `AdminTeamOut`, `AdminTeamsResponse`, `TeamMemberOut`, `TeamInvitationOut`, `TeamInvited`, `TeamIn`, `TeamMemberIn`, `TeamMemberRoleIn`, `MAX_TEAM_NAME_LENGTH` |
| Port (`teams.ports`) | `TeamStore` (`get`, `names`, `name_taken`, `listing`, `of_user`, `managed`, `add`, `rename`, `bump`, `delete`, `members`, `membership`, `add_member`, `set_member_role`, `remove_member`, `open_invitations`, `set_invitation_role`), `TeamRow`, `TeamMemberRow`, `NewTeam`, `Membership`, `team_scope`, `invitation_team`, `invitation_team_role` |
| Service (`teams.service`) | `TeamsService`, `TeamHooks(deleting, member_added, billing_gate, refuse_address)`, `TeamGate`, `TeamView`, `TeamInvitationSent`, `TeamAccountHooks`, `join_team`, `add_system_member` |
| Routes (`teams.router`) | `TeamsDeps(auth, teams, hooks, guard)`, `teams_router(deps, *, prefix="/teams", tags=("teams",))`, `teams_admin_router(deps, *, prefix="/admin/teams", tags=("admin",))`, `team_out`, `if_match_version`, `no_team_hooks` |
| Tables (`teams.sql`) | `TeamColumns`, `TeamMemberColumns`, `TeamInvitationColumns`, `team_role_type`, `TEAMS_TABLE` (`__teams_table__`), `SqlTeamStore(session, model, members, *, users, invitations)`, `SqlTeamInvitationStore(session, model, *, teams)` |
| Testing (`teams.testing`) | `InMemoryTeamStore(users, invitations=None, *, now)`, `MemoryTeamRow`, `MemoryTeamMemberRow`, `check_team_store(store, invitations, *, user_id, other_user_id)` |
| Account layer (0.32, additive) | `AccountService.create_invitation(…, scope=, detail=)`; `user_admin.ports.DeletedGroupNames` (`deleted_group_names(ids)`), on `SqlAdminActionLog` and `InMemoryAdminActionLog` |

**On `[sql]`:** `class Team(TeamColumns, Base)`, `class TeamMember(TeamMemberColumns, Base)` and
`TeamInvitationColumns` beside `InvitationColumns` on the invitation model. The app names the
tables, as with every mixin: `__tablename__ = "teams"` and `"team_members"` for Kurvenschmiede's
(the foreign keys point at `teams` unless `__teams_table__` says another name). They are Kurvenschmiede's
tables as its migrations made them, so its autogenerate finds no change; a new app writes their
migration with its own. Run `check_team_store(SqlTeamStore(…), SqlTeamInvitationStore(…), …)`
beside the account layer's suites, on a database that enforces foreign keys.

**Stays app-side:** what a team is for — Kurvenschmiede's grants to a team and who holds them
(`access.held_by`), the share mails, a team in the export — the `team_added` notice itself, the
billing rule behind the gate, the demo's addresses, and the system team's seed.

### `eifi1_server_kit.settings`

The backend half of the settings round (settings contract §6). The endpoints, their models
and their columns stay in the app.

| Area | Names |
|---|---|
| The PATCH rule | `apply_patch(obj, update, *, not_nullable, defaults=None, skip=())` → the fields written (`obj=None` when every field is skipped); `PatchNullError` (422, `code: "not_nullable"`, `fields`), `PATCH_NULL_CODE` |
| The language | `canonical_locale(tag, offered)`, `parse_accept_language(header, offered)`, `profile_update_model(offered, name="ProfileUpdate")` |
| The app's secrets at start (0.21) | `secret_problems(value, *, name="The secret", min_length=32, placeholders=())` → sentences for the startup log, `[]` for none: not set (`None`, empty, whitespace), a placeholder (`PLACEHOLDER_SECRET`, keksdose's `change[-_]?me` searched anywhere without case, or one of the app's own `placeholders`), too short (`MIN_SECRET_LENGTH` 32, surrounding whitespace not counted); `name` begins each, the value is never in one. A `SecretStr` is read as its text (0.33). `distinct_secrets_problems({name: value, …})` (0.33): each pair that is the same secret (kastlan's "the seal key is the JWT secret") |
| The startup gate (0.33) | `check_startup(problems, *, deployed, log=None)`: a deployment with any problem raises `StartupRefusedError` (a `RuntimeError`, `.problems`, "Refusing to start a deployment: …; ….") naming them all; a laptop logs each as "… Development only." and boots. `is_deployed(app_base_url, *, environ=None, local_origins="private_network", blank_url="deployed")`: run by Cloud Run (`CLOUD_RUN_VARIABLES`: `K_SERVICE`, `CLOUD_RUN_JOB`) or served from an origin that is not a laptop's — both fail towards "deployed"; an app's explicit signal (Kurvenschmiede's `DEPLOYMENT`) is ORed in. Which origins are a laptop is `local_origins` (`LocalOrigins`, 0.35): `"private_network"`, `origin_is_local` (a LAN address, a `.local`/`.test` name, a dotless machine name), or `"this_machine"`, keksdose's `app_base_url_is_remote` widened to all that this machine alone reaches (`localhost` and `.localhost`, loopback, `0.0.0.0`/`::`: a server at home is a deployment). `blank_url` (`BlankUrl`) says what an empty URL is: `"deployed"`, or keksdose's `"local"` — a value set and unreadable (no scheme) is a deployment either way. Which checks run stays the app's |

**One rule for every settings body** (§6.1), whatever its verb — keksdose's push writes
stay PUT. An omitted field keeps its value; an explicit `null` clears a nullable field;
an explicit `null` on a field that can't be empty is a 422; unknown fields are a 422; the
answer is the whole resource. `apply_patch` does the first three from the body's
`model_fields_set`, the one thing that tells "left out" from "sent as null":

```python
from eifi1_server_kit.settings import apply_patch

@router.patch("/company/settings", response_model=CompanySettingsOut)  # rule 5: the whole resource
async def update_settings(body: CompanySettingsUpdate, …) -> CompanySettings:  # extra="forbid": rule 4
    apply_patch(company, body, not_nullable=("default_language", "default_account_country"))
    return company
```

`not_nullable` is required, so an endpoint whose fields may all be cleared says `()` out
loud. `defaults={"overspend": True}` makes a `null` reset to a value instead of `None`
(keksdose's push preferences). Every null is checked before anything is written, so a
refused body never leaves the row half changed. `skip=("types",)` leaves a field to the
caller: a null on it is still refused with the others, but it is neither written nor
answered (notifications' `types`, which `apply_switches_patch` writes). A body whose
every field is skipped has no row to write onto and passes `obj=None` (kastlan's
notification settings, `types` alone): the nulls are checked, nothing is written, and the
answer is `{}`. A model without `extra="forbid"`, a guard naming no field of the model,
or `obj=None` with a field that isn't skipped is a `TypeError` / `ValueError` on the
first call.

**The account's language** (§6.2) is one canonical `locale` from the app's offered
languages. `canonical_locale(tag, offered)` normalises case and `_` (`de_ch` → `de-CH`),
takes an exact offered tag, else the language's offered tag (`de`, `de-DE` → `de-CH`),
else `None`; it answers the tag as the app writes it, because every client compares the
stored string. It replaces keksdose's `canonical_locale`, kastlan's `normalize_lang` and
Kurvenschmiede's `LanguageIn`. `ProfileUpdate` takes the offered languages through a knob,
so `PATCH /auth/me` stores the canonical tag and answers an unoffered one with a 422:

```python
from eifi1_server_kit import auth, settings

# Either the class for the app's languages, in one call…
ProfileUpdate = settings.profile_update_model(("de-CH", "en", "fr", "it"))


# …or, to add fields, a subclass that sets the knob (mypy takes no call as a base class).
class KeksdoseProfileUpdate(auth.ProfileUpdate):
    offered_locales = LANGUAGES
    reporting_currency: CurrencyCode | None = None
```

`parse_accept_language(header, offered)` is for a mail to someone without an account; for
everyone else, mails and pushes use the account's locale, and the server never guesses
from the request. Nothing writes the account's locale on its own (§6.2): a data migration
through `canonical_locale` replaces keksdose's session-start sync.

### `eifi1_server_kit.demo`

The demo's server half (landing-demo contract §5–§7). The demo data and its seeder, the
access mechanics, the reap's row list and the refusal at each route stay in the app.

| Area | Names |
|---|---|
| Settings | `DemoSettings`: `demo_session_enabled` (**False**), `demo_user_max_age_hours` 24, `demo_session_max_live` 500, `demo_session_rate_max` 5, `demo_session_rate_window_seconds` 3600; `.demo_user_max_age`, `.demo_session_rate` (a `Budget`) |
| The gate | `DemoGate(settings, reap_limit=20).admit(ip, *, reap, count_live, is_ready, now=None)` → `DemoAdmission(now, cutoff, reaped)`; the callbacks' protocols `DemoReaper`, `DemoCounter`; `REAP_PER_START` 20 |
| Refusals | `DemoErrorCode` (`demo_disabled` 404, `demo_rate_limited` 429 + `Retry-After`, `demo_capacity` 429, `demo_not_ready` 503, `demo_read_only` 403, `demo_refused` 403), `DemoError(code, detail=None, *, retry_after=None)`, `refuse_demo(user_is_demo, what)` |
| Read-only (model R) | `demo_write_allowed(method, path, allow=frozenset())`, `READ_METHODS` |
| The user | `demo_address(domain)` (`demo+<32 hex>@demo.<domain>`), `is_demo_address(email, domain=None)`, `demo_password()`, `DEMO_FIRST_NAME`; `demo_expires_at(created_at, settings)`, `stale_cutoff(now, settings)` |

**The settings** are meant to be inherited by the app's own, so each reads its environment
variable there; the switch is off by default, and keksdose turns it on in its subclass:

```python
from eifi1_server_kit.demo import DemoSettings


class Settings(BaseSettings, DemoSettings):
    demo_session_enabled: bool = True
```

**The start**, in §5.1's order: the switch (404), the per-IP window (429 with
`Retry-After`, before any database work), the reap of at most the 20 oldest stale users,
the live cap counting only users younger than the maximum age (429), the demo data in any
version (503) — then the app mints. The reap and the count get one cutoff, so no user is
both stale and live:

```python
gate = app.state.demo_gate  # DemoGate(settings), built in create_app

@router.post("/auth/demo-session", status_code=201)
async def demo_session(request: Request, body: DemoSessionRequest | None = None, session=Depends(db)) -> TokenResponse:
    admission = await gate.admit(
        request_client_ip(request, settings, edge_header="x-kastlan-edge"),  # limiter's, 0.33
        reap=lambda *, cutoff, limit: demo_service.reap(session, cutoff=cutoff, limit=limit),  # commits per user
        count_live=lambda *, cutoff: demo_service.count_live(session, cutoff=cutoff),
        is_ready=lambda: demo_service.is_ready(session),
    )
    user = await demo_service.mint(
        session,
        email=demo_address("kastlan.app"),
        password_hash=hash_password(demo_password()),
        first_name=DEMO_FIRST_NAME,
        created_at=admission.now,  # so the token and /auth/me end at the same instant
        locale=canonical_locale(body.locale if body else None, LANGUAGES) or DEFAULT_LOCALE,
    )
    token = jwt.encode(access_claims(user.id, now=admission.now, lifetime=settings.demo_user_max_age), …)
    ends = demo_expires_at(admission.now, settings)
    return TokenResponse(access_token=token, refresh_token=None, expires_at=ends, user=…)
```

The reap callback commits per user (a savepoint each), so a refusal after it never rolls
it back and one bad row can't block the batch; the same function serves the scheduled job
with `stale_cutoff(now, settings)`. **The token lives as long as the account** (24 h, no
refresh token), and ships only together with the refusals of §6.4.

**Read-only, layer 1** (model R, §6.3), in the app's `get_current_user`. GET, HEAD and
OPTIONS always pass; anything else only on the app's allow-list, which is empty by default:

```python
DEMO_WRITES = frozenset(
    {"POST /api/v1/auth/logout"}
)  # keksdose: {"POST /assistant/ask", "DELETE /assistant/threads/{id}"}

if user.is_demo and not demo_write_allowed(request.method, request.url.path, DEMO_WRITES):
    raise DemoError(DemoErrorCode.DEMO_READ_ONLY)
```

The demo's database layer — the read-only database transaction — is a recipe, not kit
code (§6.3); it is not the kit's layer 2, and a feedback service running in the app's
session keeps it.
**`refuse_demo(user.is_demo, "passkeys")` on every never-list route (§6.4), GET ones
included**: layer 1 catches only writes, and the account export is a GET. Mail to a demo
address is skipped silently (`is_demo_address`). Every app passes `is_demo` to
`name_incomplete`, or each demo is asked for a last name it doesn't have (where one name is
enough, 0.36's `last_name_required=False`, a demo's "Demo" is complete anyway).

**The demo's accounts and the start's route** (0.34, round B of the kit inventory). keksdose,
Kurvenschmiede and kastlan each wrote `count_live`, the reap and the mint over the account table
and the same `POST /auth/demo-session` around `DemoGate`. `DemoAccounts` is the port the start
runs on (`is_ready`, `count_live`, `reap`, `mint`); `demo.sql` the store, `demo.router` the route:

```python
from eifi1_server_kit.demo import DemoGate
from eifi1_server_kit.demo.router import DemoSessionDeps, demo_session_router
from eifi1_server_kit.demo.sql import SqlDemoAccounts


async def demo_accounts(session: RequestSession) -> SqlDemoAccounts[User]:
    return SqlDemoAccounts(
        session,
        User,
        domain="kurvenschmiede.app",
        hasher=password_hasher(),
        role=UserRole.MEMBER,
        ready=demo_service.is_ready,
        prepare=demo_service.join_demo_team,
    )


mount(
    app,
    demo_session_router(
        DemoSessionDeps(
            accounts=demo_accounts,
            locale=language_of,
            client_address=caller_address(get_settings, edge_header="x-…-edge"),
            token_model=TokenResponse[UserResponse],
            me_model=UserResponse,
        )
    ),
    prefix="/api/v1",
)
app.state.demo_gate = DemoGate(get_settings())
install_account_layer(app, auth_deps)
```

| Part | What |
|---|---|
| The store (`demo.sql`) | `SqlDemoAccounts(session, users, *, domain, hasher, role, ready, prepare=None, delete=<the row>, extra=None)` over an account model with `is_demo` and `created_at`: `count_live(cutoff=)` (made at or after it); `reap(cutoff=, limit=)` — the oldest first, each in a savepoint of its own (one that cannot go stays and is logged as a count), then a commit when any went, so a refusal later in the start never undoes it (`DemoReaper`'s rule); `mint(created_at=, locale=)` — `demo_address(domain)`, `hasher.hash(demo_password())`, `DEMO_FIRST_NAME` and no last name, `is_demo`, verified, `created_at` and (where the model has it) `last_login_at` at the gate's instant, `extra` the app's own columns, then `prepare(session, user)`. Flushed, never committed. `ready(session)` answers whether the demo data is there; `delete(session, user)` is keksdose's foreign-key plan |
| The route (`demo.router`) | `DemoSessionDeps(accounts=, locale=, gate=app_demo_gate, service=app_account_service, client_address=<the TCP peer>, token_model=TokenResponse, me_model=UserResponse, started=None, now=utc_now)`, `demo_session_router(deps, *, prefix="/auth")`: `POST /demo-session` (`DEMO_SESSION_PATH`) with `DemoSessionRequest {locale?}` → 201 `token_model` (`refresh_token` null, `expires_at` the account's end): the gate in §5.1's order at `now()`, the mint, `AccountService.start_session(user, expires_at=demo_expires_at(...), ip, device)`, `started(request, user)` (keksdose's analytics event), `me`. `token_model` and `me_model` are any pydantic model (0.34.1): the kit's `TokenResponse[...]` and `UserResponse` subclass, or the app's own written out (Kurvenschmiede's, for its mirror test) with no `# type: ignore`; a `token_model` without `access_token`, `refresh_token`, `user` or `expires_at` is a `TypeError` when the router is built. `app_demo_gate` reads `app.state.demo_gate`; the default `service` needs `install_account_layer` |

| App | Deletes | Calls instead |
|---|---|---|
| Kurvenschmiede | `demo_service.count_live`, `reap`, `mint`'s row; `adapters/api/demo_router.py` | `SqlDemoAccounts(…, ready=demo_service.is_ready, prepare=` its join of the demo team`)`, `demo_session_router`; `converge`, `is_ready` and the demo's addresses stay |
| keksdose | `demo_session_service.count_live`, `reap_stale`'s loop, `create_demo_session`'s row, `demo_end`; `auth_router.demo_session` | `SqlDemoAccounts(…, ready=preview_service.is_ready, prepare=` its `set_current_user` and `enter_preview`, `delete=` its `_delete_demo_user`)`, `demo_session_router(…, token_model=KeksdoseTokenResponse, started=` its Plausible event`)`; its RLS bypass in the store's dependency; the daily `demo_cleanup` job calls `reap` with `stale_cutoff` |
| kastlan (after its pause) | `demo_session_service.count_live`, `reap`, `mint`'s row; `auth_router.demo_session` | the same, `prepare=` its demo company's membership, `now=` its clock, on its system session |

### `eifi1_server_kit.dev_switch`

The dev switch (top-bar contract §2.7, §6.1–§6.3; §6 wins), 0.14: in local development
only, a signed-in user sets their OWN role and plan with `POST /dev/switch {role?, plan?}`
(the kit's `DevSwitchers`), and the server enforces them. **The route lets a user make
themselves ADMIN**, so it must be impossible to switch on in a deployment by accident.
Layer 1: the gate, the startup check, the body and its validator; the two routes are
`dev_switch.router` (0.33, the `fastapi` extra), and the writes are the app's.

| Area | Names |
|---|---|
| Settings | `DevSwitchSettings`: `dev_switch_enabled` (**False**; `<APP>_DEV_SWITCH_ENABLED`, set only in the local `.env`) |
| The gate | `dev_switch_enabled(*, flag, local_run, production)` (true only for the flag AND the app's proof of a local run — a bool or a callable, asked only when it matters — AND not production; anything but real booleans shuts it), `assert_dev_switch_safe(*, flag, production)` → `DevSwitchUnsafeError` (a `RuntimeError`, at start), `require_dev_switch(gate)` (the route dependency: 404 unless `gate()` is `True`, the second lock behind the mount) |
| The database proof (0.21) | `database_is_local(url, *, ports=LOCAL_DATABASE_PORTS, socket_dirs=LOCAL_SOCKET_DIRS)`: a Postgres URL whose every host is a loopback host (`localhost`, 127.0.0.0/8, `::1`) on one of `ports` (5432; no port is 5432), or a unix socket in one of `socket_dirs` (`/run/postgresql`, `/var/run/postgresql`, `/tmp`). Never the host alone: the apps' `cloud-sql-proxy` tunnels to their live databases listen on 127.0.0.1 too (kastlan 5433–5436, keksdose 5433, Kurvenschmiede 55432). False for no host (the driver's pick, keksdose's Cloud Run URL), several hosts or ports, `0.0.0.0`, SQLite, anything unparsable. An app whose local Postgres is elsewhere passes `ports=` — once no tunnel of its own uses that port |
| The origin (0.30) | `origin_is_local(url)`: is the site served where the internet cannot reach it? Its host is `localhost`, `0.0.0.0`, a name under `.localhost`, `.local`, `.test`, `.home.arpa` or `.internal`, a loopback, private or link-local address (a phone on the desk opens the dev server over the LAN), or (0.34) a machine's name without a dot, `http://bench-laptop:5175` — letters, digits and hyphens, not a number (a browser's IPv4 address), not two letters (a country's TLD), not `xn--`. False for anything else and anything unreadable: the doubt is a deployment. An app's boot asks it before it refuses a deployment's mistakes or only warns on a laptop (Staunlabor's); not the dev switch's proof, which is stricter |
| The wire | `DevSwitchRequest` (`role`, `plan`, `today`, at least one; extra fields refused; `today: null` clears the override, left out it is unchanged — `sets_today` tells them apart), `DevSwitchAnswer(role, plan, today)`, `validate_dev_switch(request, *, roles, plans=(), clock=False)` (the app's spelling back, compared without case; 422 otherwise; `today` kept as sent with `clock=True`, refused without it), `DEV_SWITCH_PATH` (`/dev/switch`), `DEV_SWITCH_LOG_TAG` (`dev_switch`) |
| The dev clock (0.20) | `effective_today(override, *, gate, today)`: the override while `gate` (the route's own predicate, or a callable) is exactly `True`, else the app's real `today()` — required, in the app's time zone (the server's own date is UTC on Cloud Run) — so an override left in a local database never applies in a deployment. The route passes `clock=True` to `validate_dev_switch`. Every path that asks for today asks this; the client takes today from `DevSwitchAnswer.today` while one is set (ui-kit's `DevMenu` "Time" section) |
| Refusals | `DevSwitchError`, `DevSwitchErrorCode`: `dev_switch_disabled` 404, `dev_switch_unknown_role` / `dev_switch_unknown_plan` 422, `dev_switch_refused` 409 (the app's own invariant), `dev_switch_no_clock` 422 (a `today` for an app without `clock=True`); `DEV_SWITCH_ERROR_STATUS`, `DEV_SWITCH_ERROR_DETAIL` |

**An environment name is never the gate** (§6.1). keksdose runs a hosted dev deployment
(`keksdose-dev`) and its `metrics_environment` defaults to `"dev"`; kastlan's
`environment` and Kurvenschmiede's `DEPLOYMENT` both DEFAULT to `"development"`, so a
deployment that forgot its variable would mount the route. The gate needs all three: the
explicit flag, the app's proof of a local run, and production off.

```python
class Settings(BaseSettings, DevSwitchSettings):  # KASTLAN_DEV_SWITCH_ENABLED=true in .env only
    model_config = SettingsConfigDict(env_prefix="KASTLAN_")


def dev_switch_on(settings: Settings) -> bool:
    return dev_switch_enabled(
        flag=settings.dev_switch_enabled,
        # This machine's own Postgres (not a tunnel on the loopback) and not on Cloud Run — never
        # `environment != "production"`, whose default is "development". KS adds its shipped key ring.
        local_run=lambda: database_is_local(settings.database_url) and "K_SERVICE" not in os.environ,
        production=settings.environment == "production",
    )


def create_app(settings: Settings) -> FastAPI:
    assert_dev_switch_safe(flag=settings.dev_switch_enabled, production=settings.environment == "production")
    ...
    if dev_switch_on(settings):  # otherwise absent: 404
        app.include_router(dev_router)


dev_router = APIRouter(
    include_in_schema=False, dependencies=[Depends(require_dev_switch(lambda: dev_switch_on(get_settings())))]
)


@dev_router.post(DEV_SWITCH_PATH)
async def dev_switch(body: DevSwitchRequest, user=Depends(get_current_user), session=Depends(db)) -> DevSwitchAnswer:
    body = validate_dev_switch(body, roles=[r.value for r in Role], plans=PLANS)  # signed in, NOT require_admin
    ...  # the app's writes, below; then commit


@dev_router.get(DEV_SWITCH_PATH)
async def dev_switch_state(user=Depends(get_current_user)) -> DevSwitchAnswer:
    return DevSwitchAnswer(role=user.role, plan=...)  # the plan in effect, billing on or off
```

- **`GET /dev/switch` is the client's probe**, behind the same gate: a 404 means the gate
  is shut, so the client hides `DevSwitchers` (`enabled={import.meta.env.DEV && answered}`)
  rather than drawing flasks with nothing behind them; an answer gives `currentRole` and
  `currentPlan`, which the overview can't while billing is off (kastlan's `/billing/*` is
  404 then).

- **A signed-in user only, never ADMIN**: a lesser role must be able to switch back
  (`DevSwitchers` keeps the original role in session storage, "Back to {role}").
- **The role is written in the local database**, as every app reads it from the row:
  keksdose `users.role`; kastlan the acting company's `user_role_assignments` (replace
  the caller's roles there), then `issue_session`; Kurvenschmiede `users.role` on the
  caller's row directly, skipping `set_role`'s self and last-admin refusals. What the app's
  own rules refuse is `DevSwitchError(DevSwitchErrorCode.DEV_SWITCH_REFUSED, …)`, 409:
  keksdose's demo account, Kurvenschmiede's plan for a role that has none of its own.
- **The plan goes through the operator's grant, permanent** (`comped_until=None`):
  keksdose `set_plan`, kastlan `BillingService.set_plan`, Kurvenschmiede `change_plan` on
  the caller's own row. Billing §16's permanent-grant warning then shows, which is right —
  except on a row under a running beta grant (keksdose before launch): `comped_until=None`
  keeps beta and moves only the plan, so no permanent grant is made. Accepted: the switch
  is for previewing limits. With billing off nothing is enforced.
- **No admin action log entry**, or one tagged `dev_switch` (`DEV_SWITCH_LOG_TAG`).
- Keep the route out of the OpenAPI schema (`include_in_schema=False`); KS's demo walk
  classifies it `not_in_the_demo` and tests that a production settings object doesn't
  mount it.

**The routes, ready** (0.33, `eifi1_server_kit.dev_switch.router`, round A of the kit
inventory: keksdose's, Kurvenschmiede's and kastlan's `adapters/api/dev_router.py` as one).
`dev_switch_router(DevSwitchDeps(gate=, switcher=, roles=, plans=(), clock=False, guards=(),
answer_model=DevSwitchAnswer), *, tags=("dev",))` is the GET probe and the POST above, out of
the schema; the gate runs first (a 404 to anybody, signed in or not), then the app's `guards`
(its demo refusal), then `switcher` — the app's dependency answering a `DevSwitcher` for the
signed-in caller on the request's session, whose `current()` is the probe's answer and whose
`switch(request)` gets the body already through `validate_dev_switch`. `answer_model` is the
POST's answer where it is not a `DevSwitchAnswer` (kastlan re-mints the session):

```python
class Switcher:  # DevSwitcher: the app's writes, on the caller's own row
    def __init__(self, session: AsyncSession, user: User) -> None:
        self.session, self.user = session, user

    async def current(self) -> DevSwitchAnswer:
        return DevSwitchAnswer(role=self.user.role.value, plan=self.user.plan)

    async def switch(self, request: DevSwitchRequest) -> DevSwitchAnswer:
        if request.role is not None:
            self.user.role = UserRole(request.role)
        if request.plan is not None:
            await set_plan(self.session, self.user, request.plan, comped_until=None)
        return await self.current()


async def switcher(user: AppUser, session: RequestSession) -> Switcher:
    return Switcher(session, user)


if dev_switch_on(settings):
    app.include_router(
        dev_switch_router(
            DevSwitchDeps(
                gate=lambda: dev_switch_on(get_settings()),
                switcher=switcher,
                roles=[role.value for role in UserRole],
                plans=list(PLANS),
                guards=(refuse_demo_dev_switch,),
            )
        ),
        prefix="/api/v1",
    )
```

### `eifi1_server_kit.billing`

Billing, plans and payment (billing contract §10 and §14; its §12 wins over the sections
above it, and §14.16 over the rest of §14). All three apps charge through a Merchant of
Record — Paddle (decision 16), one account for the three apps — in CHF and EUR, with
Paddle's checkout and a hosted portal only. A lapsed payer is read-only, never locked.
Layer 1: the subscription row and `billing_events`, the routes, the gate's allow-list, the
notice job's query, mail and trigger, and the provider seam stay in the app — unless it
adopts layer 2 (0.34, the next section), which ships the routes, the tables and the job's
loop. The kit sends
one request each for checkout, portal, cancel and undoing a cancel, through
`billing.PaddleClient`, only with the **`billing` extra** (httpx, imported lazily: `import
eifi1_server_kit.billing` never needs it). **Lemon Squeezy is gone** since 0.8 (deprecated
in 0.7): `BillingProvider` is `paddle` alone, and a price id is text.

| Area | Names |
|---|---|
| Settings | `BillingSettings`: `billing_enabled` (**False**), `billing_provider` (`BillingProvider`: `paddle`; any other provider fails at start), `billing_api_key`, `billing_webhook_secret` (both `SecretStr`; with the provider, required to switch on), `billing_signature_tolerance` (seconds, Paddle's 5 by default), `billing_price_ids` (plan → currency → interval → price id, or a list with retired ids after the current one), `billing_launch_at`, `billing_app` (the app's tag, set in code — lowercase, a letter first, checked even where the app's subclass redeclares the field as `str`; with Paddle, required to switch on), `billing_environment` (`PaddleEnvironment`: `sandbox`, `live`; unset: the key's prefix), `billing_checkout_page_url` (the pay page), `billing_hosted_checkout_url` (wins over it); `.require_billing_enabled()` (404 `billing_disabled`), `.billing_price_id(plan, currency, interval)` (503 `billing_not_configured`), `.billing_price_ref(price_id)` → `PriceRef`, `.billing_plan_for_price(price_id)`, `.billing_webhook_key()`, `.billing_standing(row, now, *, retry_grace=None)` (with `billing_launch_at` as the launch), `.billing_api_environment()` (503 if unknown), `.verify_billing_webhook(provider, raw_body, headers, *, now=None)` (the secret AND the tolerance) |
| Plans | `PlanSpec(code, limits, prices, sort)` (`.limit(dimension)`, `.price(currency, interval)`), `plan_catalogue(plans)`, `normalize_plan(code)`, `check_limit(plan, dimension, used, *, adding=1)` → `PlanLimitError`, `dimensions_over_limit(plan, usage)`; `BillingCurrency` (`CHF`, `EUR`), `BillingInterval` (`month`, `year`), `CURRENCY_EXPONENTS`, `minor_to_decimal(amount, currency)`; the types `PlanCode`, `Currency`, `Interval`, `MinorUnits` |
| Standing | `SubscriptionStatus` (`trialing`, `active`, `past_due`, `canceled`, `expired`, `comped`), `SubscriptionSource` (`trial`, `provider`, `manual`, `beta`), the `SubscriptionRow` protocol; `in_good_standing(row, now, *, retry_grace=None, launch=None)`, `grant_holds(row, now, *, launch=None)`, `effective_comped_until(row, launch)`; `trial_ends_at(now)` (`TRIAL_LENGTH` 30 days), `beta_comped_until(launch)` (`BETA_FREE_MONTHS` 12), `is_beta(invitation_created_at, launch)` |
| The gate | `billing_write_allowed(method, path, *, standing, allow=frozenset())`, `refuse_billing_read_only(in_good_standing, what)` |
| Webhooks | `verify_webhook_signature(provider, raw_body, headers, secret)`, `verify_paddle_signature`, `PADDLE_SIGNATURE_TOLERANCE` 5 s; `EventKind`, `NormalisedEvent` (`.payer_ref`, `.app`, `.buyer`), `parse_webhook_event(provider, raw_body, *, app=None)`, `map_paddle_event`, `PoisonEventError`, `checkout_custom_data(payer_ref, *, app=None, buyer=None)`, `PAYER_REF_KEY`, `APP_KEY`, `BUYER_KEY` (kastlan's buying admin); the `EventStore` port and `DuplicateEventError`, `dispatch(event, store, apply, *, load, plan_for_price, now=None, launch=None)` → `DispatchOutcome`, `row_changes` (`provider_price_id` from every snapshot, a grant's too), `webhook_answer(result)` → `WebhookAnswer(status_code, log)` |
| The provider | the `BillingProviderClient` port (`checkout_url` with `customer_email`, `portal_url` with `PortalTarget` `overview` / `cancel` / `payment_method`, `cancel`, `remove_scheduled_cancel`, `preview_plan_change` / `change_plan` → `ProviderSwitchPreview`, `customer_for(email)`), `billing_provider_client(settings, *, client=None)` → `PaddleClient` or `NoProviderClient` (503); `sold_plan(catalogue, request, *, sold=None)` (422 `billing_plan_not_sold`), `require_new_checkout(row, now)` (409 `billing_already_subscribed`), `require_plan_switch(row, now)` (409 `billing_not_subscribed`), `switch_price(catalogue, row, request, settings, *, sold=None)` (422 `billing_plan_not_sold`, 409 `billing_plan_unchanged`, 503 without a known price on the row); `cancel_for_deletion(row, client)` → `CancelOutcome`, `resume_after_withdrawal(row, client, now=None)` → `ResumeOutcome`; (0.14) the portal for the buyer only, `PortalAccess` (`open` / `buyer_only`), `portal_access(row, *, viewer_is_buyer=None)`, `require_portal_access(row, *, viewer_ref)` (403 `billing_portal_buyer_only` when the row's `provider_payer_user_id` is set and isn't the viewer; a no-op without one), and the in-app cancel and its undoing, `async cancel_at_period_end(row, client)` and `async resume_scheduled_cancel(row, client)` (409 `billing_not_at_provider` without a subscription, a no-op when already cancelled / not cancelled, 502 / 503 as mapped; for `POST /billing/cancel` and `POST /billing/resume`, 204); `CHECKOUT_RETURN_PARAM`, `CHECKOUT_RETURN_VALUE`, `checkout_return_url(app_base_url, path)` |
| Paddle (the `billing` extra) | `PaddleClient(api_key, *, environment, app=None, checkout_page_url=None, hosted_checkout_url=None, timeout=15, client=None)`, `PaddleError` (`.status`, `.paddle_code`, `.paddle_detail`, `.request_id`; 502, or 503 for a 401/403 and for a 4xx in `PADDLE_CONFIGURATION_CODES` (0.13)), `paddle_environment_of(api_key)`, `paddle_locale(kit_locale)` (ui-kit's `paddleLocale`: `de-CH` → `de`, `zh` → `zh-Hans`, `hu` → `en`; a hosted checkout's `locale`), `PADDLE_API_BASES`, `PADDLE_API_VERSION`, `PADDLE_TIMEOUT_SECONDS` |
| Notices | `billing_notice_due(row, now, *, launch, sent, ahead=NOTICE_AHEAD, late_limit=NOTICE_LATE_LIMIT)` → `BillingNotice(kind, ends_at, days_left)` (`.key`, the marker), `BillingNoticeKind` (`trial_ending`, `trial_ended`, `grant_ending`, `grant_ended`), `NOTICE_STATUSES`; over the app's candidates, `billing_notices_owed(candidates, now, *, settings)` → `OwedNotice(payer, kind, ends_at, days_left, row)` (the candidate's row, typed as the app's) from `NoticeCandidate(payer, row, sent, deactivated, deletion_requested)` |
| Schemas | `BillingStatus`, `BillingOverview` (`.from_row(…, price_ref=None)`, with `at_provider`, `paid: PaidPrice | None` and (0.13) `switching`, which `provider_subscription_runs(row, now)` computes: a plan pick goes to the switch while it is true; (0.14) `portal` and `buyer_name` from `.from_row(…, viewer_is_buyer=None, buyer_name=None)`), (0.14) `BillingStanding` (`.from_row(row, *, now, retry_grace=None, launch=None, viewer_is_buyer=None, buyer_name=None)`: `{status, in_good_standing, trial_ends_at, comped_until, portal, buyer_name}`, for a `GET /billing/status` that carries the standing), `PlanOut` (`.from_spec(plan)`) with `PlanPrices` / `PlanIntervalPrices`, `plans_out(catalogue)`, `CheckoutRequest`, `CheckoutAnswer`, `PortalRequest` (`target`), `PlanChangeRequest`, `PlanChangeResponse` (`.of(previous_plan, plan, usage, *, kept_beta=False, comped_until=None)`; `comped_until` required, may be `null`), `AdminPlan` (`.from_spec(plan)`) and `admin_plans_out(catalogue)` for `GET /admin/plans`, the payer's switch `PlanSwitchRequest` `{plan, interval}`, `ProviderSwitchPreview` `{currency, now_minor, next_minor, next_billed_at}`, `PlanSwitchPreview` (that plus `{plan, interval, over_limit, limits, usage}`, from `plan_switch_preview(answer, plan, usage, *, interval)`), `PaidPrice` `{plan, interval, currency}`, `SyncRefusal` |
| Refusals | `BillingErrorCode` (`billing_disabled` 404, `billing_read_only` 402, `billing_not_configured` 503, `invalid_signature` 400, `billing_provider_unavailable` 502, `billing_not_at_provider` 409, `billing_already_subscribed` 409, `billing_plan_not_sold` 422, `billing_not_subscribed` 409, `billing_plan_unchanged` 409, `billing_portal_buyer_only` 403), `BillingError(code, detail=None)`; `PlanLimitError` 402 `{detail, code: "plan_limit", dimension, plan, limit, used}` |
| Test helpers | `eifi1_server_kit.billing.testing`, in the wheel, not re-exported: `paddle_event(step, *, payer_ref, price_id, app=None, …)`, `PADDLE_STEPS` (with `plan_switched`), `PADDLE_STEP_PERIODS`, `sign_paddle`, `signed_paddle_event`, `post_signed` (localhost only), `FakeBillingProvider` (`.previews`, `.switches`, `.customers` beside the others), `PaddleApiFake` (the preview, the update, `GET` / `POST /customers`; `.customers`, `.preview`), `PADDLE_API_EXAMPLES` |

**The switch is off by default**, and switching on without the provider, the API key or the
webhook secret fails at start. While off, `GET /billing/status` answers `{billing_enabled:
false}` (to a demo user too) and nothing else of billing exists: every other route and the
webhook answer 404 `billing_disabled`, and everyone is in good standing:

```python
from eifi1_server_kit.billing import BillingSettings


class Settings(BaseSettings, DemoSettings, BillingSettings):
    model_config = SettingsConfigDict(env_prefix="KEKSDOSE_")
    billing_app: str | None = "keksdose"  # the app's tag: in code, not per deployment
    # KEKSDOSE_BILLING_PRICE_IDS='{"pro": {"CHF": {"year": "pri_01…"}, "EUR": {"year": "pri_01…"}}}'
    # KEKSDOSE_BILLING_CHECKOUT_PAGE_URL=https://pay.keksdose.app/
```

**Switching on with Paddle also needs the app's tag and an environment** that resolves
and agrees with the API key: `billing_environment` (`sandbox`, `live`), or — unset — the
key's prefix (`pdl_sdbx_apikey_`, `pdl_live_apikey_`; a key from before 2025-05-06 has
none and needs the setting). A sandbox key against the live API fails at start, not at
the first checkout, and the API's address is the kit's constant, never a setting.
`.env.example` lists `<APP>_BILLING_APP` (as "set in code"), `<APP>_BILLING_ENVIRONMENT`,
`<APP>_BILLING_CHECKOUT_PAGE_URL` and `<APP>_BILLING_HOSTED_CHECKOUT_URL` (kastlan's name).
The two URLs are `https://`, or `http://` on localhost.

**An empty billing variable is an unset one**: `KEKSDOSE_BILLING_LAUNCH_AT=` is no launch
date and `KEKSDOSE_BILLING_PRICE_IDS=` no price ids, so an `.env` template can list every
variable empty until billing goes on. The price ids skip pydantic-settings' own JSON
decoding (its `NoDecode`), which refuses an empty value, and the mixin decodes them; only
the mixin's fields are read this way, never the app's own.

**A test that monkeypatches `billing_price_ids` passes the parsed shape**: lowercase plan
codes, `CHF` / `EUR`, `month` / `year`, and a LIST of ids per combination, current first —
`monkeypatch.setattr(settings, "billing_price_ids", {"pro": {"CHF": {"year": ["pri_test"]}}})`.
The string → list step, the keys' normalisation and the one-id-one-combination check are
the field's validation, which runs when the settings are built or validated, never on
attribute assignment (`BillingSettings` doesn't set `validate_assignment`, pydantic's
default). A bare `"pri_test"` slips through and is read character by character:
`billing_price_id("pro", "CHF", "year")` answers `"p"`, and the webhook's `"pri_test"` finds
no plan. To keep the environment's shape, validate it first:
`BillingSettings(billing_price_ids={"pro": {"CHF": {"year": "pri_test"}}}).billing_price_ids`.

**The catalogue lives in code**; the provider's price ids live in the settings, the names
in the app's i18n. A limit gates creation only — a downgrade never deletes or hides
anything — and comes after the read-only gate, so a lapsed payer creating gets
`billing_read_only`, never `plan_limit`:

```python
PLANS = plan_catalogue(
    [
        PlanSpec(code="free", limits={"budgets": 1}),
        PlanSpec(code="pro", limits={"budgets": 5}, prices={("CHF", "year"): 3000, ("EUR", "year"): 3000}, sort=1),
    ]
)

refuse_billing_read_only(settings.billing_standing(owner_row, now), "a new budget")  # 402 billing_read_only
check_limit(PLANS[normalize_plan(owner_row.plan_code)], "budgets", owned_budgets)  # 402 plan_limit
```

**`GET /billing/plans`** answers `plans_out(PLANS)`: a `PlanOut` per plan, `{code, prices,
limits, sort}` in `sort` order, with the prices nested currency → interval → gross minor
units — ui-kit's `PlanPrices`, so `BillingPlan.prices` takes them as they are
(`{"CHF": {"month": 7900, "year": 79000}}`). The kit's `PlanPrices` and
`PlanIntervalPrices` name every key, so openapi-typescript generates `{CHF?: {month?:
number; year?: number}; EUR?: …}` — ui-kit's type, no cast. A combination the plan doesn't
sell is left out, never `0`, and unlimited is `null`. The names and feature lines are the page's, from
the app's i18n by `code`. **`GET /admin/plans`** (admins only, whatever the switch says)
answers `admin_plans_out(PLANS)`: an `AdminPlan` `{code, limits, sort}` per plan, the
ones not sold any more included and no prices — the operator's plan picker and the
roster's plan filter.

**Whose standing**: the payer's, not the caller's — keksdose's budget owner, Kurvenschmiede's
row owner (the creator's for a create), kastlan's acting company. No row means always in
good standing (demo users, ownerless items) — so with RLS on the subscription table, read
the payer's row with the bypass, or a guest reads it back as nothing and the gate fails
open; where a row must exist, a missing one is an error. The gate is the app's choice of two equal
shapes: `billing_write_allowed` at the auth dependency, after the demo's 403, with an
allow-list in the demo's syntax (billing, the account's settings, signing out, feedback,
removing access, leaving, admin routes, receiving sync); or `refuse_billing_read_only` at
the app's own write choke points. Sync stays on the list and refuses changes one by one, in
a `SyncRefusal` beside the updates. Scheduled jobs skip a lapsed payer's data themselves.

**The row's dates**: a new payer starts `trialing` until `trial_ends_at(now)` (a pure guest's
row waits with it empty until their first owned item); a beta payer — existing at launch,
or invited before it (`is_beta`) — is `comped` until `beta_comped_until(launch)`; an
operator's grant is `comped`, `manual`, with or without an end (`AdminAction.PLAN`,
`acknowledge`; `PlanChangeRequest` / `PlanChangeResponse`) — except that a running beta
grant given no new end keeps its beta: only the plan moves, or a pre-launch move would be
free for good (keksdose's `kept_beta`). A beta row written before the
launch date is known (the beta migration, a registration before launch) stores no
`comped_until`, and the kit reads it as `beta_comped_until(settings.billing_launch_at)` at
read time, so a moved launch date needs no data change: `effective_comped_until(row,
launch)` for a banner's "free until …", and pass `launch=settings.billing_launch_at` to
`in_good_standing`, `grant_holds`, `dispatch` and `BillingOverview.from_row`
(`settings.billing_standing` passes it itself). Without a launch date such a row has no
end — and switching billing on does not require one.

**The webhook**, one per provider, `POST /webhooks/<provider>`, in one transaction:

```python
@router.post("/webhooks/paddle")
async def paddle_webhook(request: Request, session=Depends(system_session)) -> Response:
    settings.require_billing_enabled()  # 404
    raw = await request.body()
    settings.verify_billing_webhook("paddle", raw, request.headers)  # 400; the secret AND the tolerance
    try:
        event = parse_webhook_event("paddle", raw, app=settings.billing_app)  # None: not used, or not ours
        result = (
            None
            if event is None
            else await dispatch(
                event,
                EventTable(session),
                apply,
                load=find_payer_row,
                plan_for_price=settings.billing_plan_for_price,
                launch=settings.billing_launch_at,
            )
        )
        await session.commit()
    except Exception as exc:
        await session.rollback()
        result = exc
    answer = webhook_answer(result)
    if answer.log:
        logger.warning("billing webhook %s: %r", answer.status_code, result)  # never the body
    return Response(status_code=answer.status_code)
```

The signature follows Paddle's docs: `Paddle-Signature: ts=…;h1=…` (hex HMAC-SHA256 of
`ts:raw_body`, any `h1` during a secret rotation, and Paddle's five-second tolerance on `ts`
unless `billing_signature_tolerance` widens it — a scale-to-zero host's cold start can eat
five seconds; keksdose runs 60). The checkout carries
`checkout_custom_data(payer_ref)`, which Paddle sends back with every subscription
event, so `load` finds the row by `event.payer_ref`, else by the subscription id — never
by the customer id (0.12): one Paddle customer per e-mail address serves every app and
every company a person pays for. `dispatch`
skips a duplicate — one `seen` finds, or one whose insert hits the unique key, which the
store's `record` reports by raising `DuplicateEventError` (flush the insert there and undo
it: a savepoint where the driver nests them, else a rollback, which also works on SQLite in
tests); skips a snapshot older than `updated_from_event_at` (Paddle doesn't
guarantee the order); skips a replaced subscription's late end; leaves a running grant's
status, source and plan alone (writing only the link and dates — the provider's paid period
counts once the grant ends); and otherwise hands `apply(event, row, changes)` the columns
to write. Unknown and duplicate events answer 200, poison 200 and a log line, a price the
settings don't know 503, anything else 500, so the provider retries. The event table sits
outside tenant RLS: a webhook writes rows for any payer.

**One Paddle account, three apps** (decision 18): Paddle's notification destinations can't
filter by product or custom data, so every app's webhook receives every app's events.
Every checkout carries `{"payer_ref": …, "app": <billing_app>}` (the kit's client adds the
tag itself), and `parse_webhook_event(…, app=settings.billing_app)` answers `None` — 200,
never recorded or dispatched — for another app's event and, once `app` is given, for an
untagged one (logged at WARNING): it is never matched by the provider's customer id, since
one person may be one Paddle customer across the apps and `user:42` repeats between
keksdose and Kurvenschmiede.

**The provider** is one client behind one port, built from the settings, behind a
**module-level seam** — a deletion's cancellation runs in the service layer, where a
FastAPI override can't reach — which the tests replace with `FakeBillingProvider`:

```python
def billing_client() -> BillingProviderClient:  # the app's seam
    return billing_provider_client(get_settings(), client=shared_http_client)


@router.post("/billing/checkout", response_model=CheckoutAnswer)
async def checkout(body: CheckoutRequest, payer: Payer = Depends(current_payer)) -> CheckoutAnswer:
    settings.require_billing_enabled()  # 404
    sold_plan(PLANS, body, sold=SOLD)  # 422 billing_plan_not_sold
    row = await row_of(payer)
    require_new_checkout(row, now())  # 409 billing_already_subscribed: change plans by the switch
    url = await billing_client().checkout_url(
        price_id=settings.billing_price_id(body.plan, body.currency, body.interval),  # 503
        custom_data=checkout_custom_data(payer_ref(payer), app=settings.billing_app),
        customer_id=row.provider_customer_id,
        customer_email=payer.sign_in_email,  # no customer yet: the shared one, found or created
    )  # 502 billing_provider_unavailable
    return CheckoutAnswer(url=url)


@router.post("/billing/portal", response_model=CheckoutAnswer)
async def portal(body: PortalRequest | None = None, viewer: User = Depends(current_user)) -> CheckoutAnswer:
    settings.require_billing_enabled()
    row = await row_of(payer_of(viewer))
    require_portal_access(row, viewer_ref=str(viewer.id))  # 403 billing_portal_buyer_only; no buyer stored: a no-op
    return CheckoutAnswer(
        url=await billing_client().portal_url(
            customer_id=row.provider_customer_id,  # None: 409 billing_not_at_provider
            subscription_id=row.provider_subscription_id,
            target=(body or PortalRequest()).target,  # overview, cancel, payment_method
        )
    )


@router.post("/billing/cancel", status_code=204)  # optional for a person-payer app
async def cancel(payer: Payer = Depends(current_payer)) -> None:
    settings.require_billing_enabled()
    await cancel_at_period_end(await row_of(payer), billing_client())  # 409 billing_not_at_provider, 502, 503


@router.post("/billing/resume", status_code=204)  # "Keep subscription"
async def resume(payer: Payer = Depends(current_payer)) -> None:
    settings.require_billing_enabled()
    await resume_scheduled_cancel(await row_of(payer), billing_client())
```

**The portal for the buyer only, and the in-app cancel** (0.14, contract §16): where the
row stores a buyer (kastlan's `provider_payer_user_id`), every portal target opens for
that user only, since each reaches the overview of all the buyer's subscriptions. The
overview's `portal` says `buyer_only` to anyone else, with the buyer's name (`buyer_name`,
`None` once the buyer is gone or has left). Another admin cancels in the app, and any admin
keeps the subscription again. Both routes are for every admin who may read the overview,
the buyer included. They take no write lock (a read-only payer may always cancel: on the
gate's allow-list beside `/billing/portal`) and sit behind the app's demo guard. The row
follows Paddle's `subscription.updated`.

The checkout opens on the kit's pay page on the app's pay host
(`billing_checkout_page_url`, `https://pay.<app domain>/`, sent as the transaction's
`checkout.url`), or on a Paddle hosted checkout (`billing_hosted_checkout_url`: every
sandbox, live only with Paddle's approval). No success URL is ever on the request; the way
back is `?checkout=done` on the subscription page (`checkout_return_url(app_base_url,
path)`), the pay page's `successUrl` or the hosted checkout's redirect. The overview's
`at_provider` says whether a provider customer exists: without one the page shows a
caption in place of "Payment and invoices" and "Cancel", and never asks for the portal.
Paddle failing is 502 `billing_provider_unavailable` ("try again"); a 401/403 — a wrong
key, or one without transaction, customer-portal-session and subscription write or (0.12)
customer read and write — 503
`billing_not_configured`; so is a 4xx whose code is in `PADDLE_CONFIGURATION_CODES` (0.13: a setup
refusal, such as `transaction_checkout_url_domain_is_not_approved`, not an outage). Each failure is logged once with the method, path, status,
Paddle's code and request id, never the body or the key; nothing is retried, since a
transaction is not idempotent.

**The plan switch** (0.12, contract §15.2.10) replaces the portal for plan changes:
`POST /billing/plan/preview` and `POST /billing/plan`, both `{plan, interval}` →
`PlanSwitchPreview`, for whoever may check out, behind the app's demo guard and the
billing switch. `require_plan_switch(row, now)` (409 `billing_not_subscribed`, the inverse
of the checkout's rule), `switch_price(PLANS, row, body, settings, sold=SOLD)` — the price
in the currency the row pays, from its `provider_price_id` — then
`billing_client().preview_plan_change(…)` or `.change_plan(…)` (Paddle's `PATCH
/subscriptions/{id}/preview` and `PATCH /subscriptions/{id}`, prorated immediately both ways,
a declined upgrade changing nothing), and `plan_switch_preview(answer, PLANS[body.plan],
usage, interval=body.interval)`. The row follows through `subscription.updated`. **The
row keeps the price it pays** — `provider_price_id`, a new column every app adds
(`VARCHAR(200) NULL`, breaking) — and `BillingOverview.from_row(…,
price_ref=settings.billing_price_ref)` says it as `paid`. **The shared customer**: the
checkout passes the payer's sign-in e-mail, and without a `provider_customer_id` the client
finds (`GET /customers?email=`) or creates the one Paddle customer for that address; the
row's id is still written only by the webhook.

**A second checkout while subscribed** is refused, 409 `billing_already_subscribed` —
including a payer who bought while a grant held, whose row keeps `comped` but carries the
provider's link and a period still running; one set to cancel at its period's end doesn't
block. **At a deletion request** `cancel_for_deletion(row, billing_client())` cancels at
the period's end (a paused subscription — `expired` — at once) and never raises: `None`
(nothing to cancel), `"cancelled"`, or `"failed"` with an ERROR "cancel it by hand"; put
the outcome in the request's audit detail. **At a reactivation**, only where that detail
says `"cancelled"`, `resume_after_withdrawal(row, billing_client())` removes the scheduled
cancellation (Paddle's `PATCH /subscriptions/{id} {"scheduled_change": null}`) — whatever
the row's `cancel_at_period_end` says, which only Paddle's webhook sets (not yet arrived,
or refused while billing is off); a subscription cancelled at once, past its period, or
one Paddle answers has ended isn't resumed (`None`) — the payer subscribes again.

**Trial and grant end notices** (§12.22) are each app's daily job; the kit decides only
which payer is owed which notice. `billing_notice_due(row, now, launch=…, sent=…)`
answers `BillingNotice(kind, ends_at, days_left)` — `…_ending` from 7 days before the end,
`…_ended` from the end until 3 days after (a missed `…_ending` is skipped) — for the
cardless trial and for a grant (a beta row's end is the launch plus 12 months; no notice
while a paid period runs past the grant), or `None`, also when `sent` is the notice's
`key`. The job: nothing while billing is off; rows with `status IN NOTICE_STATUSES`, read
with the RLS bypass; no deactivated account and none with a deletion request; the app's
own mail per kind and locale; then `row.billing_notice_sent = notice.key`
(`VARCHAR(64) NULL`) once `send` returned True, committed per row.
`billing_notices_owed(candidates, now, settings=settings)` is the same decision over
`NoticeCandidate`s, the switch and the skipped accounts included; each `OwedNotice` hands
the candidate's row back for the marker (`owed.row.billing_notice_sent = owed.key`). The trigger — a token
in `X-Jobs-Token`, never the query string — is the app's; the kit has no helper for it.

**`eifi1_server_kit.billing.testing`** ships in the wheel for the apps' tests and local
CLIs (stdlib only; the API fake imports httpx when used) and replaces each app's fixture
builder and signer: `signed_paddle_event("checkout", secret=…, payer_ref=…, price_id=…,
app=…)` gives the raw body and its `Paddle-Signature`, for every step of a subscription's
life including the scheduled cancellation; `post_signed(url, raw, headers)` posts it to
localhost only; `FakeBillingProvider` records the port's calls (and fails on demand), and
`PaddleApiFake` is Paddle's API as an `httpx.MockTransport` answering Paddle's documented
examples.

### `eifi1_server_kit.billing` — layer 2: the routes, the tables and the notice job

The three apps' billing layer 2, lifted (0.34, Marcel 2026-12-01, round C of the kit
inventory): the same seven `/billing` routes in keksdose, Kurvenschmiede and kastlan, over
different table names, plus kastlan's in-app cancel and resume, the webhook, the operator's
plans and the trial and grant end notices' job. **Opt-in**: layer 1 is unchanged, and an app
that mounts none of these routers keeps its own. `billing.ports` and `billing.service` need
no FastAPI or SQLAlchemy; the routes are `billing.router` (the `fastapi` extra), the tables
`billing.sql` (the `sql` extra), the in-memory stores and the ports' contract suites
`billing.testing`.

**Mounting it** (keksdose's shape; every name is the app's own dependency):

```python
from eifi1_server_kit.app_routes import mount
from eifi1_server_kit.billing.ports import BillingHooks, BillingPayer
from eifi1_server_kit.billing.router import BillingDeps, billing_admin_router, billing_router, billing_webhook_router
from eifi1_server_kit.billing.sql import SqlBillingEventStore, SqlSubscriptionStore


async def billing_payer(user: User = Depends(get_current_user)) -> BillingPayer:
    # whoever is no payer is refused here, with the app's own answer (a reviewer's 404)
    return BillingPayer(payer_id=user.id, user_id=user.id, email=user.email, locale=user.locale, account=user)


async def billing_hooks(session: AsyncSession = Depends(db_session)) -> BillingHooks:
    return BillingHooks(usage=lambda payer_id: billing_service.usage(session, payer_id))


async def subscriptions(session: AsyncSession = Depends(db_session)) -> SqlSubscriptionStore[Subscription]:
    return SqlSubscriptionStore(session, Subscription)


async def billing_events(session: AsyncSession = Depends(db_session)) -> SqlBillingEventStore[BillingEvent]:
    return SqlBillingEventStore(session, BillingEvent)  # the same session: one transaction


deps = BillingDeps(
    settings=get_settings,
    viewer=get_current_user,  # GET /billing/status: everyone signed in
    payer=billing_payer,
    subscriptions=subscriptions,
    events=billing_events,
    client=lambda: billing_client(),  # the module-level seam, looked up per call (§14.8)
    catalogue=PLANS,
    sold=SOLD,
    hooks=billing_hooks,
    demo_guard=not_in_the_demo,
    admin=require_role(UserRole.ADMIN),
    plan_target=plan_target,  # (user_id) -> PlanTarget(payer_id, email, answer={"user_id": …})
)
mount(app, billing_router(deps), prefix="/api/v1")
mount(app, billing_webhook_router(deps), prefix="/api/v1")
mount(app, billing_admin_router(deps), prefix="/api/v1")
install_contract_error_handlers(app)
```

| Route | Answer | Codes | Who |
|---|---|---|---|
| `GET /billing/status` | `BillingStatus` `{billing_enabled}`; with `deps.standing`, `BillingStatusWithStanding` `{billing_enabled, standing}` (`BillingStanding`, `null` while off, for a demo, without a row) | — | `viewer` (signed in), billing on or off, a demo too |
| `GET /billing/overview` | `BillingOverview` | 503 `billing_not_configured` (no row, or a plan the catalogue lost) | `payer` |
| `GET /billing/plans` | `list[PlanOut]`, the plans on sale (`sold`); with `mark_current_plan`, `list[PayerPlanOut]` (`current`) | — | `payer` |
| `POST /billing/checkout {plan, interval, currency}` | `CheckoutAnswer` `{url}` | 422 `billing_plan_not_sold`, 503, 409 `billing_already_subscribed`, 503 (price id), 502 | `payer` |
| `POST /billing/plan/preview {plan, interval}` | `PlanSwitchPreview` | 503, 409 `billing_not_subscribed`, 422, 409 `billing_plan_unchanged`, 503, 502 | `payer` |
| `POST /billing/plan {plan, interval}` | `PlanSwitchPreview` | as the preview | `payer` |
| `POST /billing/portal {target?}` | `CheckoutAnswer` | 503, 403 `billing_portal_buyer_only`, 409 `billing_not_at_provider`, 502 | `payer` |
| `POST /billing/cancel`, `POST /billing/resume` (`in_app_cancel`) | 204 | 503, 409 `billing_not_at_provider`, 502 | `payer` |
| `POST /webhooks/{provider}` | 200 / 400 / 503 / 500, no body | 404 `billing_disabled` (off, or another provider) | the provider's signature |
| `GET /admin/plans` | `list[AdminPlan]` | — | `admin`, whatever the switch |
| `POST /admin/users/{user_id}/plan {plan, comped_until?, acknowledged}` (`plan_path`) | `PlanChangeResponse` or `plan_change_model` | 409 `confirmation_required`, 422 `billing_plan_not_sold` | `admin`; `plan_target` |

Every `/billing` route but the status refuses in one order: the app's `demo_guard("billing")`
(403 `demo_refused`), its `payer` dependency (its own refusals), the switch (404
`billing_disabled`, before the body — kastlan's sweep sends none), the body (422), then the
service's codes in the order above. **A payer without a row is 503 `billing_not_configured`**
(kastlan's rule: every payer gets its row where it is created, §12.12). The overview's
currency is the subscription's, else the `currency` hook's, else `default_currency` (CHF).
The webhook records and applies in one transaction (`BillingEventStore.commit`, `rollback`)
and logs the case, never the body. The endpoints keep the apps' names (`billing_status` …
`billing_webhook`, `list_plans`, `change_plan`), so the operation ids stay.

**What differed, and what the kit answers**:

| Where | keksdose | Kurvenschmiede | kastlan | The kit |
|---|---|---|---|---|
| Who | the user (not a demo) | `MEMBER`/`ADMIN` (a reviewer: 404) | a company admin (else 403) | the app's `payer` dependency |
| No row | overview 404, checkout goes on, switch 409, portal 409 | 404 everywhere | 503 everywhere | 503 `billing_not_configured` |
| The switch vs the demo | demo 403 first | demo 403 first | 404 first | demo 403 first, then the payer, then 404 |
| The switch vs the body | 422 first | 422 first | 404 first | 404 first |
| `GET /billing/plans` | the `SOLD` plans | every plan, any signed-in user | every plan with `current` | `sold`; `mark_current_plan` |
| Currency | CHF | by locale | CHF | the subscription's, then the hook, then CHF |
| Checkout locale | `language_of` | the user's | none | `BillingPayer.locale` (the client maps it) |
| The status | `{billing_enabled}` | `{billing_enabled}` | `+ standing` | `standing` opt-in |
| Cancel, resume | — | — | 204 | `in_app_cancel` |
| Webhook: bad signature | coded 400 | 400, logged | coded 400 | 400, logged, no body |
| Webhook: another provider | coded 404 | 404 without a code | coded 404 | coded 404 |
| Webhook: a reference with no row | the subscription id | the subscription id | none | the subscription id |
| Plan change: unknown plan | 422 (text) | a `ValueError` | 422 | 422 `billing_plan_not_sold` |

**The tables** (`billing.sql`) are column mixins, since the names are each app's:
`SubscriptionColumns` (keksdose's columns: `plan_code String(32)`, `status`, `source` and
`provider String(20)`, the dates `timestamptz`, the provider's ids `String(200)` with the
customer and the subscription indexed, `billing_notice_sent String(64)`, `created_at`,
`updated_at`), `UserPayerColumn` (`user_id`, unique, `CASCADE` to `__accounts_table__`),
`BuyerColumn` (kastlan's `provider_payer_user_id`), `BillingEventColumns` (unique
`(provider, event_id)` as `uq_<table>_provider_event`). The stores: `SqlSubscriptionStore(session,
model, payer="user_id")` (kastlan `payer="company_id"`), `SqlBillingEventStore(session, model)`
(a raced duplicate rolls the session back and is `DuplicateEventError`), and
`SqlBillingNoticeStore(session, model)` (the claim is `SELECT … FOR UPDATE SKIP LOCKED`).

**The service** (`billing.service`) is the same flow without FastAPI, for an app's CLI or its
own route: `BillingService(settings=, subscriptions=, client=, catalogue=, sold=, hooks=,
payer_prefix="user", record_buyer=False, default_currency=CHF)` with `status()`,
`standing(payer)`, `overview(payer)`, `plans()`, `payer_plans(payer)`, `checkout`,
`preview_switch`, `switch`, `portal`, `cancel`, `resume`, `receive(event, events)` and
`grant_plan(payer_id, plan, *, comped_until)` → `PlanGrant` (`before`, `after` as `PlanState`,
`kept_beta`, `usage`, `.changed`, `.detail()` — the audit's `{from, to, comped_until, counts,
kept_beta}`); `billing_writes(prefix, *, in_app_cancel=False)` for the read-only gate's
allow-list.

**The notice job**: `send_billing_notices(store, payer_of, send, *, settings, now=None)` →
`NoticeRun(owed, sent)` — nothing while off; each row asked `billing_notice_due` first, then
`payer_of(row)` (the app's: `NoticePayer(payer, deactivated, deletion_requested)` or `None`);
per owed notice the claim, the app's `send(owed)` (its words, the day in the reader's zone),
the marker only when it went out, and a commit per row:

```python
run = await send_billing_notices(
    SqlBillingNoticeStore(session, Subscription), payer_of, send_notice, settings=get_settings()
)
```

**Tests**: `billing.testing` adds `MemorySubscriptionStore` (`.put(payer_id, **columns)`),
`MemoryBillingEventStore`, `MemoryNoticeStore` (`.held`), and the contract suites
`check_subscription_store`, `check_billing_event_store`, `check_notice_store`, which an app
runs against its own stores on its test database.

### `eifi1_server_kit.jobs`

The scheduler's token routes (billing contract §14.7): a daily job is `POST /api/v1/ops/…`,
called by a Cloud Scheduler HTTP job with no account behind it, so the caller proves it is
the job with `X-Jobs-Token` (`JOBS_TOKEN_HEADER`) — a header, never a query parameter,
which Cloud Run's request log records. `JobsSettings`, a mixin like `DemoSettings`, holds
`jobs_token` (`SecretStr | None`, `<APP>_JOBS_TOKEN`). `require_jobs_token(token)` is the
FastAPI dependency, reading the setting through `token` at every call;
`check_jobs_token(presented, expected)` is its check, in constant time on bytes. Missing,
wrong, or no token set: `JobsTokenError` (401, one answer for the three; the last logged at
WARNING). Lifted from kastlan's and Kurvenschmiede's `ops_router.py`.

```python
from eifi1_server_kit.jobs import require_jobs_token

router = APIRouter(prefix="/ops", dependencies=[Depends(require_jobs_token(lambda: get_settings().jobs_token))])
```

**The registry and its one route** (0.34, round B of the kit inventory). kastlan
(`infrastructure/jobs.py`'s `JOBS`, `POST /ops/jobs/{name}`) and keksdose (`keksdose.jobs.JOBS`,
the admin's `POST /admin/jobs/{job_id}/run`) each kept one name → job table and ran it by name;
Kurvenschmiede wrote a route per job. `JobRegistry(*jobs)` is the table, `jobs.router.jobs_router`
(the `fastapi` extra) the route:

```python
from eifi1_server_kit.jobs import Job, JobRegistry, JobResult, require_jobs_token
from eifi1_server_kit.jobs.router import jobs_router

JOBS = JobRegistry(
    Job("billing-notices", billing_notices, "The trial and grant end notices", "0 6 * * *"),
    Job("legal-change-mails", legal_change_mails, "The legal-change notice", "0 7 * * *"),
)
mount(app, jobs_router(JOBS, guards=(require_jobs_token(lambda: get_settings().jobs_token),)), prefix="/api/v1")
```

| Name | What |
|---|---|
| `Job(name, run, description="", schedule=None)` | `name` matches `JOB_NAME_PATTERN` (`^[a-z][a-z0-9_-]{0,63}$`: `legal-change-mails`, `fx_refresh`); `run` a coroutine function of no arguments that opens its own session, is idempotent, and answers a count, a `JobResult(done, complete=True)` (`complete=False`: a batch left work, call again) or `None`; `schedule` the deploy's crontab line, read by nothing in the kit (an app's local scheduler and its test against the deploy files) |
| `JobRegistry` | `iter`, `len`, `in`, `JOBS[name]`, `names` in order; a name twice is a `ValueError`. `await run(name)` → `JobOutcome {job, done, complete}`, logged with its counts: `JobError` `job_unknown` (404) for a name nobody registered, `job_running` (409) while it runs in this process already (keksdose's two sweeps raced for the same rows); the run is shielded, so a caller that goes away does not cancel it; what it raises is raised. `running` names the running ones. `await run_logged(name)` never raises (a local scheduler's, an app start's: kastlan's `run_logged`) |
| `jobs_router(registry, *, guards, prefix="/ops", tags=("ops",))` | `POST /jobs/{name}` → `JobOutcome`, awaited to the end; a job's exception is the app's 500, so the scheduler retries. `registry` is the registry, or a typed dependency answering one (`def app_jobs(request: Request) -> JobRegistry`). **At least one guard** (`ValueError` without): `require_jobs_token(...)` for the scheduler, the app's admin dependency for a person's "run now" (`prefix="/admin"`) |

| App | Deletes | Calls instead |
|---|---|---|
| kastlan (after its pause) | `adapters/api/ops_router.py`, `infrastructure/jobs.run_logged`, the `JOBS` tuples | `JobRegistry` of its six jobs (each `partial(job, session_factory)`, built in `create_app`), `jobs_router(app_jobs, guards=(require_jobs_token(...),))`; `build_scheduler` reads `JOBS` and calls `run_logged` |
| keksdose | `admin_router.admin_run_job`'s registry lookup and `_RUNNING_JOBS` | `JobRegistry` over `keksdose.jobs.JOBS` (`job_registry.JOB_SPECS`' crontab as `schedule`), its "run now" a `jobs_router(..., guards=(require_admin,), prefix="/admin")` — or `JOBS.run` inside its own route, which keeps the 240-second wait and the `track_job` receipt |
| Kurvenschmiede | `adapters/api/ops_router.py`'s two routes and their answer models | `Job("billing-notices", …)` and `Job("legal-changes", …)` in a registry behind `jobs_router`; the two Cloud Scheduler jobs move to `/api/v1/ops/jobs/billing-notices` and `/api/v1/ops/jobs/legal-changes` (`deploy/gcp/README.md` §9) |

### `eifi1_server_kit.mail`

The **`mail` extra** (`httpx`) for `ResendClient` only; the rest needs nothing.

`MailText(subject, intro, body, cta, outro)` is one mail in one language — keep a table per
mail, keyed by full tags (`de-CH`, `en`) or bare languages (`de`, `en`). `pick(locale,
texts)` chooses the row: the exact tag, its language, then `de-CH` → `de` → `en`
(`FALLBACK_LOCALES`); a table with none of them is a `KeyError`. `pick_entry` also answers
the key it chose. `render_mail(user.locale, texts, link=…, name=…, hours=…)` picks the row
and renders it. It fills `{placeholders}` on the template only and lays the mail out with
`render_message`, which HTML-escapes every part, the subject included, so a name with
markup stays text. The link must be http(s) and is escaped in the `href` too. →
`MailMessage(subject, text, html)`. The plain text's link line is `{cta}: {link}`, with
the no-break space French sets before the colon (`Choisir\u00a0: …`) and, from 0.23, the
full-width colon Chinese sets with no space (`阅读新条款：https://…`); the unsubscribe
footer line is typeset the same way.

The HTML is a **whole document**: `<!doctype html><html lang="…"><head><meta
charset="utf-8"><title>{subject}</title></head><body>…</body></html>`. The `lang` is the
row's own language, so a German fallback says `de-CH`. Outlook junked a fully
authenticated Kurvenschmiede mail that was only a fragment.

`Mailer` is the protocol (`await mailer.send(to, message, kind="verification") -> bool`,
never raises). The `kind` is what the mail is for, in its log lines and Resend's
`Idempotency-Key`: a one-time link's `OneTimeTokenKind`, billing's `BillingNoticeKind`, or
`AccountNoticeKind` for the account notices with no token — `email_change_notice` (to
the old address, user-admin §6.2), `account_deletion` (the answer to a deletion
request, §6.4; kastlan said `deletion`, Kurvenschmiede `deletion_request`) and
`work_transferred_notice` (Kurvenschmiede: to an active former owner whose work an admin
handed on, notifications §9.3), `feedback_published` (0.11: once to an author of
reports the round-0.38 migration made public, feedback §9.12), `passkey_added_notice`
(0.21, keksdose's audit AU-1: to the account's address when a passkey is added — a way in
no session cut-off reaches) and `legal_change` (0.22: to every active account when the
terms or the privacy policy change, in the kit's words; `legal` below).
`ResendClient(api_key=, from_address=, timeout=10, client=None,
reply_to=None)` posts to Resend, retrying once only on a transport error, `429` or `5xx`,
under one `Idempotency-Key` — `MailMessage.idempotency_key` where the message has one,
else a random `{kind}-{uuid}` — and never logs the recipient: a refusal's line holds the
`kind`, the status and Resend's error `name` (`validation_error`), never Resend's body, whose
`message` can name the address (0.21; 0.20 logged its first 500 characters). A `409` (the key's first
request still running, or the key used with another body) is not sent and not retried.
**Set `reply_to`** from the
app's `*_EMAIL_REPLY_TO` setting, whose default is `support_address(from_address)`, i.e.
`support@<the sender's domain>`. Cloudflare Email Routing forwards `support@` on all three
domains, and nobody reads `noreply@`. `ConsoleMailer(level=logging.INFO)` is the transport of
an app without mail. **Since 0.30 it logs only the kind** (security): on a deploy without a
mail provider its lines reach the hosted log for 30 days, where a reset or verification link
is a credential and the address is the person's. A local setup that reads links from the log
passes `show_content=True` (e.g. `ConsoleMailer(show_content=settings.database_is_local)`),
which logs the recipient, subject, headers and text as before; the admin's shown-once link
on the console (auth §12.5 item 11) is in the answer, not the log, either way. kastlan passes
`logging.WARNING`.

**The admin's test mail** (0.15, admin §9.2): `test_mail_message(locale, *, app_name,
backend, sent_at)` → `HtmlMailMessage` in the admin's language (seven, through `pick_entry`'s
fallback), naming the app, the transport and the time in UTC — never the recipient, so
neither the mail nor the route's log line carries the address; `sent_at` must be aware.
`HtmlMailMessage` (0.16.0) is a `MailMessage` whose `html` is a `str`, so an app whose own
send takes `html: str` passes `message.html` as it is, no `or ""`.
`MAIL_TEST_KIND` (`mail_test`) is its `kind` and metric label, `MAIL_TEST_LIMIT` (3 per 10
minutes per account) the app's limiter's budget, `MailTestResult` `{sent, mail_backend}` the
answer. No router: each app's `POST /admin/mail/test` (kastlan `/platform/mail/test`) is a
few lines over its own transport. **Await the app's own send and return its bool — never an
after-commit hook**, which would answer before anything was sent:

```python
from eifi1_server_kit.mail import MAIL_TEST_KIND, MailTestResult, test_mail_message


@router.post("/admin/mail/test", response_model=MailTestResult, dependencies=[Depends(mail_test_limit)])
async def send_test_mail(admin: User = Depends(require_admin)) -> MailTestResult:
    backend = settings.mail_backend  # what GET /admin/users reports as mail_backend
    message = test_mail_message(admin.locale, app_name="Kurvenschmiede", backend=backend, sent_at=utc_now())
    sent = await mailer.send(admin.email, message, kind=MAIL_TEST_KIND)
    return MailTestResult(sent=sent, mail_backend=backend)
```

**The card reads `mail_backend` before `sent`**: a console transport answers `True`
although nothing left the server (`MAIL_BACKEND_CONSOLE`), so ui-kit's `MailTestCard` says
"nothing was sent" there whatever `sent` is. A provider's error stays in the server log,
never in the answer.

**A notification mail** (notifications §3.6) is sent under its type's id as `kind`
(`share_granted`) and carries RFC 8058's one-click unsubscribe. `MailUnsubscribe(label,
page, one_click)` is its way out: `label` the footer line in the recipient's language,
`page` the app's signed-out `/unsubscribe?token=…` page, `one_click` the `POST
/notifications/unsubscribe/{token}` URL — https, or `None` on a development server, which
then sends the footer line without the headers. Pass it as `render_mail(…,
unsubscribe=…)`: `render_message` adds the line after the footer, escaped and typeset like
the action line (`{label}: {page}` in the text half), and `MailMessage.headers` gets
`list_unsubscribe_headers(one_click)` — `List-Unsubscribe: <…>` and
`List-Unsubscribe-Post: List-Unsubscribe=One-Click`. `ResendClient` sends `headers` as
Resend's `headers` object, `ConsoleMailer` logs them, and kastlan's SMTP transport sets
them on its message. Account mail and billing's notices carry none. A notification mail a
job sends again carries `idempotency_key` (`MailMessage(…, idempotency_key=…)`, 1–256
printable ASCII characters, no space), the send's request header to Resend, which
`ConsoleMailer` ignores (`notifications`, "a failed send").

**The transport from the settings** (0.34, round B of the kit inventory). Every app chose its
transport from its settings in a function of its own — Kurvenschmiede's `mailer()` and
`active_backend()`, keksdose's `send_email` and `reported_backend`, kastlan's `account_mailer`,
Staunlabor's `mailer_for` — with the same rules. `MailSettings` is the four settings for the
app's `Settings` to inherit (`email_backend`, `resend_api_key` a `SecretStr`, `email_from`,
`email_reply_to`; `MailConfig` types an app's own settings with the same names, a plain `str`
key too), and `SettingsMailer` the one `Mailer` over them:

```python
class Settings(BaseSettings, MailSettings, JobsSettings):
    model_config = SettingsConfigDict(env_prefix="KURVENSCHMIEDE_")
    email_from: str = "Kurvenschmiede <noreply@kurvenschmiede.app>"


mailer = SettingsMailer(get_settings, show_content=get_settings().is_development)
deps = AuthDeps(..., mailer=mailer, mail_backend=mailer.backend_name)
```

| Rule | What |
|---|---|
| The backend | `mail_backend(name)`: `"resend"` only when named (any case), anything else `"console"` — so a typo never mints a third transport the admin's page would report |
| Resend | `ResendClient` with `email_from` and `reply_to_address(settings)` (`email_reply_to`, else `support@` on the sender's domain, else none); `client=` is handed on. No key or no sender: `UnsentMailer` — every mail `False`, one ERROR line naming its kind, never the address |
| The console | `ConsoleMailer` on `log=` at `console_level=` (WARNING), the kind only unless `show_content` (a laptop's). `refuse_console=True` (keksdose's production, where a console is a forgotten setting) fails every mail instead, and `backend_name` says `CONSOLE_REFUSED` (`"console_refused"`), so the account layer hands no minted link back |
| A demo | A `demo+…@demo.<domain>` address is skipped and answered `True` (landing-demo §6.4; `demo_domain=` narrows it to the app's, `skip_demo=False` turns it off) |
| The settings | `settings` or a function answering them (`get_settings`), read at every send; the transport built once per configuration (`transport()`), so a test that changes the backend is heard |

| App | Deletes | Calls instead |
|---|---|---|
| Kurvenschmiede | `infrastructure/email.py`'s `active_backend`, `reply_to`, `_Unconfigured`, `_transport`, `mailer()` and `send`'s demo skip | `MailSettings` in `Settings` (its four fields go), `SettingsMailer(get_settings, show_content=…, log=logger)`; `send_after_commit` stays (on `SettingsMailer.send`) |
| keksdose | `infrastructure/email.py`'s `active_backend`, `reported_backend`, `reply_to_address` and `send_email`'s backend choice | `SettingsMailer(get_settings, refuse_console=settings.metrics_environment == "prod")`, `backend_name` for `AuthDeps.mail_backend`; `KeksdoseMailer` keeps its metric around `transport()` |
| kastlan (after its pause) | `account_mailer`'s resend and console branches, `reply_address` | `SettingsMailer`, its `SmtpMailer` chosen before it for `email_backend="smtp"` (the one SMTP app) |
| Staunlabor | `accounts.mailer_for` | `SettingsMailer(lambda: MailSettings(email_backend=s.mail_backend, resend_api_key=s.resend_api_key, email_from=s.mail_from, email_reply_to=s.contact_email), show_content=not s.deployed)`, or its fields renamed to the kit's |

### `eifi1_server_kit.legal`

A change to the terms or the privacy policy (0.22; legal contract decision 10, keksdose's
legal audit). The terms' `changes` section promises to announce a material change **at
least 30 days ahead, by email and in the app, with the new text**, and no app could mail
every account. ui-kit draws the in-app notice; this module serves the list it reads and
sends the mail. Nothing here needs an extra.

**The record.** `LegalChange(page, announced=, effective=, href=None)`, one per change, in
the app's code beside the new text. `page` is `"terms"` or `"privacy"` (`LegalChangePage`;
the imprint owes no notice). `announced` is the day the release carrying the new text
ships, `effective` the day it applies. A change that takes effect fewer than `NOTICE_DAYS`
(30) days after it is announced **cannot be made**: `LegalNoticeError`, a `ValueError`, so
the app's own tests fail before a release does. Give a few days' margin (35): the mail must
go by `mail_by` (`effective` less 30 days), and a run that fails on a provider's outage
wants a day to be retried. `href` is where the new text can be read: a path in the app
(`/terms?version=2026-12-15`) or an http(s) URL, never another scheme, `//` or a space;
`None` when the page itself shows it. `key` (`terms:2026-12-15`) names the change in the
app's record.

**The in-app list**, `GET /api/v1/legal/changes` (`LEGAL_CHANGES_PATH`): a list of
`LegalChangeAnnouncement`, `{page, effective, href}`, exactly the shape ui-kit's notice
reads (`effective` as `"2026-12-15"`). `current_announcements(changes, today=…)` answers
every change from its `announced` day through its `effective` day, soonest first. Public,
no account: it names pages and dates. No router: like the admin's test mail route, it is
three lines over the app's own tuple, and `today` is the app's day in its zone:

```python
from eifi1_server_kit.legal import LEGAL_CHANGES_PATH, LegalChange, LegalChangeAnnouncement, current_announcements

LEGAL_CHANGES = (LegalChange("terms", announced=date(2026, 11, 10), effective=date(2026, 12, 15)),)


@router.get(LEGAL_CHANGES_PATH, response_model=list[LegalChangeAnnouncement])
def legal_changes() -> list[LegalChangeAnnouncement]:
    return current_announcements(LEGAL_CHANGES, today=local_today())
```

**The mail**, `legal_change_message(locale, change, *, app_name, app_base_url)` →
`HtmlMailMessage`: the kit's words, in the seven languages of the test mail (`de-CH`, `en`,
`es`, `fr`, `hu`, `it`, `zh`, through `pick_entry`'s fallback), laid out by
`render_message`. It names the page and the effective date, written out in the mail's
language ("15 December 2026", "15. Dezember 2026", "2026. december 15."), says that one may
object (by replying) or delete the account before that date and export until then (the
terms' wording; the terms' mail adds that an objection may end the account on that date),
and links the new text (`href`, or `app_base_url` + `/terms` or `/privacy`). Sent under
`AccountNoticeKind.LEGAL_CHANGE` (`legal_change`). **No `List-Unsubscribe` and no
unsubscribe line**: it is a notice the terms owe every account, not a mail anyone
subscribed to, so it follows the account-mail rule above. Objections arrive as replies, so
**set the transport's `reply_to`** (`support_address`).

**Every account, once**: `send_legal_change_mails(change, recipients, mailer, *, app_name,
app_base_url, today, already_sent, record_sent)` → `LegalChangeRun`.

- **The app picks the recipients**: `LegalChangeRecipient(user_id, email, locale)` for
  every active account with an address, never a deactivated, erased or demo one (as
  feedback §9.11 drops them). The address stays out of the `repr`.
- **The app keeps the record**: one row per (change, account), the change by `key`.
  `already_sent` holds the ids it has for this change (a set, or anything with `in`);
  those, and an id listed twice, are skipped, so a rerun never mails anyone twice.
  `record_sent(user_id)` is awaited right after each mail the transport took and before
  the next is sent: `INSERT … ON CONFLICT DO NOTHING` and commit, so a run that dies
  half-way loses no record; what it raises is raised. Keep the rows: they show the notice
  went out. Each send also carries the `Idempotency-Key`
  `legal_change:<host>:<page>:<effective>:<user_id>`, so a rerun within Resend's 24 hours
  whose record was lost sends nothing new; the host keeps two apps on one Resend team apart.
- **Throttled**: `pause` seconds between two mails (`LEGAL_CHANGE_PAUSE`, 0.5: Resend allows
  10 requests a second per team, shared with the app's own mails), at most `limit` mails per
  call (`LEGAL_CHANGE_BATCH`, 200, under three minutes; `None` for no limit), and a stop
  after `stop_after` failures in a row (`LEGAL_CHANGE_STOP_AFTER`, 5: the provider is down or
  the quota spent). Either stop leaves `run.complete` `False`: call it again.
- **The notice holds**: before `announced` or after `mail_by`, `LegalNoticeError` (409
  through `install_contract_error_handlers`) before anything is read or sent. Accounts not
  mailed by then need a new change with a later `effective`.
- **The answer**: `run.results`, a `LegalChangeResult(user_id, outcome)` per account read
  (`LegalChangeOutcome`: `sent`, `skipped`, `failed`), `run.sent` / `.skipped` / `.failed`,
  and `run.complete`. One log line names the change's key and the counts, never an address.

```python
from eifi1_server_kit.legal import LegalChangeRecipient, send_legal_change_mails


@router.post("/ops/jobs/legal-change", dependencies=[Depends(require_jobs_token(lambda: settings.jobs_token))])
async def mail_legal_change(session: Session = Depends(get_session)) -> dict[str, object]:
    change = LEGAL_CHANGES[-1]
    run = await send_legal_change_mails(
        change,
        [LegalChangeRecipient(u.id, u.email, u.locale) for u in active_accounts(session)],  # no demo, none erased
        mailer,
        app_name="Kurvenschmiede",
        app_base_url=settings.app_base_url,
        today=local_today(),
        already_sent=legal_change_sent_ids(session, change.key),
        record_sent=lambda user_id: record_legal_change_sent(session, change.key, user_id),
    )
    return {"sent": run.sent, "skipped": run.skipped, "failed": run.failed, "complete": run.complete}
```

### `eifi1_server_kit.legal` — layer 2: the record, the admin's send, the daily send

keksdose, Kurvenschmiede and kastlan each wrote the same `legal_change_mails` table, the same
recipients and the same record around `send_legal_change_mails`, and the same three-line
`GET /legal/changes` (0.34, round B of the kit inventory). `legal.service` (no FastAPI, no
SQLAlchemy), `legal.sql` (the `sql` extra), `legal.router` (the `fastapi` extra) and
`legal.testing`:

```python
from eifi1_server_kit.legal.router import LegalAdminDeps, legal_admin_router, legal_router
from eifi1_server_kit.legal.service import LegalChanges
from eifi1_server_kit.legal.sql import LegalChangeMailColumns, SqlLegalChangeMails


class LegalChangeMail(LegalChangeMailColumns, Base):
    __tablename__ = "legal_change_mails"


LEGAL = LegalChanges(
    lambda: LEGAL_CHANGES,  # read at every call, so a test's own record is heard
    mailer=mailer,  # SettingsMailer: its Reply-To reaches a person, as the mail asks for objections by reply
    app_name="Kurvenschmiede",
    app_base_url=lambda: get_settings().app_base_url,
    today=zurich_today,  # the app's own day; keksdose's through its dev clock
)


async def legal_store(session: RequestSession) -> SqlLegalChangeMails[LegalChangeMail]:
    return SqlLegalChangeMails(session, LegalChangeMail, accounts=User)


mount(app, legal_router(LEGAL), prefix="/api/v1")
mount(app, legal_admin_router(LegalAdminDeps(legal=LEGAL, store=legal_store, guards=(admin,))), prefix="/api/v1")


async def legal_change_mails() -> JobResult:  # the daily job, in the app's JobRegistry
    async with database.unit_of_work() as session:
        due = await LEGAL.send_due(SqlLegalChangeMails(session, LegalChangeMail, accounts=User))
    return JobResult(done=sum(run.sent for run in due), complete=all(run.complete for run in due))
```

| Part | What |
|---|---|
| The table (`legal.sql`) | `LegalChangeMailColumns`: `change_key` `VARCHAR(40)` and `user_id` (FK to `__accounts_table__`, ON DELETE CASCADE, indexed), `PRIMARY KEY (change_key, user_id)`, `sent_at` `UtcDateTime`, `default=utc_now` and no default in the database (0.34.1: the store writes it itself, and an app that decides every default in its model, as Kurvenschmiede's migration `0025` has it, needs no migration). Kurvenschmiede's table to the column (Alembic finds nothing to change, server defaults compared too); keksdose's key is `VARCHAR(32)` and kastlan's `user_id` has no index: each overrides the one attribute or lets its next migration align it. Their own `DEFAULT now()` may stay in the database: neither compares server defaults, and the kit never relies on it |
| The store (`legal.sql`) | `SqlLegalChangeMails(session, model, *, accounts)`: `recipients()` — `owed()`'s accounts by id: active, `email != ""`, and where the model has the columns never `is_demo`, no `deletion_requested_at` (a subclass narrows `owed()` for a system account); `sent_ids(key)`; `record_sent(key, user_id)` — `INSERT … ON CONFLICT DO NOTHING`, then **commit** (the send's rule: a run that dies keeps what it sent); `progress(key)` → `LegalChangeProgress(recipients, mailed)` in one statement (keksdose's) |
| The port (`legal.service`) | `LegalChangeMailStore`: those four; `LEGAL_CHANGE_KEY_WIDTH` (40) |
| The service (`legal.service`) | `LegalChanges(changes, *, mailer, app_name, app_base_url, today, limit=200, pause=0.5, sleep)`: `changes`/`app_base_url` values or functions; `announcements()`; `find(key)`; `await standing(store)` → `LegalChangeStanding` per change not yet in effect (its day included), soonest first, terms before privacy, with `send` (`send_state`: `open`, `not_yet`, `too_late`) and the progress; `await send(store, key)` → one batch, `LegalChangeSendResult {key, sent, skipped, failed, complete, stopped, recipients, mailed}` — `stopped` `done`, `partial` (a scattered failure), `batch` (call again), `failures` (in a row: calling at once fails the same); `await send_due(store)` → one batch of every change open today, a change outside its window or being sent passed over, `[]` on a day nothing is due |
| Refusals | `LegalChangeError` (`legal_change_unknown` 404, `legal_change_sending` 409 for a second batch of a change beside the first in one process), in `CONTRACT_ERRORS`; the notice's own refusal stays `LegalNoticeError` (409) |
| Routes (`legal.router`) | `legal_router(legal, *, tags=("legal",))`: `GET /legal/changes`, public. `legal_admin_router(LegalAdminDeps(legal=, store=, guards=), *, prefix="/admin/legal-changes", tags=("admin",))`: `GET ""` → `[LegalChangeStanding]`, `POST /send {key}` (`LegalChangeSendRequest`, 1–40 characters) → `LegalChangeSendResult`; refuses to be built without a guard |
| Testing (`legal.testing`) | `InMemoryLegalChangeMails(accounts, *, rows)` (`rows` a set of `(key, user_id)`, `commits` counted), `check_legal_change_mail_store(store, *, owed, not_owed=())`, the port's contract suite |

| App | Deletes | Calls instead |
|---|---|---|
| Kurvenschmiede | `domain/models/legal_change.py`'s columns; `legal_change_service`'s `today`, `announcements`, `recipients`, `mailed`, `_record`, `ChangeRun`, `send_due`; `legal_router.py`; `ops_router`'s `/legal-changes` and `LegalChangesRun` | `LegalChangeMailColumns`, `LegalChanges`, `legal_router(LEGAL)`, the job above in its registry (Cloud Scheduler's URL becomes `/api/v1/ops/jobs/legal-changes`); `LEGAL_CHANGES` stays its record |
| keksdose | `models/legal_change_mail.py`'s columns (its `change_key` `String(32)` override, or a migration to 40); `legal_change_service`'s `send_state`, `recipients`, `sent_ids`, `record_sent`, `Progress`, `progress`, `send_batch`; `legal_router.py`; `admin_router`'s two legal-change routes, `_SENDING_LEGAL_CHANGES`, `schemas/legal.py` | `LegalChanges(..., today=legal_today, mailer=KeksdoseMailer())`, `legal_router`, `legal_admin_router` behind `require_role(ADMIN)` — the card reads the same fields (`key`, `send`, `recipients`, `mailed`, `stopped`). The admin's log line naming who sent goes (the kit logs the counts) |
| kastlan (after its pause) | `domain/models/legal_change.py`'s columns (an index on `user_id` in its next migration), `legal_changes.py` but `LEGAL_CHANGES`, `legal_router.py` | the same, its `legal-change-mails` job calling `send_due` on its bypassing session |

### `eifi1_server_kit.notifications`

The server half of the notifications round (notifications contract §4.1). Layer 1 like the
rest: no tables, no routes, no sending, no new dependency. The app keeps its registry's
words, its tables (the switches, the settings row with `digest_sent`), its routes and the
demo's refusal, its triggers, its jobs, its service worker and its sending (`pywebpush`
off the event loop, its mailer). keksdose is the source
(`backend/keksdose/domain/schemas/push.py` and its services).

| Area | Names |
|---|---|
| The types | `NotificationType(id, app, email=None, quiet=True, push=None, bundle=None)`, `NotificationTypes(*types, push_channel=True)` (`in`, `[id]`, `.ids`, `.push_channel`, `.receivable(keep)`), `TYPE_ID_PATTERN` |
| The settings resource | `NotificationSettingsResponse`, `QuietHoursFields`, `DigestFields`, `TypeSwitches(app, email, push=None)`; `NotificationSettingsUpdate` (class knob `registry`), `QuietHoursUpdate` (both refuse a `timezone` from 0.18, a 422 as any unknown field — ignored in 0.16 and 0.17), `DigestUpdate`, `TypeSwitchesPatch`; `StoredSwitches(app, email, push)`, `resolve_switches(types, stored)`, `apply_switches_patch(types, stored, patch, *, couple_push_to_app=False)`, `migrate_enabled_to_channels(enabled)`, `SETTINGS_NOT_NULLABLE`, `SETTINGS_SKIP` |
| Delivery | `plan_delivery(type, switches, *, active, is_actor, quiet_now, email_verified, keeps_inbox, service=False)` → `Delivery(inbox, push, email)`, `Delivery.NONE`; per device (0.16) `device_receives(muted_types, type_id)`, `read_muted_types(types, stored)`, `apply_muted_types(types, muted)` |
| Quiet hours, the zone, the digest | `in_quiet_hours(start, end, zone, now)`, `quiet_hours_end(start, end, zone, now)`, `effective_zone(device_timezone, fallback=DEFAULT_ZONE)`, `local_today(zone, now)`, `resolve_zone(name, fallback=DEFAULT_ZONE)`, `is_known_zone`, `digest_period(cadence, day)`, `digest_due(cadence, zone, now, *, sent, late_days=3)`, `digest_tag(period)`, `DigestCadence`, `DIGEST_CADENCES`, `DIGEST_LATE_DAYS`, `DEFAULT_ZONE`, `QUIET_HOURS_PATTERN` |
| A failed send | `mail_due(event_day, today, *, sent, late_days=3)`, `mail_event(*parts)`, `MailMarker(user_id, type_id, event)` (`.idempotency_key(day, *, app_base_url)`, the base URL required since 0.27), `MAIL_LATE_DAYS`, `MAIL_MARKER_RETENTION` (30 days), `MAIL_EVENT_PATTERN` |
| Push | `PushSubscriptionIn`, `PushSubscriptionKeys`, `PushUnregisterIn`, `PushKeyResponse`, `PushTestResponse`, `PushDeviceResponse` (`muted_types`), `PushDeviceUpdate(muted_types)`; `PushPayload(title, body, tag, data).encode(limit=3072)`, `PushData(url, type, inbox=True)`; `push_outcome(status)` → `PushOutcome`, `should_reap(failure_count, *, limit=PUSH_MAX_FAILURES)`, `push_gone_expired(gone_at, now, *, grace=PUSH_GONE_GRACE)`, `vapid_subject(support_address)`; `parse_push_body(model, body)`, `parse_push_replace(body)` (0.17.0: a bad body is a plain 422 that never echoes `old_auth` or a key; a body that isn't valid JSON is refused by FastAPI first, in the redacted `json_invalid` shape — one route, two 422 shapes, neither echoes); `documented_body(model)` (0.18: the `openapi_extra` that documents an untyped `Annotated[Any, Body()]` body from its model, nested models inlined); `PUSH_TTL`, `PUSH_TIMEOUT`, `PUSH_MAX_FAILURES`, `PUSH_PAYLOAD_LIMIT`, `PUSH_TEST_TYPE`, `PUSH_GONE_GRACE` (7 days) |
| Unsubscribe | `unsubscribe_token(secret, user_id, type_id)`, `read_unsubscribe_token(secret, token)` → `UnsubscribeClaim(user_id, type_id)`, `unsubscribe_key(secret)` |
| The inbox | `InboxItem` (`company`, 0.16), `InboxResponse`, `InboxMarkRead`, `InboxMarkReadResponse`, `INBOX_RETENTION` (90 days); layer 2 (0.16): `InboxStore` (`add`, `page`, `mark_read`, `clear`, `prune`), `NewInboxItem`, `INBOX_PAGE_DEFAULT`, `INBOX_PAGE_MAX` |
| The queue (0.16, layer 2, opt-in) | `NotificationQueue` (`enqueue`, `open_bundle`, `claim`, `done`, `drop`, `defer`, `purge`), `NewQueueItem`, `QueueItem`, `QueueChannel`, `FlushPort` (`still_wanted` — 0.17.0: gets the flush's `now=` when it takes one —, `send_push`, `send_mail`), `QueueService(queue, port, *, app_base_url, limit=…)` (the base URL required since 0.27) (`hold_push`, `queue_mail`, `flush`, `purge`), `FlushResult(sent, dropped, left, purged)`, `notifications_tick(service, now)`, `QUEUE_CLAIM_TIMEOUT` (10 min), `QUEUE_MAX_ATTEMPTS` (3), `QUEUE_RETENTION` (30 days), `QUEUE_FLUSH_LIMIT`, `QUEUE_MORE` |
| Routes (`notifications.router`, the `fastapi` extra) | `InboxDeps(store=, current_user_id=, guards=())`, `inbox_router(deps, *, prefix="/notifications/inbox")`; `notifications_jobs_router(service, require_jobs_token, *, now=utc_now, prefix="/ops/notifications")` → `POST /flush` |
| Testing (`notifications.testing`) | `InMemoryInboxStore`, `InMemoryNotificationQueue` (`commit`, `rollback`, `commits`), `RecordingFlushPort` |
| Refusals | `NotificationError`; `NotificationTypeError` (422, `notification_type_not_received`, `types`), `NotificationChannelError` (422, `notification_channel_not_offered`, `types`, `channel`; 0.16), `PushEndpointTakenError` (409, `push_endpoint_taken`), `PushBodyInvalidError` (422, `push_body_invalid`, `fields`; 0.17.0), `UnsubscribeTokenError` (400, `unsubscribe_invalid`) |

**The types are the app's**: a registry built once, the one list — the `GET` answers every
type the account receives, in its order, and the card draws what it answers. A type
offers `app` (in the app), `push` (0.16; `app`'s default unless set) and `email`, each with its default; off
unless it can only fire in answer to the person's own action. `receivable(keep)` is the
account's narrowing (kastlan: staff in any company).

**`GET/PATCH /notifications/settings`** under the settings rule. The body is the kit's
models with the app's registry and knobs; `types` goes through `apply_switches_patch` (a
type's `null` resets both switches, a switch's `null` that one, an unreceived type a 422
before anything is written), the rest through `apply_patch`:

```python
from eifi1_server_kit import notifications as kit
from eifi1_server_kit.settings import apply_patch


class SettingsUpdate(kit.DigestUpdate, kit.QuietHoursUpdate, kit.NotificationSettingsUpdate):
    registry = TYPES  # an unknown type, or e-mail on a type without, is a 422
    low_balance_threshold: Decimal | None = Field(default=None, ge=0)


@router.patch("/notifications/settings", response_model=SettingsOut)
async def update_settings(body: SettingsUpdate, …) -> SettingsOut:
    types = TYPES.receivable(lambda _type: True)
    changed = kit.apply_switches_patch(types, stored, body.types)
    apply_patch(row, body, not_nullable=kit.SETTINGS_NOT_NULLABLE, skip=kit.SETTINGS_SKIP)
    …  # write `changed`; an app without a digest passes not_nullable=kit.SETTINGS_SKIP
    return SettingsOut(types=kit.resolve_switches(types, {**stored, **changed}), …)
```

**Delivery** (§3.3, §10.2): nothing for an inactive account, a demo or the event's actor;
`app` on is an inbox row; `push` on (0.16: its own switch) a push, held for a `quiet` type
inside quiet hours; `email` on is the mail, only to a verified address; `service=True`
skips the switches in the app and by push (keksdose's guest deadline). **Quiet hours** fail
open (half set, start = end); the zone is the account's (`effective_zone`), and an unset
or no longer resolvable one is `Europe/Zurich`, never UTC. **The digest** is due from its period's first local day until
3 days after, once per period: store `digest_due`'s key as `digest_sent` in the
transaction that writes its inbox row (an app with no inbox: once the send answered
`True`); its push's tag is `digest:2026-W42`.

**A failed send** (§9.4): a notification mail a job sends is owed until it went, for 3
days; one a request sends is tried once, after the commit, and a failure is logged; a
push is never retried. Each scheduled run (never the run at the app's start) reads the
events still due by `mail_due(event_day, today, sent=…)` and their recipients by
`plan_delivery`, read again at every try, and skips a recipient with a marker,
`MailMarker(user_id, type_id, event)`. The send carries the marker's
`.idempotency_key(today, app_base_url=settings.app_base_url)` as
`MailMessage.idempotency_key`: `<type>:<host>:<event>:<user_id>:<YYYY-MM-DD>`, so two runs
on one day send one mail (Resend keeps a key 24 hours). The host (0.23) keeps the apps on
one Resend team apart, as `legal_change:<host>:…` does; only the base URL's host counts, so
a port, a path or a trailing slash never changes a key. `app_base_url` is required since
0.27: optional, a call site that left it out sent 0.22's `<type>:<event>:<user_id>:<YYYY-MM-DD>`,
which another app on the team sends too (a `409`, the mail dropped after three tries); left
out or `None` it is a `TypeError`. Sent: the marker row, `ON CONFLICT DO
NOTHING`, committed per recipient; not sent: logged with the type and the event, nothing
written. The event key is the app's, built by `mail_event` (kastlan:
`mail_event(company_id, day)` → `"42:2026-10-13"`): ids and days, no personal data, no
sealed content. The same job deletes markers older than `MAIL_MARKER_RETENTION`.

**Push**: the payload is `{title, body, tag, data: {url, type, inbox}}` — `url` a path in
the app, never `//` or a scheme — encoded under 3 KB with the body cut by "…". A 404 or
410 marks the device gone (`gone_at`, deleted after `PUSH_GONE_GRACE`; 0.16), anything
else counts a failure, and 10 in a row reap it
(`should_reap(count, limit=…)` takes the app's own limit). TTL 24 h and
timeout 10 s, passed explicitly. The VAPID subject is `mailto:` the support address.

**One-click unsubscribe**: `v1.<data>.<mac>`, signed with a key derived from a dedicated
unsubscribe secret the app passes (its own setting, not the JWT secret), not stored, never expiring; it names one account and one type
and can only turn that e-mail off. A bad token is a 400; a GET never unsubscribes. The
mail half is `mail.MailUnsubscribe`.

**Round 0.46** (server-kit 0.16, notifications §10). **Three channels**, each its own
switch: `app` (in the app), `push` and `email`; push no longer needs the inbox, and a push
with no inbox row carries `data.inbox: false`. An app with no push builds its registry
with `push_channel=False` (kastlan, Kurvenschmiede): every `push` is `null`, and a PATCH
sending one is a 422. keksdose migrates `enabled` with `migrate_enabled_to_channels` and
passes `couple_push_to_app=True` in its legacy `/push/preferences` shim only, while old
bundles send `{app}` alone (never in `PATCH /notifications/settings`, where the card sends
`{app}` alone on purpose). A device mutes
types (`muted_types`), never adds them. **The zone is the account's**, automatic only
(amended 2026-10-20): `effective_zone(user.device_timezone)` (the device last used, else
Zurich; no pick) for everything written for one person, `local_today(zone, now)` for "today".
A `timezone` (`PATCH /notifications/settings`, keksdose's `/push/settings` shim,
`PATCH /auth/me`) is a 422 from 0.18, as any unknown field is (ignored in 0.16 and 0.17):
breaking only for a stale ≤0.45 bundle, which still sends one.
The tick is idempotent, so a job runner may retry it. A bundled mail carries
`queue:<host>:<first row id>:<count>`, the service built with
`QueueService(queue, port, app_base_url=settings.app_base_url)` (0.23; required since 0.27,
as 0.22's `queue:<first row id>:<count>` is what another app's queue on the same Resend team
sends too).
**The inbox** has a port and three routes; **the queue** is opt-in — an app that runs it
holds a quiet type's push instead of dropping it, and calls the tick every 15 minutes:

```python
from eifi1_server_kit import notifications as kit

zone = kit.effective_zone(user.device_timezone)
if switches.push and kind.quiet and kit.in_quiet_hours(start, end, zone, now):
    until = kit.quiet_hours_end(start, end, zone, now)
    await queue_service.hold_push(user.id, kind.id, event, payload, not_before=until, now=now)

result = await kit.notifications_tick(queue_service, now)  # the 15-minute job
```

**The rotation route** (`POST /notifications/devices/replace`, §10.6): `PushReplaceIn`'s
docstring holds its rules — the old row proven before the 409, an inactive or demo
account the same 404 (and its row deleted), a row marked gone claimable for
`PUSH_GONE_GRACE` (`push_gone_expired`), no RLS on device rows, the body never logged;
and the app deletes an account's push rows on "sign out everywhere", deactivation and
erasure.

### `eifi1_server_kit.notifications` — layer 2: the switches, the settings and unsubscribe routes

keksdose, Kurvenschmiede and kastlan wrote the same four routes over a table of switches —
`GET`/`PATCH /notifications/settings` and `POST /notifications/unsubscribe/{token}` (+ `/all`) —
with the kit's rules inside, under three table names (0.34, round B of the kit inventory). The
port and the flows come with the package (`notifications.switches`, no FastAPI, no SQLAlchemy),
the table with the `sql` extra (`notifications.sql`), the routes with the `fastapi` extra
(`notifications.settings_router`):

```python
from eifi1_server_kit.notifications import NotificationSettingsUpdate
from eifi1_server_kit.notifications.settings_router import NotificationSettingsDeps, notification_settings_router
from eifi1_server_kit.notifications.sql import NotificationSwitchColumns, SqlNotificationSwitchStore


class NotificationPreference(NotificationSwitchColumns, TimestampMixin, Base):  # Kurvenschmiede: e-mail only
    __tablename__ = "notification_preferences"


class NotificationSettingsPatch(NotificationSettingsUpdate):
    registry = TYPES


async def switch_store(session: RequestSession) -> SqlNotificationSwitchStore[NotificationPreference]:
    return SqlNotificationSwitchStore(session, NotificationPreference, accounts=User)


async def account_types(user: User = Depends(get_current_user)) -> NotificationTypes:
    return receivable_types(user)


mount(
    app,
    notification_settings_router(
        NotificationSettingsDeps(
            store=switch_store,
            current_user_id=current_user_id,
            types=account_types,
            body=NotificationSettingsPatch,
            secret=lambda: get_settings().unsubscribe_secret,
            guards=(not_in_the_demo("notification settings"),),
            client_address=caller_address(get_settings, edge_header="x-kurvenschmiede-edge"),
        )
    ),
    prefix="/api/v1",
)
```

| Part | What |
|---|---|
| The table (`notifications.sql`) | `NotificationSwitchColumns`: `user_id` (FK to `__accounts_table__`, ON DELETE CASCADE), the type id `VARCHAR(40)` in the column `__type_column__` names (`notification_type`; kastlan's `type_id` — the attribute is `notification_type` either way), `PRIMARY KEY (user_id, <type column>)` from `table_args()`, `email` NULL when unset. `InAppSwitchColumn` (`app`), `PushSwitchColumn` (`push`) beside it as the app has the channels. Kurvenschmiede's `notification_preferences` and kastlan's `notification_type_settings` to the column (Alembic finds nothing to change) |
| The store (`notifications.sql`) | `SqlNotificationSwitchStore(session, model, *, accounts)` over any model with `user_id`, `notification_type` and the switches it has (a switch it lacks reads unset; a value for it is a `ValueError`): `stored(user_id)`, `stored_for(user_ids)` (one query, for a fan-out's `plan_delivery`), `write(user_id, changed)` (a type whose switches are all unset loses its row, so a changed default reaches it; flushes), `account_exists(user_id)` |
| Port and flows (`notifications`, from `.switches`) | `NotificationSwitchStore` (those three, but `stored_for`); `NotificationSwitches(store, registry)`: `switches(user_id, types)`, `update(user_id, types, patch)` (the kit's 422s before anything is written), `stop_emails(user_id, *, type_id=None)` (that type's e-mail off, or every type's that sends mail; the other switches kept; a gone account left alone), `unsubscribe(secret, token, *, every=False)` → `Unsubscribed {stopped: "these" \| "all"}` (no secret or a bad token: `UnsubscribeTokenError` 400; a valid one answered the same whatever changed); `UnsubscribeSecret` |
| Routes (`notifications.settings_router`) | `NotificationSettingsDeps(store=, current_user_id=, types=, body=, secret=, response=NotificationSettingsResponse, knobs=None, unsubscribe_store=None, guards=(), unsubscribe_guards=(), unsubscribe_limit=UNSUBSCRIBE_LIMIT, unsubscribe_window=None, unsubscribe_throttled=<names the wait>, client_address=<the TCP peer>)`, `notification_settings_router(deps, *, prefix="/notifications")`. `guards` on the two settings routes (Kurvenschmiede refuses a demo the GET too), `unsubscribe_guards` on the two public ones after the window. **The window** (0.34.1): the app's where it passes `unsubscribe_window`, read per request (`lambda request: request.app.state.auth_limiters.unsubscribe`: built with its other limits, emptied by its test seam with them; an answer of `None` charges nothing), else the router's own (`unsubscribe_limit`, `UNSUBSCRIBE_LIMIT`, keksdose's 20 a minute per caller; one per router, so per process, and no test can empty it; `None` turns it off). A full window is the kit's 429 (`ThrottledError`): `Retry-After` and `{"detail": …}`, the kit's sentence naming the wait, or the app's (`unsubscribe_throttled`, a string or a function of the seconds). The `PATCH` checks rule 3 for every field before anything is written (`types: null`, and `digest_cadence: null` where the body has it). **Knobs** beside `types` (keksdose's quiet hours, digest cadence, threshold): `knobs`, a dependency answering a `NotificationKnobStore` (`read(user_id)`, `write(user_id, updates)`), with the app's `body` and `response`; a body with fields of its own and no `knobs`, or with no `registry`, is refused when the router is built. No GET unsubscribes |
| Testing (`notifications.testing`) | `InMemoryNotificationSwitchStore(rows, *, accounts=None)` (`writes` logged), `check_notification_switch_store(store, *, user_id, other_user_id, missing_user_id, channels=("app", "push", "email"))`, the port's contract suite |

| App | Deletes | Calls instead |
|---|---|---|
| Kurvenschmiede | `NotificationPreference`'s columns; `notification_service`'s `_stored`, `settings_of`, `_write`, `update_settings`, `unsubscribe`; `notifications_router.py`; `AuthLimiters.unsubscribe` (the router's window) | the model above, `notification_settings_router` with `not_in_the_demo` as its guard; `_tell` reads `SqlNotificationSwitchStore.stored_for`. Its token signs with `jwt_secret`: pass that as `secret` for the links already sent, and move to a dedicated `unsubscribe_secret` when a rotation may end them (the kit's advice since 0.17) |
| kastlan (after its pause) | `NotificationTypeSetting`'s columns (`__type_column__ = "type_id"`, `InAppSwitchColumn`), `NotificationSettingsService`, `notification_settings_router.py` | the same; `unsubscribe_store` on its system session; its demo refusal stays central |
| keksdose | `notification_preferences_service`'s `_rows`, `_stored`, `get_switches`, `patch_switches`, `stop_emails`, `settings_resource`; the four routes in `notifications_router.py` (the devices, the push key, the test and the inbox stay) | its model with `InAppSwitchColumn`, `PushSwitchColumn` (its surrogate `id` and named unique constraint in `table_args()`), `notification_settings_router` with `body`/`response` its `NotificationSettingsUpdate`/`Response` and `knobs` over its `notification_settings` row, `unsubscribe_store` under `bypass_rls_for`; `switches_of` and `recipient_choices` stay (the fan-outs) |

### `eifi1_server_kit.tours`

Tour progress on the account (0.15, tours contract §10): ui-kit's `useTourProgress` with an
`account` loads and saves the record here, and the device's record becomes its cache. Layer 1
and layer 2 in one package; the routes are `eifi1_server_kit.tours.router` (the `fastapi`
extra), the fake `eifi1_server_kit.tours.testing`. The table (`tour_completions`: `user_id` FK
ON DELETE CASCADE, `tour_id varchar(64)`, `completed_at timestamptz NULL`, primary key
`(user_id, tour_id)`; no `company_id`) is the app's, its migration too; since 0.34 the `sql`
extra has it as a mixin, with the store over it (`eifi1_server_kit.tours.sql`).

| Area | Names |
|---|---|
| Wire shapes | `TourProgressResponse` `{completed: {[id]: ISO \| ""}}` (UTC; `""` is a completion with no date), `TourProgressPatch` `{completed?: {[id]: ISO \| ""}, forget?: [id]}` (`extra="forbid"`; an instant without a zone is a 422), `TourId`, `TourInstant`, `TOUR_ID_PATTERN`, `TOUR_PROGRESS_LIMIT` (500 per body and per account) |
| The merge | `merge_completions(stored, patch, *, now)` → `TourProgressMerge(upserts, deletes, answer)`: per tour the later completion wins, a future one is clamped to `now`, a dated one beats `""`, `forget` deletes ("Mark as not done"); `progress_response(rows)`; a naive stored value is read as UTC |
| Refusals | `TourProgressError` (422, `code`: `TOUR_PROGRESS_CONFLICT` `tour_progress_conflict` for an id in both lists, `TOUR_PROGRESS_FULL` `tour_progress_full`), `TourProgressErrorCode` — answered by `install_contract_error_handlers` |
| Port and service | `TourProgressStore` (`completions(user_id)` → `{tour_id: completed_at \| None}`, `write(user_id, upserts, deletes)`: flushes, never commits; a naive column writes `value.replace(tzinfo=None)`); `TourProgressService(store, *, now=utc_now)`: `progress`, `update` (one write, last, only when something changed), `export` → `[{tour_id, completed_at}]` under `TOUR_PROGRESS_EXPORT_KEY` (`tour_progress`) in the account export |
| Routes (`tours.router`) | `TourProgressDeps(store=, current_user_id=, guards=(), now=)`, `tour_progress_router(deps, *, prefix="/tours", tags=("tours",))`: `GET /tours/progress`, `PATCH /tours/progress`, both the whole record; the guards (the demo refusal, the limiter, CSRF) run first; the account is the session's own, no route takes a user id |
| The table (`tours.sql`, 0.34) | `TourCompletionColumns` (Kurvenschmiede's and kastlan's `tour_completions` to the column: `user_id` FK to `__accounts_table__` ON DELETE CASCADE, `tour_id` `VARCHAR(64)`, `completed_at` `UtcDateTime` NULL, `PRIMARY KEY (user_id, tour_id)` in that order, from `table_args()`), `SqlTourProgressStore(session, model)` (one `INSERT … ON CONFLICT (user_id, tour_id) DO UPDATE` for the upserts, one `DELETE`; flushes, never commits), `TOUR_ID_WIDTH` |
| Testing (`tours.testing`) | `InMemoryTourProgressStore(rows=None)` (`rows[user_id][tour_id]`; `reads`, and `writes` as `(user_id, upserts, deletes)`, so a test sees a refusal wrote nothing); `check_tour_progress_store(store, *, user_id, other_user_id)` (0.34), the port's contract suite for any store |

```python
from eifi1_server_kit.tours.router import TourProgressDeps, tour_progress_router

app.include_router(
    tour_progress_router(
        TourProgressDeps(store=tour_progress_store, current_user_id=current_user_id, guards=(refuse_demo,))
    ),
    prefix="/api/v1",
)
install_contract_error_handlers(app)
```

**The table from the kit** (0.34, round B of the kit inventory). Kurvenschmiede and kastlan
wrote the same three column lines and the same upsert:

```python
from eifi1_server_kit.tours.sql import SqlTourProgressStore, TourCompletionColumns


class TourCompletion(TourCompletionColumns, Base):
    __tablename__ = "tour_completions"


async def tour_progress_store(session: RequestSession) -> SqlTourProgressStore[TourCompletion]:
    return SqlTourProgressStore(session, TourCompletion)
```

| App | Deletes | Calls instead |
|---|---|---|
| Kurvenschmiede | `domain/models/tour.py`'s columns, `domain/services/tour_service.SqlTourProgressStore` | the model above (no migration: Alembic finds nothing to change), `SqlTourProgressStore`; `export` stays `TourProgressService(...).export` |
| kastlan (after its pause) | `domain/models/tour.py`'s columns, `adapters/persistence/tour_progress_store.py` (its `commit=True` too: the route's unit of work commits) | the same |
| keksdose | — (its tours stay on the device; no table) | `TourCompletionColumns` the day it keeps them on the account |

The export's `completed_at` is spelled as the routes answer it, `2026-10-18T07:00:00Z`
(0.16.0; 0.15.0 wrote `isoformat()`'s `+00:00`). **A dead-code check** (vulture, as in
Kurvenschmiede) sees the store's `completions` called only by the kit's service through the
port: baseline it, as the feedback and translation-review store methods already are.

### `eifi1_server_kit.sync`

Local-first sync, the server half (0.15, local-first contract §1.5 D1, D2, D5 and §1.6):
keksdose's `/sync` protocol, shared with kastlan. The routes, the entity registries, tenancy
and RLS, E2EE, billing's refusals, unique-key merges and revival rules, and each scope's own
rules (its guards) stay in the app. Everything but `sync.mixin` is pure; the mixin needs the **`sync` extra**
(`eifi1-server-kit[sync]`, `sqlalchemy>=2.0`) and is imported lazily, so `eifi1_server_kit.sync`
loads without it.

| Area | Names |
|---|---|
| Wire shapes | `SyncChange` (`entity`, `id`: a UUID or text of 1–200 characters, `op`, `data`, the device's edit time `updated_at`, `knowledge`), `SyncRequest` (`scope`, `last_knowledge`, `changes`, `refusals`, `paged`, `page_cursor`, (0.16.0) `client_now`: the device's clock when it sends the push, spelt as `updated_at`), `SyncResponse` (`server_knowledge`, `changes`, `refused`, the per-change `rejections`, `page_cursor`), `SyncRefusal` (the WHOLE push; moved from billing, which re-exports it), `SyncRejection(change_id, code, detail)` with `SYNC_REJECTED` / `SYNC_PLAN_LIMIT`, `SyncPageCursor`; subclass them (no model forbids extra fields; `id` and `changes` narrow covariantly). A request without `refusals` or a change without `updated_at` still parses, for one release |
| The merge | `merge_lww(existing_updated, incoming_updated, *, now, skew=timedelta(0))` (whole-row LWW on the device's edit time; equal keeps the incoming row; a row without a stamp loses; 0.38: an upsert without a stamp wins, stamped now, even over a stored stamp in the future), `merge_delete(…)` (always tombstones, stamped now), `clamp_stamp(stamp, *, now, skew=timedelta(0))` (the stamp shifted by `skew`, then none or a future stamp → now), `as_utc` (a naive value read as UTC); (0.16.0) the device clock's skew, `clock_skew(client_now, *, now)` once per push (`now - client_now`: a SLOW clock's edits no longer lose to a colleague's later-arriving older edit, a FAST clock's no longer win; `timedelta(0)` without `client_now`, i.e. 0.15.0's clamp alone, or within `CLOCK_SKEW_TOLERANCE` (2 s, latency); capped at `MAX_CLOCK_SKEW` (24 h), past which the clock likely changed between edit and push) and `correct_stamp(stamp, *, skew)` (saturates at the calendar's edge). It assumes the device's clock did not change between the edit and the push: `skew = clock_skew(request.client_now, now=now)`, then `merge_lww(row.updated_at, change.updated_at, now=now, skew=skew)` and store `clamp_stamp(change.updated_at, now=now, skew=skew)` |
| The counter | `KnowledgeCounter` (`bump(session, tenant_id)` → the next value under a row lock, synchronous, inside `before_flush`; `None`: unstamped), `TenantOf` |
| The paged pull | `begin_page`, `PageStart` (`.resume_in(index)`), `cut_page`, `page_of` (the walk over rows in memory), `cursor_at_start`, `page_order`, `is_after`, `SYNC_PAGE_LIMIT` (2000): ordered `(knowledge, id)` per entity, entities in the app's order, the window pinned at `window_end`; (0.38) any cursor of the four fields, `PageCursor` (an app's own, its `id` a UUID), read by `begin_page` and `page_of`, `PageStart.resume` holding the id as the cursor does, and `make_cursor=` (a `CursorFactory`, keyword-only `entity`, `knowledge`, `id`, `window_end`) on `cut_page`, `cursor_at_start` and `page_of` for the cursors they build, handed the row's id as `id_of` reads it (the default: `SyncPageCursor`, the id as text) |
| SQLAlchemy (`sync.mixin`, the `sync` extra) | `SyncColumns` (`knowledge`, `deleted_at`, a client-owned `updated_at`); `install_sync_stamping(session_cls, *, counter, tenant_of, is_synced, now=)` (one bump per tenant per flush, so rows of one flush share a knowledge: a pull orders within it itself, entities in the app's order; a model without `updated_at` gets its knowledge only; naive columns get naive UTC); `install_tombstone_filter(session_cls, *, synced)` and `INCLUDE_TOMBSTONED` (the pull's opt-out); `tombstone(obj, *, now=)`, `bulk_tombstone(model, *where, knowledge, now)`, `bulk_restamp(…)` |
| Scopes (0.16.0, §2.4) | `SyncScope(name, roles, readable, writable={}, withheld=frozenset(), after_apply=None)` (`withheld` holds `"<entity>.<field>"`, never pulled and never written, D14; `.withheld_fields(entity)`; `.pull_order(walk)`: the readable entities in the app's walk order, for the paged pull's `entities`, a `ValueError` when the walk leaves one out); `EntityRule(model, create, update, deletable=False, fixed_parents=(), fixed_fields=(), guard=None)` (`create=None`: not created through sync; a fixed parent or field may be re-sent unchanged; `guard(RuleContext)` → a reason refuses); the port `ScopeRows` (`find(entity, row_id)` in the request's company, tombstones included; `parent_id(row, wire_key)`; `references`: wire key → entity); `async sort_changes(scope, changes, rows)` → `SortedChanges(allowed, rejections, context)` (per change: writable, deletable, no withheld field, the create/update schema, references in the company or new in the push, fixed parents and fields, the guard; a child of a refused NEW row is refused with it, "its parent was refused"; `.refuse_whole()` raises the first as `SyncScopeError(change_id, detail)` for a client without `refusals`); `AfterApplyContext(scope, rows, changes, found, before)` for `after_apply` (`found` holds the LIVE rows, which the apply has mutated; `before[id]` is the snapshot of the fields the change sends, as they stood before the apply: compare against it in the row's type, `date.fromisoformat(data[k]) != before[id][k]`, as the wire is JSON; two changes to one row each see the row before the push); `withhold(scope, change)` strips the withheld fields from a pulled `SyncChange` or dict |
| Testing (`sync.testing`) | `InMemoryKnowledgeCounter(*, per_tenant=True, start=0)` (`calls` as `(tenant_id, autoflush)`, `current(tenant_id)`; `per_tenant=False` is kastlan's one database-wide row) |

**The lock is load-bearing**: `bump` reads and writes one row, so an implementation takes it
with `SELECT … FOR UPDATE` (keksdose mutates its `households.knowledge` row in memory) or one
atomic `INSERT … ON CONFLICT DO UPDATE … RETURNING` (kastlan); two flushes that both read N
would hide one device's rows from the other.

**A scope in the app's router** (0.16.0): the app's `ScopeRows` holds its session, so a guard
or `after_apply` reads it from the context's `rows`. The router stays the app's (roles,
billing, the demo, the company pin):

```python
scope = SCOPES[payload.scope]
rows = CompanyRows(session, company_id)  # the app's ScopeRows
changes = [change.model_dump() for change in payload.changes]
sorted_changes = await sort_changes(scope, changes, rows)
if not payload.refusals:
    sorted_changes.refuse_whole()  # an older client: the first refusal, a 422, nothing written
await apply_incoming(session, sorted_changes.allowed)
if scope.after_apply is not None:
    await scope.after_apply(sorted_changes.context)
page, cursor = page_of(
    rows_by_entity,
    entities=scope.pull_order(ENTITY_ORDER),
    cursor=payload.page_cursor,
    last_knowledge=payload.last_knowledge,
    server_knowledge=server_knowledge,
)
pulled = [withhold(scope, serialize(entity, row)) for entity, row in page]
return SyncResponse(
    server_knowledge=server_knowledge,
    changes=pulled,
    rejections=sorted_changes.rejections,
    page_cursor=cursor,
)
```

### `eifi1_server_kit.at_rest`

Encryption at rest (0.34, round C of the kit inventory): a key ring with ids and rotation.
Kurvenschmiede's `infrastructure/encryption.py`, `domain/models/encrypted.py` and `reencrypt.py`
are the base (Marcel's decision of 2026-12-01), byte for byte, so its stored values open
unchanged; kastlan's one derived key (`infrastructure/at_rest.py`) and the seal (`auth.seal`,
keksdose's `secret_box`) are the formats an app moves onto it from. The ring, its setting and
the formats need the **`seal` extra** (pyca's `cryptography`, imported when a value is sealed or
opened); the column types and the rotation the **`sql` extra** too.

**What it protects**: the database's content against somebody who has the database and not the
application — a dump on a laptop, a backup in a bucket, a restored snapshot. Not a compromised
application server, which holds the keys. What the database compares (ids, keys, timestamps,
statuses, the addresses sign-in looks up) stays readable; what a person wrote is ciphertext.

| Area | Names |
|---|---|
| The ring (`at_rest`) | `KeyRing(keys, *, name="the key ring", legacy=())`: `(kid, key)` pairs, the first current; `.current`, `.key_ids`, `.legacy`, `.seal(plaintext, context)` (bytes form), `.seal_text(plaintext, context)` (text form), `.open(stored, context)` (either form, then the legacy readers), `.is_current(stored)`, `.keyed_digest(data, purpose, *, label=DEFAULT_DIGEST_LABEL)` (Kurvenschmiede's HMAC for a lookup key), `.shares_keys_with(other)`, `.weak_key_ids()`; its `repr` names the ids only. `parse_key_ring(spec, *, name=…, legacy=())` reads `kid:base64key[,kid:base64key…]` (commas or line breaks); `generate_key()`, `new_key_entry(kid=None, *, today=None)` (`k<YYYYMMDD>:<key>`), `key_id_of(stored)` (from the header, `None` for no envelope), `resolve_ring(source)`; `RingSource` (a ring or a function answering it), `Context`, `Stored`, `SealWrites` (`"ring"` or `"secret_box"`, 0.35), `LegacyFormat` (the protocol); `KeyRingError` (`ValueError`, names an entry by id or position, never by a character of it), `DecryptionError` (`RuntimeError`: a 500, never a 4xx); `ENVELOPE_VERSION` 1, `TEXT_PREFIX` `"ring:v1:"`, `KEY_BYTES` 32, `KEY_ID_PATTERN` |
| The setting and the gate (`at_rest`) | `AtRestSettings` (`data_keys: SecretStr \| None`, for the app's settings to inherit: `<APP>_DATA_KEYS`); `key_ring_spec(configured, *, development, deployed)` — the setting, the repository's development ring on a laptop only, `""` on a deployment; `key_ring_problems(configured, *, name, shipped=(), distinct_from=None)` → sentences for `settings.check_startup`: not set, a placeholder, unreadable, **a key the repository ships** (any one of them, by id), a key that is not random, a key that is another secret (`distinct_from={name: value}`: `settings.distinct_secrets_problems` compares whole values, and a ring is several keys, so each is compared); `key_ring_is_shipped(spec, shipped)` — positive evidence of a local database beside its host |
| The ways onto it (`at_rest.formats`) | `PrefixedAesGcm(prefix, keys, *, base64=True)` — a legacy envelope `prefix ‖ nonce ‖ ciphertext ‖ tag`, the context alone as AAD (kastlan's `enc1:` and `KENC1\0`); `derive_key(material, *, info, salt=None)` — HKDF-SHA256, kastlan's derivation, for reading only; `SecretBoxFormat(box)` — the seal's `enc:v1:` values through the box that sealed them; `RingSeal(ring, *, writes="ring")` — the ring as the account layer's `SecretSeal` (the seal's errors), reading both and writing the ring's text form, or with `writes="secret_box"` (0.35, `SealWrites`) still the box's `enc:v1:` through the ring's first `SecretBoxFormat`, for the release before the switch (below, keksdose); `.column(table, column, *, context)` → the rotation's `SealedColumn` for a column it seals, stored as text and carrying its `writes` |
| Columns (`at_rest.sql`) | `EncryptedText(context, length=None, *, ring, stored_as="bytes")`, `EncryptedJson(context, *, ring, stored_as="bytes")` (compact, `NaN` refused), `EncryptedBytes(…)`; `stored_as` `"bytes"` (`bytea`) or `"text"`; their base `EncryptedType`; `EncryptedColumnComparisonError` (`TypeError`: every operator but `IS [NOT] NULL`, `== None` and the ORM's column-to-column bookkeeping); `SealedColumn(table, column, context, stored_as="bytes", writes="ring")` (`context` may be a function of the row's primary key; `writes="secret_box"`, 0.35, a column the rotation holds back), `sealed_columns(metadata)`; `alembic_render_item` (writes `sa.LargeBinary()` / `sa.Text()`) |
| Rotation (`at_rest.rotation`) | `rotate(transaction, ring, columns, *, batch=BATCH, dry_run=False)` → `Rotation(moved, skipped, held_back)` per `table.column` (`total_moved`, `total_skipped`; `held_back` the columns whose seal still writes the box's `enc:v1:`, each with `HELD_FOR_ROLLBACK`, untouched in a run and a dry run, 0.35); `key_status(transaction, ring, columns)` → `{table.column: Counter({kid: n})}`, `LEGACY` for values in no envelope of the ring; `stored_key_problems(transaction, ring, columns)` → sentences for the startup gate (keys not on the ring; one value per key opened); `rotation_command(argv=None, *, ring, columns, database, variable, hint="", prog=None, out=None)` — `--new-key [KID]`, `--status`, `--dry-run`, exit 0/1/2; a `ring` function that takes `writes` by keyword (`RingForRun`, 0.37) is told whether the run writes (`False` for `--status` and `--dry-run`) and may refuse only a run that would (`KeyRingError`, exit 1), one that takes nothing is called as before; `Transaction` (the app's unit of work: `database.unit_of_work`), `RotationDatabase` (the kit's `Database` is one), `BATCH` 200 |

**The envelope** (Kurvenschmiede's v1). AES-256-GCM, a fresh random 96-bit nonce per value, the
128-bit tag; two forms of one ciphertext:

```text
bytes (bytea):  0x01 | len(kid) | kid (ASCII) | nonce (12) | ciphertext ‖ tag (16)
text:           ring:v1:<kid>:<base64url( nonce (12) | ciphertext ‖ tag (16) )>
AAD:            0x01 | len(kid) | kid   ‖   the context ("table.column", or a row's own)
```

A value moved to another column or row, relabelled as being under another key, or flipped by a
byte fails the tag, loudly: `DecryptionError`, never `None`, never the stored bytes. The key id is
readable without a key, so a rotation's status counts values per key in SQL and a ring that lost
a key still names it.

**The crypto, and why not the seal's choices.** All three apps and the seal already agree on
AES-256-GCM through pyca's `cryptography` (`AESGCM`, OpenSSL underneath) with a random 96-bit
nonce: kept. What the ring does differently from the seal (0.32, which stays as it is):

* **Random 32-byte keys, never derived from a string.** The seal hashes any operator string into a
  key (`sha256(label | string)`), so a placeholder "works" and keksdose needed
  `totp_key_problems` to catch one; kastlan derives its key with HKDF from its TOTP seal root, so
  losing or rotating that secret loses its files and bank details. A ring key is base64 of 32
  random bytes or it is refused at parse — the format itself says "a real key", and
  `key_ring_problems` refuses a shipped or patterned one besides.
* **Key ids in the value.** The seal tries every key on every open, and cannot say which values
  are still under an old key; the ring opens with the one key a value names, and the rotation
  finds what is stale in SQL. A "new" id over the old key is refused (a rotation that rotates
  nothing).
* **The id in the associated data**, beside the context: relabelling a value's key fails the tag.
* **Random nonces bound the use of one key**: NIST's limit for random 96-bit nonces is 2³² values
  per key, far beyond any app here; the rotation is what resets it.

**The three apps, and the kit's answer to each difference:**

| | Kurvenschmiede | kastlan | keksdose | the kit |
|---|---|---|---|---|
| What is sealed | 42 content columns in 13 tables (`bytea`) | 5 columns (`text`: IBANs, signatures) and every uploaded file | the TOTP secret and its pending twin (the seal, 0.32); budgets are end-to-end in the browser, not server-held | any column, either storage; the seal unchanged |
| Keys | a ring `kid:base64key`, first seals | ONE key, HKDF from `KASTLAN_TOTP_SEAL_KEY` (else the JWT secret) | several operator strings, newest first, hashed with a label | Kurvenschmiede's ring; kastlan's key and the seal's box as legacy readers |
| A value names its key | yes (header) | no | no (trial decryption) | yes |
| AAD | header + `table.column` | `table.column` | `users.totp_secret:<id>` per row | header + a context: the column's, or a row's (`SealedColumn(context=…)`) |
| Envelope | `0x01‖len‖kid‖nonce‖ct‖tag` bytes | `enc1:` base64url text; `KENC1\0` raw on files | `enc:v1:` base64url text | Kurvenschmiede's bytes, and the same as text `ring:v1:<kid>:…` |
| Rotation | `python -m kurvenschmiede.reencrypt`, paged, compare-and-set | none (a key change locks everything) | prepend a key; no re-seal, so an old key never comes off | `rotate`, `key_status`, `rotation_command` — Kurvenschmiede's, with a composite key and a context per row |
| A value stored in the clear | refused (sealed by migration 0033) | read as it is; sealed by a start-up pass | read and re-sealed at the next code | refused (a plaintext reader would make a pasted plain value read as genuine): seal in a migration, as 0033 did |
| SQL on a sealed column | refused with a `TypeError` | "never filter, sort or search" (a comment) | — | refused, `== None` allowed |
| Startup | parse at boot; refuse a deployment on the dev key | `validate_security` + `check_data_key` (one value opened) | `totp_key_problems` | `key_ring_problems` + `check_startup`; `stored_key_problems` |

```python
from eifi1_server_kit.at_rest import AtRestSettings, KeyRing, key_ring_problems, key_ring_spec, parse_key_ring
from eifi1_server_kit.at_rest import sql as at_rest_sql
from eifi1_server_kit.at_rest.rotation import rotation_command
from eifi1_server_kit.at_rest.sql import sealed_columns
from eifi1_server_kit.settings import check_startup, is_deployed

# settings.py
DEV_DATA_KEYS = "dev:…"  # in the repository, so no secret: a laptop's only


class Settings(BaseSettings, DatabaseSettings, AtRestSettings):
    model_config = SettingsConfigDict(env_prefix="GARDEN_")


@lru_cache(maxsize=4)
def _ring(spec: str) -> KeyRing:
    return parse_key_ring(spec, name="GARDEN_DATA_KEYS")


def active_ring() -> KeyRing:  # read at every value: a test that changes the setting is heard
    settings = get_settings()
    deployed = is_deployed(settings.app_base_url)
    return _ring(key_ring_spec(settings.data_keys, development=DEV_DATA_KEYS, deployed=deployed))


# models
EncryptedText = partial(at_rest_sql.EncryptedText, ring=active_ring)


class Note(Base):
    __tablename__ = "notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(EncryptedText("notes.title", 160))


# main.verify_deployment
problems = key_ring_problems(
    settings.data_keys,
    name="GARDEN_DATA_KEYS",
    shipped=(DEV_DATA_KEYS,),
    distinct_from={"GARDEN_JWT_SECRET": settings.jwt_secret},
)
check_startup(problems, deployed=is_deployed(settings.app_base_url))
active_ring()  # a malformed ring refuses to start, not the first request that reads a title

# garden/reencrypt.py — the rotation as a command (or `await rotate(...)` in a jobs route)
raise SystemExit(
    rotation_command(
        ring=active_ring,
        columns=lambda: sealed_columns(Base.metadata),
        database=lambda: Database(get_settings(), hide_parameters=True),
        variable="GARDEN_DATA_KEYS",
        prog="python -m garden.reencrypt",
    )
)
```

**Rotating takes two deploys** (keksdose, 0.37), then the kit's run:

1. Add a new key (`python -m garden.reencrypt --new-key`) AFTER the current one, and deploy:
   every instance opens it, none seals with it yet.
2. Once every instance runs that ring, move the new key FIRST, the old one after it, and deploy;
   then run the rotation (`--status` says what is under which key, `--dry-run` what would move).
3. Take the old key off once the status counts none under it.

Never the new key straight to the front: where instances read the ring when they start — a
rolling deploy, Cloud Run's `latest` secret on an instance started after the edit — an instance
on the new ring seals under a key one still on the old ring cannot open, and that value fails
there (`DecryptionError`; through `RingSeal`, a second factor's 503) until it is replaced.

The rotation pages by the primary key, each page its own transaction, reads only values whose
header is not the current key's, and writes back with a compare-and-set: a value the app changed
meanwhile is kept as written and counted as skipped.

### `eifi1_server_kit.app_routes`

The routes built once (0.33, keksdose's `infrastructure/app_routes.py`): the largest share of an
app's cold start, halved. The **`fastapi` extra**. Every FastAPI router builds each route twice —
once when its decorator runs, once more when the router is included under the app's prefix and
dependencies (at once in keksdose's FastAPI 0.136, on the first request or `openapi()` in the
kit's 0.157) — and analyses the dependencies every route shares (the session, the user) afresh
for each. keksdose's import went from 4.3–5.7 s to 2.8–2.9 s with both, its OpenAPI byte for
byte the same.

| Name | What |
|---|---|
| `DeferredRouter` | An `APIRouter` whose decorators record their routes; anything that reads `routes` (a test that includes it into an app of its own, `include_router`) builds them then, so it works wherever a plain one does. `.deferred`: nothing has read them yet |
| `mount(app, router, *, prefix="")` | `app.include_router(router, prefix=prefix)`, building a deferred router's routes once, on the app, from exactly what including it would have passed on (the router's tags, dependencies, responses, callbacks, response class, operation-id function and content-type rule, then the app's own); a plain or built router is included the ordinary way |
| `shared_dependency_analysis()` | A block in which each sub-dependency met again under the same terms (the callable, its name, its scopes, the route path's parameter names) is analysed once; outside it FastAPI's own analysis is back, so a test's `dependency_overrides` are never kept |
| `GET_DEPENDANT_PARAMETERS` | The private `get_dependant`'s parameters the cache forwards: a FastAPI whose function takes others is built uncached (correct, slower), and the kit's test fails so the upgrade is looked at |

```python
from eifi1_server_kit.app_routes import DeferredRouter, mount, shared_dependency_analysis

router = DeferredRouter(prefix="/budgets", tags=["budgets"])  # in each of the app's router modules


def create_app() -> FastAPI:
    app = FastAPI(dependencies=[Depends(commit_boundary, scope="function")])
    with shared_dependency_analysis():
        mount(app, budgets.router, prefix="/api/v1")
        mount(app, feedback_router(feedback_deps), prefix="/api/v1")  # a kit router: built once too
    return app
```

Hold it with a test that builds the app both ways — `mount` under the block, and
`include_router` without it — and compares every route and `app.openapi()` (keksdose's
`tests/unit/test_app_routes.py`, the kit's `tests/test_app_routes.py`), so a FastAPI upgrade that
changes what an inclusion merges fails there rather than in a schema.

**The kit's own routers are deferred too** (0.34). Every router factory — `auth_router`,
`invitations_admin_router`, `account_jobs_router`, `user_admin_router`, `teams_router`,
`teams_admin_router`, `feedback_router`, `translation_review_router`, `inbox_router`,
`notifications_jobs_router`, `tour_progress_router`, `health_router`, `version_router` and
`dev_switch_router` — makes a `DeferredRouter` (still annotated `-> APIRouter`, which it is). An
app opts in where it assembles its routes: `mount(app, feedback_router(deps), prefix="/api/v1")`
builds each of the router's routes once, on the app, as for its own routers above. Nothing changes
for an app that does not: included the ordinary way — `app.include_router(...)`, or into the
app's own router first — a kit router is built on that inclusion and is the router it was, route
for route and in the schema (`tests/test_app_routes_kit_routers.py` builds every factory's app
each way and compares it with the plain router's). Two things keep a kit router on the ordinary path, correct and only not faster:
`include_router`'s own `dependencies=` or `tags=`, which `mount` does not take (Staunlabor's
budget), and anything that reads the router's `routes` before it is mounted (keksdose's
`account_router` marks the auth routes' endpoints that way). A route FastAPI refuses to build (an
app model it cannot serve) is refused at the inclusion or the mount, no longer at the factory's
call.

### `eifi1_server_kit.database`

The app's database (0.33): the settings, the engine, the sessions and the unit of work, which
Staunlabor (`Database`, `request_session`), keksdose (`commit_boundary`, `background_session`,
`release_for_long_wait`), Kurvenschmiede (`ensure_reachable`) and kastlan (the engine) each
wrote. The **`sql` extra** (SQLAlchemy's asyncio extension); the request's session as FastAPI
dependencies is `eifi1_server_kit.database.dependencies`, with the **`fastapi` extra** too. The
driver (asyncpg) and the migrations stay the app's.

| Area | Names |
|---|---|
| Settings | `DatabaseSettings`: `database_url` (required, never in a `repr`), `db_pool_size` **1**, `db_max_overflow` **1**, `db_pool_timeout` **10** s — Marcel's cap for every app on the shared instance (2026-11-13); keksdose sets its 2 and 2 |
| The engine | `create_database_engine(settings, *, hide_parameters, job=False, **engine_options)`: the pool from the settings (a `job` engine exactly one connection; SQLite none), `hide_parameters` required, so a deployment's log never holds a failed statement's values; the app's own options after the kit's (kastlan's `pool_pre_ping`) |
| One per app | `Database(settings, *, hide_parameters, **engine_options)` on `app.state.database`: `.engine`, `.sessions` (not expired on commit), `.unit_of_work()` (a session, committed on a clean end, rolled back on a raise), `.ensure_reachable(hint="")` → `DatabaseUnreachableError` naming the database without its password, what the driver said, and PostgreSQL's "password authentication failed" for a role that does not exist; `.dispose()` |
| The unit of work | `unit_of_work(session)`: commit when the block ends cleanly, roll back when it raises; a writer's own commit inside it leaves nothing to do |
| A job | `background_session(settings, *, hide_parameters)`: a short-lived engine with one connection, outside the app's pool, disposed at the end; the commit policy is the job's. Or `background_session(engine_factory=…)` (0.35): the app's own engine function builds it, looked up when the job starts (keksdose's `create_engine(job=True)`: its SQLite PRAGMAs, its Cloud SQL socket, its tests' guard). `prepare=` (0.35) runs on the new session before the block (keksdose's `enable_bypass_rls`). `release_for_long_wait(session)`: COMMITS, and lets a job's one connection go before a long wait that needs no database (a model call) |
| After the commit (`database.after_commit`) | `owe(session, send, *items)`: `send` gets the items owed to it in one transaction as ONE list once the OUTERMOST transaction commits; a rollback, a failed commit or a session closed open drops them, a savepoint's rollback only those owed inside it, a savepoint's release sends nothing yet. `owe_on_rollback(session, send, *items)`: the mirror, for work done before the commit that only the commit makes right (a file saved for a row of this transaction). `Send[T]`; a sender's failure is logged, never raised into the commit. `owe_before_commit(session, step, *items)` (0.34): `step(session, items)` runs just before the OUTERMOST commit, after its last flush, and may run SQL and `owe` what waits for the commit (Kurvenschmiede's "which keys does a row still name?"); a savepoint's release runs nothing, a savepoint's rollback drops what was owed inside it, as `owe`. `Step[T]`; a step is part of the write, so one that raises fails the commit |
| The schema at boot (`database.schema`) | `check_schema(engine, migrations, *, refuse=False, timeout="default", hint="alembic upgrade head", downgrade_hint=None, log=None)`: `alembic_version` against the head of the migrations directory (the one holding `versions/`); advisory, one ERROR line (keksdose's), or `refuse=True` → `SchemaOutOfDateError` (Kurvenschmiede's). Behind and ahead are told apart, ahead naming the app's `downgrade_hint` when it gives one (0.34, `"alembic downgrade {head}"`, `{head}` this build's head); not knowing (no `alembic_version`, no database, no files, out of time) lets the boot go on, quiet when advisory; refusing, a database out of reach or out of time is a WARNING (0.34). The timeout defaults to 5 s advisory and to unbounded refusing (0.34: a slow cold database is what refusing is for). `read_schema_state` → `SchemaState(heads, applied, pending, unknown)`, `describe_drift`, `stamp_head(connection, migrations)` for a database `create_all` built; `MIGRATE_HINT`, `MAX_LISTED` |
| The request (`database.dependencies`) | `RequestSession` (`Annotated[AsyncSession, request_session]`), `request_session = Depends(request_unit_of_work, scope="function")`: the route's session, committed with it. Or keksdose's split: `db_session` / `DbSession` (the lifetime, request-scoped) and `commit_boundary`, function-scoped and app-wide. `database_of(request)`, `DATABASE_STATE` (`"database"`). Without `app.state.database` (0.35): `session_dependencies(sessions)` → `SessionDependencies(db_session, commit_boundary, request_unit_of_work, request_session)`, the same four over the app's own session factory, asked on every request (keksdose's, module-level and rebound per test); build it once |

**The unit of work is function-scoped**, and that is why the kit ships it: a `yield`
dependency's default scope (`"request"`) ends AFTER the response is sent, so a commit that fails
there comes too late — the client was told 201 for a row that is not there (keksdose met it as
Starlette's "response already started"). Function-scoped, the commit ends with the route and its
failure is the answer's 500. It needs a FastAPI whose `Depends` takes `scope=`; the module says
so on import otherwise.

```python
from eifi1_server_kit.database import Database, DatabaseSettings
from eifi1_server_kit.database.dependencies import RequestSession


class Settings(BaseSettings, DatabaseSettings):
    model_config = SettingsConfigDict(env_prefix="STAUNLABOR_")
    database_url: str = Field(default=DEV_DATABASE_URL, repr=False)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    yield
    await app.state.database.dispose()


def create_app() -> FastAPI:
    app = FastAPI(lifespan=lifespan)
    app.state.database = Database(settings, hide_parameters=is_deployed(settings.app_base_url))
    ...


@router.post("/notes", status_code=201)
async def add_note(body: NoteIn, session: RequestSession) -> NoteOut: ...  # committed before the 201
```

**Work owed after the commit** goes out from the unit of work's commit (keksdose's
`after_commit`, which Kurvenschmiede's `send_after_commit` and `forget_after_commit` lack the
savepoint rule of):

```python
async def purge(keys: list[str]) -> None:  # module-level: one batch per transaction
    await purge_objects(store, keys, reason="delete_invoice")


@router.delete("/invoices/{invoice_id}", status_code=204)
async def delete_invoice(invoice_id: int, session: RequestSession) -> None:
    invoice = await session.get(Invoice, invoice_id)
    await session.delete(invoice)
    owe(session, purge, invoice.file_key)  # after the route's commit, never on a rollback
```

**The schema at boot** — a database a migration behind serves every read and then a 500 on
the first save touching a new column, whose traceback names the column and never the cause.
Alembic stays the app's: the check reads the migration files in a thread, never `env.py`:

```python
MIGRATIONS = Path(__file__).resolve().parents[1] / "alembic"  # the directory holding versions/

# keksdose: advisory, a task, so a cold start never waits for it
app.state.schema_check = asyncio.create_task(check_schema(database.engine, MIGRATIONS))
# Kurvenschmiede: refuse to serve a database behind (or ahead of) the code
await check_schema(database.engine, MIGRATIONS, refuse=True, hint="npm run dev:migrate")
```

keksdose keeps its shape: `FastAPI(dependencies=[Depends(commit_boundary, scope="function")])`,
its routes and dependencies on `DbSession`. Its session factory is module-level, rebound by its
`client` fixture per test while one app serves the run, so it builds the dependencies over that
factory and its jobs' sessions over its own engine function (0.35):

```python
_sessions = session_dependencies(_get_session_factory)  # infrastructure/database.py
get_db_session = _sessions.db_session  # dependencies.py: db_session = get_db_session
commit_boundary = _sessions.commit_boundary


def background_session(bypass: bool = True) -> AbstractAsyncContextManager[AsyncSession]:
    return kit_background_session(
        engine_factory=lambda: create_engine(job=True),  # looked up per job: the tests' guard holds
        prepare=tenancy.enable_bypass_rls if bypass else None,
    )
```

keksdose deletes its `get_db_session` and `commit_boundary` bodies, its `background_session` body,
`_INFO_JOB_ENGINE` and `release_for_long_wait` (the kit's lets the factory's engine go the same way). A command (the migrations, the seed, a feedback CLI)
calls `await database.ensure_reachable(hint="Run once: npm run db:setup")` before any work —
the app's `db:setup` being the kit's [local setup](#eifi1_server_kitdatabaselocal_setup).

### `eifi1_server_kit.database.testing`

A pytest plugin for an app's tests on PostgreSQL (0.33): Staunlabor's per-worker database and
its drop without `WITH (FORCE)`, Kurvenschmiede's run token, orphan sweep and models-equal-
migrations test, keksdose's guard that no test opens the developer's database, kastlan's skipped
database suite as a failure in the gate. Loaded from the app's root `conftest.py`:

```python
pytest_plugins = ["eifi1_server_kit.database.testing"]


@pytest.fixture(scope="session")
def postgres_maintenance_url() -> str:  # a throwaway database whose role has CREATEDB
    return postgres_url_or_skip(os.environ.get("STAUNLABOR_TEST_DATABASE_URL", DEFAULT_TEST_URL))


@pytest.fixture(scope="session")
def postgres_metadata() -> MetaData:
    return Base.metadata
```

| Fixture | What |
|---|---|
| `postgres_maintenance_url` (session) | Override it; by default `EIFI1_TEST_POSTGRES_URL`, through `postgres_url_or_skip(url, *, required=None)`: unset skips the tests that need it, or fails them with `EIFI1_REQUIRE_POSTGRES=1` (the gate's and CI's), so a skipped database suite never reports green |
| `postgres_metadata` (session) | Override it: the app's `Base.metadata` |
| `postgres_stem`, `postgres_worker_id`, `postgres_allowed_databases` (session) | The names' stem (the maintenance database's name), pytest-xdist's worker or `master`, and PostgreSQL databases besides the plugin's that tests may open (keksdose's integration database; none) |
| `postgres_worker_url` (session) | This worker's database, `worker_database_name(stem, worker)` = `<stem>_<worker>_p<pid>`, the models built (`create_all`), dropped at the end; crashed runs' databases (their pid gone) swept first |
| `postgres_database` | That database with every table emptied (DELETE, children first) and every sequence restarted, for this test — and (0.34) every table the models do not declare dropped (one a test built itself: an `alembic_version`), on one engine and connection per worker kept on a loop of the plugin's own |
| `postgres_empty_database` | An empty database of the test's own (`…_migrations_p<pid>`), for `alembic upgrade head`, dropped after |

**The drop** (`drop_database(url, name, *, attempts=5, pause=1.0)`) ends only the role's own
sessions on the database, then a plain `DROP DATABASE IF EXISTS`, retried while PostgreSQL
answers 55006 ("being accessed by other users"): never `WITH (FORCE)`, which also ended an
autovacuum worker's session — the bootstrap superuser's, which the test role may not signal — and
failed the drop under a gate's load. The refusal is read by its SQLSTATE (`sqlstate(exc)`),
through the dialect's wrapper to the driver's. `create_database`, `maintenance(url, *statements)`
(under the advisory lock `DDL_LOCK`, one worker at a time), `sweep_orphans(url, stem)`
(`WORKER_DATABASE`, `owner_is_gone`), `build_schema`, `empty_tables` and `with_database` are the
pieces, for an app's own fixtures. `empty_tables(url_or_engine, metadata, *, drop_stray_tables=False)`
takes the test's own engine too (0.34), and drops the tables `metadata` does not declare only in a
worker's database (`WORKER_DATABASE`'s shape) — any other PostgreSQL database is refused.

**The guard**: while the plugin is loaded, every connection to a PostgreSQL database other than
the maintenance database, one of the stem's worker shape or `postgres_allowed_databases` is
refused before it opens (`ForeignDatabaseError`), whoever built the engine — keksdose's dev #543,
a job's own session stamping fossils into the developer's database for days. SQLite passes.
`refuse_foreign_databases(allow)` and `only_test_databases(...)` are it, for a session of an
app's own.

**Models equal migrations**, on `postgres_empty_database` (Alembic is the app's; these three
import it):

```python
async def test_the_migrations_build_exactly_what_the_models_describe(postgres_empty_database: str) -> None:
    engine = create_async_engine(postgres_empty_database)
    try:
        async with engine.begin() as connection:  # Staunlabor's env.py takes the connection
            await connection.run_sync(lambda sync: command.upgrade(alembic_config(sync), "head"))
        async with engine.connect() as connection:  # types and server defaults compared too
            assert await connection.run_sync(schema_differences, Base.metadata) == []
    finally:
        await engine.dispose()


def test_the_chain_is_one_line() -> None:
    assert migration_chain_problems(BACKEND / "alembic") == []


def test_no_revision_imports_the_app() -> None:
    assert revisions_importing(BACKEND / "alembic", "staunlabor") == []
```

The kit's own suite loads it too (`tests/conftest.py`): `tests/test_sql_on_postgresql.py` runs on
`postgres_database` when `EIFI1_TEST_POSTGRES_URL` is set.

### `eifi1_server_kit.database.local_setup`

The local PostgreSQL an app develops and tests on, set up once (0.33): the app's role, its
development database and its tests' maintenance database — Kurvenschmiede's, Staunlabor's and
kastlan's `scripts/setup-postgres.sh` and keksdose's `scripts/setup-test-pg.sh` as one command
(Marcel, 2026-12-01: the apps' Python and Postgres tooling lives in the kit). Python, not a shell
script in the wheel: it runs where the app's backend runs and is tested like the rest; `psql`
still does the talking, because `sudo -u postgres` (peer authentication) is a login no Python
driver can make. The module is standard library; its package imports SQLAlchemy, which every
app on PostgreSQL has. From the app's uv project, with a superuser at hand:

```sh
uv run python -m eifi1_server_kit.database.local_setup --app kurvenschmiede
PG_SUPERUSER_DSN="postgresql://postgres:postgres@127.0.0.1:5432/postgres" uv run python -m eifi1_server_kit.database.local_setup --app kurvenschmiede
```

| Part | What |
|---|---|
| The role | `--role` (default the app's name): `LOGIN NOSUPERUSER NOBYPASSRLS CREATEDB` (`ROLE_ATTRIBUTES`) — what [`database.testing`](#eifi1_server_kitdatabasetesting) needs (`CREATEDB` for a database per worker and run; before a drop it ends only its own sessions, which takes no further right) and nothing a test could hide behind: row-level security holds for it as in production |
| The databases | `--database`, repeatable (default `<app>` and `<app>_test`, the maintenance database the plugin's `postgres_maintenance_url` names, which stays empty): created owned by the role, or made the role's when another role owns them |
| The password | `<APP>_DB_PASSWORD` (`KURVENSCHMIEDE_DB_PASSWORD`), else `<app>_dev` — a laptop's. A role that exists keeps its password unless the variable is set, so a re-run never resets one the developer chose. The URLs (`postgresql+asyncpg://…`, on `PG_SUPERUSER_DSN`'s server when it names one) are printed at the end |
| The superuser | `sudo -u postgres psql`, or `PG_SUPERUSER_DSN`. Without a terminal for sudo's prompt (an agent, a CI shell) it stops before the first statement and prints the other ways, the statements to paste included |
| Exit | `0` done; `1` psql failed (every step before the failing one stands, a re-run is safe) or no way to a superuser; `2` a bad flag, or a password with a backslash or a control character |

One psql script on its standard input (`psql_script`; the password in no process list), every
step idempotent: `\if` on `pg_roles` and `pg_database`, then CREATE or ALTER. `plan`,
`paste_statements`, `psql_command` and `urls` are the other pieces.

**Moving an app onto it** — the kit does not edit the apps; each does this in its next round:

| App | Deletes | `package.json`'s `db:setup` instead |
|---|---|---|
| Kurvenschmiede | `scripts/setup-postgres.sh` | `uv run --directory backend python -m eifi1_server_kit.database.local_setup --app kurvenschmiede` |
| Staunlabor | `scripts/setup-postgres.sh` | `uv run --directory backend python -m eifi1_server_kit.database.local_setup --app staunlabor` |
| kastlan | `scripts/setup-postgres.sh` | `uv run python -m eifi1_server_kit.database.local_setup --app kastlan --database kastlan --database kastlan_test --database kastlan_rls_test` (the RLS suite's own database, while that suite rebuilds its schema) |
| keksdose | `scripts/setup-test-pg.sh`, once its Postgres suites run on `database.testing`: until then its `reset_public_schema` fixture drops and re-creates `public` in the one test database, which needs the schema's ownership that script gives and the plugin does not | a new `db:setup`: `KEKSDOSE_DB_PASSWORD=keksdose_test uv run --directory backend python -m eifi1_server_kit.database.local_setup --app keksdose --role keksdose_test --database keksdose_test` — its test role of its own and the maintenance database; the development database is left alone, as now |

What changes against the copies: kastlan's re-run keeps `CREATEDB` (its `ALTER ROLE` left it
out); Kurvenschmiede's and Staunlabor's role is `NOBYPASSRLS` explicitly (the default for a new
role, now also set on an old one); an existing role keeps its password (three copies reset it to
the default); an existing database another role owns becomes the app role's (keksdose's repair,
now everyone's). keksdose's `ALTER ROLE keksdose_test SET synchronous_commit = off` is not carried
over — a speed setting, not a right the plugin needs; an app that wants it runs it once.

### `eifi1_server_kit.version`

The running version, its changelog and the health check (0.33): keksdose's `/health` and
`/version` with its changelog parser, and the `/health` Kurvenschmiede, Staunlabor and kastlan
each answer. The parser and the shapes are layer 1; the routes are `version.router` (the
**`fastapi` extra**).

| Area | Names |
|---|---|
| The changelog | `parse_changelog(text)` → `list[ChangelogVersion]`, newest first: a `##` heading with a version opens a release (`## [0.32.0] (2026-11-15)`, the release tool's linked form, `## 0.4.1 - 2026-01-01`; `Unreleased` is none), `###` a section, a `-` or `*` bullet an item, an indented line continues it; bullets before any `###` go in "Notes". `load_changelog(path)` (`[]` without the file), `released_at(version, changelog)` (the version's day, else the newest release's) |
| The shapes | `ChangelogVersion(version, date, sections)`, `ChangelogSection(title, items)` — the raw bullets, which the ui-kit's `ReleaseNotes` reads as they come — `VersionResponse(version, released_at, changelog)`, `HealthResponse(status="ok", version)` (`status` required in the document since 0.35, a default only in Python) |
| The routes (`version.router`) | `health_router(*, version, path="/health", tags=("health",), name="health", description=HEALTH_DESCRIPTION)`; `version_router(*, version, changelog, path="/version", tags=("version",), name="version_info", description=VERSION_DESCRIPTION)`: `GET /version?include_changelog=true`, the changelog read once at the first request that asks, `include_changelog=false` an empty list in the same shape (keksdose's shell needed 20 bytes, not 62,700). `name` is the endpoint's — the operation id `<name>_<path>_get` and the summary — and `description` the operation's (`None`: none), 0.35 |

```python
from eifi1_server_kit.version.router import health_router, version_router

app.include_router(health_router(version=__version__), prefix="/api/v1")
app.include_router(version_router(version=__version__, changelog=ROOT / "CHANGELOG.md"), prefix="/api/v1")
```

**The document stays the app's** (0.35). The shapes write into the OpenAPI schema what keksdose's
own models wrote: no description on a schema (the docstrings stay in the code), every field
required in an answer, `HealthResponse.status` without a default. With `name` and `description`
an app keeps its operations as they were, so its generated client types do not move — keksdose's
two routes, the same document to the byte (a test builds both apps and compares them). The
routers come from the submodule, the `fastapi` extra's; `eifi1_server_kit.version` stays layer 1
and does not re-export them:

```python
from eifi1_server_kit.version.router import health_router, version_router

health_router(version=__version__, description=None)  # its /health had no description
version_router(version=__version__, changelog=settings.changelog_path, name="version")  # version_api_v1_version_get
```

keksdose then deletes `adapters/api/version_router.py` and `domain/schemas/version.py`, and keeps
of `domain/schemas/health.py` only `HostInfoResponse`.

### `eifi1_server_kit.request_log`

One line per API request, with nothing of the visitor in it (0.33): Staunlabor's JSON line for
Cloud Logging's log-based metrics, keksdose's redacted query and body, kastlan's access line.
Layer 1, a pure ASGI middleware — not Starlette's `BaseHTTPMiddleware`, which runs the app in a
task of its own (kastlan's MissingGreenlet) and reads a body twice.

```python
app.add_middleware(RequestLogMiddleware, root="/api")  # Staunlabor: JSON on standard output
app.add_middleware(  # keksdose: its logger, the query and (opt-in) a write's body, redacted
    RequestLogMiddleware,
    write=log_lines(logging.getLogger("keksdose.request")),
    query=True,
    body=settings.request_log_body,
    free_text_keys=FREE_TEXT_QUERY_KEYS | {"payee", "memo"},
    unlogged_bodies={"/api/v1/shopping-lists/compare", "/api/v1/articles/search"},
)
app.add_middleware(  # keksdose's own line (0.35): the path, the address, its severity, its switches
    RequestLogMiddleware,
    write=log_lines(logging.getLogger("keksdose.request"), message=access_message),
    enabled=lambda: get_settings().request_log,
    query=True,
    body=lambda: get_settings().request_log_body,
    client=True,
    path=True,
    content_paths={
        "/api/v1/map/tiles/{z}/{x}/{y}.png",
        "/api/v1/notifications/unsubscribe/{token}",
        "/api/v1/notifications/unsubscribe/{token}/all",
    },
    errors=True,
    client_errors=True,
    slow_after=1.0,
    error_severity="raised",
    free_text_keys={"q", "payee", "memo"},
    unlogged_bodies=UNLOGGED_BODY_PATHS,
)
```

| Field | What |
|---|---|
| `route` | The matched route's TEMPLATE (`/api/v1/feedback/{feedback_id}`, also for an included router on FastAPI 0.15x: `route_template(scope)`), never the path as sent — a path can carry an id, a place or a token; `unmatched` (`UNMATCHED`) for a request no route matched |
| `method`, `status` | `OTHER` for a method no route can have; 500 when the app raised before it answered; `CLIENT_CLOSED_REQUEST` (499) when it was cancelled before (0.35: below the table) |
| `severity`, `message` | ERROR for a 5xx, WARNING for a 429, else INFO; `"GET /api/v1/x/{id} 200 12 ms"`. keksdose's rule (0.35) is three options: `client_errors=True` (every 4xx a WARNING), `slow_after=1.0` (a request over a second a WARNING at least), `error_severity="raised"` (an ERROR only when the app raised; a 5xx it answered itself, its 502 for an address service that did not answer, a WARNING) |
| `duration_ms`, `cpu_ms` | The time in the app, and its share of the process's CPU (`CpuShares`: each stretch divided among the requests in flight, so the shares add up to what the instance used) |
| `event`, `cold`, `budget_refused` | `api_request` (`EVENT`), the first request this middleware saw (a fresh instance), a 429 the app answered itself |
| `flags` | `{"cached": ("x-app-cache", "hit")}`: true when the answer carries that header and value (Staunlabor's kept answers) |
| `query` (`query=True`) | `redact_query`: the value of every key in `SECRET_KEYS` (passwords, codes, tokens, `auth`, a typed `query`) or shaped like one (ending in `token`, starting with `wrapped`, holding `password` or `secret`), and of every `free_text_keys` (`FREE_TEXT_QUERY_KEYS`: `q`, `search`), is `***`; the rest as it came |
| `body` (`body=True`) | A POST's, PUT's or PATCH's JSON body up to 1 MB, as the route read it (a tee on `receive`: nothing read for the log alone), `redact_body`-ed on parsed JSON and cut at 1,000 characters; otherwise `<N bytes, not JSON>` or `<N bytes, not read>`; `<not logged>` under `unlogged_bodies` (a prefix, slashes squeezed, any case) |
| `path` (`path=True`, 0.35) | The path as sent, which the `message` then names in place of the template (keksdose logs it on purpose). A path under one of `content_paths` — route templates whose segments are content: a map tile's `{z}/{x}/{y}` (a place), an unsubscribe link's `{token}` (a credential) — prints as that template however it is spelt, matched by the template's head (up to its first `{`) as a prefix, slashes squeezed, any case, so a request no route matches cannot print it either; templates under one head part by their literal ends (`…/{token}/all` apart from `…/{token}`). A control character prints as `%XX` |
| `client` (`client=True`, 0.35) | The address the request came from (the ASGI server's peer; `?` without one) |
| `error` (`errors=True`, 0.35) | The class of the `Exception` the app raised; `log_lines` logs the line with its traceback. A cancel has none |

`root` is the prefix covered (`"/api"`; `None` for every request). `write` takes each line:
`json_lines(stream=None)` (the default: one JSON object per line on standard output, which Cloud
Run parses into `jsonPayload`; a broken stream costs the answer nothing) or `log_lines(logger)`
(the message, then the query and body, at the line's severity; the whole line as the record's
`request_log`); `log_lines(logger, message=access_message)` writes keksdose's shape instead,
`GET /api/v1/x?q=*** -> 200 12.3ms client=203.0.113.7 err=RuntimeError body={…}`. `enabled`,
`query`, `body` and `client` are `Switch`es: a bool, or a function read on every request
(keksdose's settings, which its tests flip with the cache cleared); `enabled` off passes the
request through with no line. **By default no address, no path, no header, no identifier**: the
privacy policy names what the log holds, and the per-address budget's key is the limiter's.
`client=True` and `path=True` are for an app whose policy names them (keksdose's). The error
handlers (`errors`, `unhandled_errors=True`) name a crash's route by the same template.

**A cancel is no server error** (0.35). A `BaseException` that is no `Exception` — the
`asyncio.CancelledError` of a client that hung up or a server that stops, a `KeyboardInterrupt` —
writes the line of a request its client never got an answer to: `CLIENT_CLOSED_REQUEST` (499), or
the status of an answer that had started; rated as a request that did not raise (INFO, unless it
was slower than `slow_after` or an answered status says otherwise; `client_errors` passes a 499
by), with no `error` and so no traceback; then it goes on. `MetricsMiddleware` counts it the same
way. Before 0.35 such a request was a `500` at ERROR.

### `eifi1_server_kit.metrics`

OpenTelemetry metrics, **pushed** over OTLP/HTTP (0.34, round C of the kit inventory): keksdose's
`infrastructure/metrics.py`, its generic part — the request, job and database instruments every
app has, and the hooks for an app's own. The `otel` extra (`eifi1-server-kit[otel]`: the SDK and
its OTLP/HTTP exporter); without it the module's import names the extra. Push, not a `/metrics`
endpoint: a Cloud Run instance has no address to scrape and scales to zero, so the SDK exports
every `metrics_export_interval_seconds` — to the local collector (`127.0.0.1:4318`, keksdose's
`dev-obs.sh`, or a collector sidecar), to Grafana Cloud's gateway with a token header, to a VPS.

**Off by default, and in tests**: nothing starts unless `<APP>_METRICS_ENABLED=true` and an
exporter is set, so a checkout and a test suite never start an exporter thread or reach the
network. Every recording is a no-op while off and **never raises**.

```python
class Settings(BaseSettings, DatabaseSettings, MetricsSettings):  # KEKSDOSE_METRICS_ENABLED, …
    model_config = SettingsConfigDict(env_prefix="KEKSDOSE_")


def create_app() -> FastAPI:
    app = FastAPI(lifespan=lifespan)
    app.state.database = Database(settings, hide_parameters=deployed)
    instrument_engine(app.state.database.engine)  # timed once metrics are live; free while off
    app.add_middleware(RequestLogMiddleware)
    app.add_middleware(MetricsMiddleware)  # last: the outermost, it times everything
    return app


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    setup_metrics(settings, namespace="keksdose")
    scheduler.start()
    register_scheduler(scheduler)  # an in-process scheduler only (APScheduler on a laptop or VPS)
    try:
        yield
    finally:
        register_scheduler(None)
        await asyncio.to_thread(shutdown_metrics)  # the last export blocks; Cloud Run allows ~10 s
```

| Setting (`MetricsSettings`) | Default | What |
|---|---|---|
| `metrics_enabled` | `False` | The switch |
| `metrics_otlp_endpoint` | `http://127.0.0.1:4318/v1/metrics` | The whole URL, `/v1/metrics` included (Grafana Cloud: `https://otlp-gateway-<region>.grafana.net/otlp/v1/metrics`); blank exports nowhere |
| `metrics_otlp_headers` | `""` | `k=v,k2=v2`, a `SecretStr` from Secret Manager; each value percent-decoded (`parse_otlp_headers`: Grafana Cloud's `Authorization=Basic%20…` sent literally is a 401 that looks like a bad token) |
| `metrics_export_interval_seconds` | `30` | How often it pushes |
| `metrics_console_export` | `False` | Every export on standard output too: a look without a collector |
| `metrics_service_name` | `""` | `service.name`; blank is `<namespace>-api` (a one-shot job's `<namespace>-jobs`); set, it wins |
| `metrics_environment` | `"dev"` | `deployment.environment` |
| `metrics_db_enabled` | `True` | `instrument_engine`'s timing and pool gauges |

`setup_metrics(settings, *, namespace, service_name=None, instance_id=None, reader=None)` answers
whether metrics are live (idempotent). `namespace` (`[a-z][a-z0-9_]*`) is `service.namespace` and
the prefix of the kit's job and database names, so keksdose's keep theirs; `service.instance.id`
is `<hostname>-<pid>` (N instances push the same series; without distinct ids the backend rejects
them as duplicates); `reader` replaces the exporters (a test's). `flush_metrics()` exports now,
`metrics_enabled()` asks, `shutdown_metrics()` exports a last time and forgets the engine and the
scheduler it was handed. **The kit's provider is not OpenTelemetry's global one** (keksdose set
it): FastAPI 0.15x records its own `http.server.request.duration` and `http.server.active_requests`
through a configured global provider — the same names in other buckets and units, every request
counted twice. An app that configures the global provider for something else switches FastAPI's
on as well: then `FastAPI(telemetry={"metrics": False})`.

| Metric | Kind | Labels | From |
|---|---|---|---|
| `http.server.request.duration` | histogram, s (`HTTP_BUCKETS`, six boundaries) | `http.request.method`, `http.route` | `MetricsMiddleware` |
| `http.server.requests` | counter | the same, `http.response.status_code` | `MetricsMiddleware` |
| `http.server.active_requests` | up-down counter | `http.request.method` | `MetricsMiddleware` |
| `http.server.exceptions` | counter | `exception.type` | `MetricsMiddleware` |
| `<ns>.job.runs` | counter | `job_name`, `outcome` (`ok`, `error`; `missed`) | `track_job`; `record_missed_job` |
| `<ns>.job.duration` | histogram, s (`JOB_BUCKETS`) | `job_name` | `track_job`; `record_missed_job` (0 s) |
| `<ns>.job.last_success.timestamp` | gauge, s | `job_name` | `track_job`: alert on its AGE — nothing else notices work that stopped |
| `<ns>.scheduler.up`, `<ns>.scheduler.next_run.timestamp` | gauges | —, `job_name` | `register_scheduler` |
| `<ns>.db.query.duration` | histogram, s (`DB_BUCKETS`) | `operation` (`select`, `insert`, `update`, `delete`, `other`) | `instrument_engine` |
| `<ns>.db.pool.connections` | gauge | `state` (`in_use`, `idle`, `overflow`, never below 0) | `instrument_engine` |

**The route label** is the matched TEMPLATE, read as the request log reads it (`route_template`,
so an included router's prefix is there on FastAPI 0.15x too), `unmatched` when no route matched,
and the method `OTHER` for one no route can have (`request_log.method_label`): a scanner moves the
counts, never the number of series. Latency is not split by status (that multiplies the
histogram's series for a percentile nobody reads); the status is on the counter. A client gone
before the answer is `CLIENT_CLOSED_REQUEST` (499), not a 5xx; a cancel after the answer started
keeps its status — as the request log's line has it (0.35).

**Jobs**: `async with track_job("fx_refresh") as run:` measures one run and raises what it
raises; afterwards `run` (`TrackedJob`) holds `outcome`, `seconds` and `error` for the app's own
receipt (keksdose's `job_runs`). A cancelled run is not counted. **A run the scheduler dropped**
(0.35) never starts, so `track_job` cannot see it: `record_missed_job(name)` counts it as
`outcome="missed"`, from the app's APScheduler listener —
`scheduler.add_listener(lambda event: record_missed_job(event.job_id), EVENT_JOB_MISSED)` —
with a duration of 0 s (the histogram's count stays the counter's) and the last success left
alone; without it a misfire's one trace is a warning in the log. **A process that runs one job and
exits** (a Cloud Run Job) runs inside `with one_shot_metrics(settings, namespace=…, job=name):` —
`<namespace>-jobs`, a STABLE `service.instance.id` `job:<name>` (a fresh one per run would mint a
series per run), and the last export on the way out, raised or not: the run is over long before
the periodic export fires. Such a counter reads `1 … 1 … 1`: query it with `max_over_time`, never
`increase`.

**An app's own metrics** are declared once, in its metrics module, with their whole names — the
domain stays in the app:

```python
AI_CALLS = Counter("keksdose.ai.calls", description="Model calls by kind and outcome")
AI_DURATION = Histogram("keksdose.ai.duration", unit="s", buckets=(0.5, 1, 2, 5, 10, 20, 30, 60, 120))
QUEUED = UpDownCounter("keksdose.push.queued")
FX_AGE = Gauge("keksdose.fx_rates.age", lambda: [({}, rates_age_seconds())], unit="s")
PRODUCT = SnapshotGauges({"keksdose.users.total": ("", "Registered users (excl. demo)")})

AI_CALLS.add(1, {"kind": "invoice", "outcome": "ok"})  # a no-op while off; never raises
PRODUCT.publish({"keksdose.users.total": [({"verified": "true"}, 12.0)]})  # the product job's
```

Each is created on the meter when metrics go live. A `Gauge`'s callback runs on the exporter's
thread and one that raises reports nothing that time; `SnapshotGauges.publish` replaces the whole
snapshot in one swap (never an empty one between) and drops a name outside its catalogue with a
warning. A name declared twice, or a count's unit `"1"`, is a `ValueError`. The sign-in funnel is
three lines on the account layer's hook (`AuthHooks.observe`, 0.32):

```python
AUTH_EVENTS = Counter("keksdose.auth.events", description="Sign-in funnel by event and outcome")


def observe(event: AuthEvent, outcome: str) -> None:
    AUTH_EVENTS.add(1, {"event": str(event), "outcome": outcome})
```

**Cardinality and the two traps.** Label with the route template, never the path; never with a
user, an address, a tenant or an invoice; every label a small, enumerable set. A count's unit is
`""`, never `"1"` (Prometheus appends `_ratio` to a unit-"1" gauge); no label is named `job` or
`instance` — Prometheus's target labels, from the resource, win the collision (hence `job_name`).
**On Cloud Run with CPU throttling** the exporter's thread has CPU only while a request is in
flight: a quiet service's series show gaps, not zeros.

**In an app's tests**, `capture_metrics(namespace)` sets metrics up on an in-memory reader (no
thread, no network) and shuts them down after; `points(name, attributes)` answers the matching
data points (`value`, or a histogram's `count` and `sum`), `names()` every metric with one:

```python
with capture_metrics("keksdose") as captured:
    await client.get("/api/v1/budgets")
assert captured.points("http.server.requests", {"http.route": "/api/v1/budgets"})[0].value == 1
```

**Per app** (round C; Marcel's rule: every app runs on Cloud Run, so the generic part is for all):

* **keksdose** deletes from `infrastructure/metrics.py` the setup (`_build_readers`,
  `_parse_headers`, `setup_metrics`, `flush_metrics`, `shutdown_metrics`, `enabled`,
  `_never_raises`), `MetricsMiddleware` and `_HTTP_METHODS`, the job, scheduler and database
  instruments with their callbacks (`_record_job`, `register_scheduler`, `instrument_engine`,
  `_record_query`, `_observe_*`, `_POOL_STATES`) and the snapshot mechanism
  (`publish_product_snapshot`), and its eight `metrics_*` settings (`MetricsSettings` reads the
  same `KEKSDOSE_METRICS_*` variables; `email.py` and `dev_switch.py` keep reading
  `metrics_environment`). It keeps the domain: `PRICE_BOOK`, `ai_cost_usd`, the `record_ai_call`,
  `record_import`, `record_sync`, `record_auth_event`, `record_email`, `record_share_event`,
  `record_bot_visit`, `record_push_send`, `record_ui_usage` and `record_product_collect` helpers
  over `Counter`/`Histogram` declarations of the same names, and `PRODUCT_GAUGES` as a
  `SnapshotGauges`. It calls `setup_metrics(settings, namespace="keksdose")` in the lifespan,
  `app.add_middleware(MetricsMiddleware)`, `instrument_engine(_engine)` in `database.py`,
  `register_scheduler`, `async with track_job(job_id) as run:` inside its own `track_job` (the
  durable receipt from `run`), `record_missed_job(event.job_id)` in `scheduler._on_job_missed`
  (0.35; its `metrics.record_missed_job` over the kit's private `_record_job` goes) and `with one_shot_metrics(settings, namespace="keksdose",
  job=args.name):` in `jobs.py` (its `_job_settings` override goes: `keksdose-jobs` is the
  default). Its tests' reader fixtures become `capture_metrics("keksdose")`. Changes it sees: the
  route label comes from `route_template`, so FastAPI 0.137+'s included routers keep their prefix
  — the reason for its FastAPI ceiling (the `http.route` label) is gone; the global provider is
  no longer set; a statement's operation is its first word after any whitespace (`SELECT\n…` was
  `other`); `metrics_otlp_headers` is a `SecretStr`. The metric names, labels, units and buckets
  are its own, so its dashboards and alerts read on unchanged.
* **Kurvenschmiede** has no metrics today and deletes nothing. It adds the `otel` extra and
  `MetricsSettings`, calls `setup_metrics(settings, namespace="kurvenschmiede")`,
  `MetricsMiddleware`, `instrument_engine` on its engine and `track_job` around each ops route's
  job, and points `KURVENSCHMIEDE_METRICS_OTLP_ENDPOINT` at an OTLP backend (Grafana Cloud as
  keksdose, or a collector sidecar).
* **Staunlabor** counts its API from the request log's lines with Cloud Logging's log-based
  metrics (`deploy/grafana/create-log-metrics.sh`): latency and requests by route, CPU share,
  cold starts. It needs nothing of this to keep them. With an OTLP backend it would call the same
  four as Kurvenschmiede (`namespace="staunlabor"`) and could drop `staunlabor_api_latency` and
  `staunlabor_api_requests`; the CPU share, the cold start and Cloud Run's own refusals stay
  log-based.
* **kastlan** (paused) would add `register_scheduler` for its local APScheduler and `track_job`
  in its job registry.

### `eifi1_server_kit.assistant`

The help assistant (0.34, round C of the kit inventory, B9): keksdose's (live #208, its data half
#304, the ledger of audit F-18) and kastlan's port of it, as one package. Ask a question, get an
answer about the APP and the screen that holds it — from a help corpus the app generates from its
own frontend, through a model behind a port, within daily ceilings, the turns stored in the app's
tables and their cost in its usage ledger. Layer 1 and layer 2, no FastAPI, no database: the routes
are `assistant.router` (the **`fastapi` extra**), Gemini is `assistant.gemini` (the **`gemini`
extra**, `google-genai>=1.0`, nothing else needs it), the fakes `assistant.testing`.

**The app keeps its configuration**: the corpus file and the script's extractors (its nav, its
settings catalogue, its tours), the system prompts (what the app is, the JSON it answers with), the
refusal sentences per reason, the model id, its region and its prices, the limits' values, its data
tools and the gate that grants them, its tables, RLS and company scope, and its own routes beside
the kit's (keksdose's `PUT /assistant/data-consent`, its admin transcripts).

| Area | Names |
|---|---|
| The corpus | `HelpCorpus(document, *, default_locale="en", tuning=None, tour_query=None)`, `.from_file(path or package data)`; `.locale_of` (exact, then by language both ways — `de-CH` finds keksdose's `de`, `de` finds kastlan's `de-CH` — then the default, resolved before the cache), `.topics(locale)` (a missing title or body reads the default locale's), `.topic(id, locale)`, `.ids`, `.index_lines(locale, *, links=True)`, `.search(query, locale, limit=6)`, `.informative_tokens`, `.tokenize`; `Topic` (`link`: `?focus=<anchor>` for a card, `?<tour_query>=<tour_id>` for a tour when set; `roles`); `SearchTuning` (keksdose's weights the default; kastlan's `short_tokens`, `kind_weights`, `infix_min`, `drop_common_tokens`); `fold`; `CORPUS_VERSION` |
| The corpus script (`assistant.corpus_build`) | `lookup`, `keyword_list(…, sep=",")` (kastlan `sep=None`), `first_prose`, `prose_for` (`PROSE_SUFFIXES`), `require_yield` (an extractor's floor), `corpus_document(topics, *, locales, built_from=None, require_titles=True)` (refuses a duplicate id, a topic without id/kind/route, a missing title), `render_corpus(…, sort_keys=True)`, `corpus_main(build, out, *, script, argv=None, sort_keys=True)` (writes, or `--check` answers 1 when stale) |
| The model port | `AssistantModel` (`model_name`, `generative`, `answer(*, question, history, locale, toolkit)`), `AssistantAnswer`, `Turn(role, body)`, `AssistantModelError(…, tokens=)`, `ToolsRanError` (the tool calls, headlines and screen of a failure after tools ran), `UNAVAILABLE_MODEL`, `Tokens`; `CorpusAssistant(corpus, *, texts, excerpt=first_chars(400), is_data_question=None, pick_tool=None)` (no model: the best hit sharing a distinctive word; with the app's data rule, the refusal and the screen, or its picked tool's headline), `first_sentences(2)` (kastlan's excerpt), `CORPUS_MODEL` |
| The prompt | `AssistantPrompts(system, system_with_tools=None, no_data_notes={})` (the app's), `build_prompt(corpus, question, history, locale, *, note, context_topics=5, index_links=True)`, `no_data_note`, `answer_from_reply` (a topic the corpus lacks is dropped, an empty answer is not answered), `coerce_json_object` |
| Data tools | `ToolSpec[C](name, description, parameters, topic_id, run)`, `Toolkit[C]` (`.granted(specs, access, context, *, isolate=None)`: none when refused, the reason either way; `.run` keeps only the declared, coerced arguments, a failed tool is a result, a name outside the grant is "unknown tool"; `isolate` wraps each run — keksdose's savepoint), `DataAccess(allowed, reason)`, `ToolOutcome` (`as_log()`), `coerce_arguments`, `NO_TOOLS` |
| Tokens and cost | `ModelCall(kind, provider, model, outcome, duration_s, input_tokens, output_tokens)` (what an adapter reports to the app's metrics), `RecordCall`; `PriceBook(prices, *, fallback=(0, 0) or a callable, today=None)` (`ModelPrice(since, per_mtok_input, per_mtok_output)` steps oldest first; `.per_mtok(model, *, on=None)`, `.cost_usd(input, output, *, model, on=None)`: an ESTIMATE at list prices, each call at its model on its day) |
| Ports | `AssistantStore` (`threads(user_id, *, limit)`, `thread(id)`, `messages(thread)`, `recent(thread, *, limit)`, `open_thread`, `add_message(thread, NewMessage, *, user_id, at)` — moves `last_message_at` —, `delete_thread`; flushes, never commits), `AssistantLedger` (`record(UsageEntry)`, `questions_since`, `data_questions_since`, `demo_questions_since`), `ExpiringAssistantStore` (`delete_threads_idle_since`); the rows read as `AssistantThreadRecord` / `AssistantMessageRecord`; `ThreadId` (`UUID \| int`), `ROLE_USER` / `ROLE_ASSISTANT` (`USER`, `ASSISTANT`; a row's role is read in any case) |
| The service | `AssistantService(store, ledger, model, corpus, *, enabled, limits, texts, wire, now, fill_empty_answers=True, coded_refusals=True, log_model_failures=True)` (the three switches 0.35: off, keksdose's empty answer stored as the model gave it, its refusals answered `{"detail"}` alone, and a failing model answered from the corpus without a WARNING): `status(user, **extra)` (`ai` only into an `AssistantStatus`), `offered(user)` (0.35: the switch is on and a demo session allowed — the status's `enabled`, for an app's `status_extra`), `remaining` (-1 unbounded), `used_today`, `demo_used_today`, `data_used_today`, `threads`, `thread` (somebody else's is 404), `messages`, `delete_thread`, `ask(user, *, question, locale, thread_id=None, toolkit=NO_TOOLS)` → `AskResult(thread, question, answer)`; `link_for` (builds `wire.link`), `message_out`, `thread_out`, `detail_out`, `ask_out`; `AssistantUser(id, is_demo, roles)`, `AssistantLimits` (`daily` 40, `demo_daily` 5, `demo_total` 200, `allow_demo`, `history_turns` 6, `threads_listed` 50, `subject_chars` 120; 0 is no ceiling); `transcript_for` (the "ask a person" handoff, `HANDOFF_TURNS` 10), `delete_expired_conversations(store, *, keep, now)` |
| Texts | `AssistantTexts` (keksdose's sentences in en/de/fr/it, picked with `mail.pick`; `refusals` by reason, the app's), `DEFAULT_TEXTS` |
| Wire shapes | keksdose's, names and fields: `AssistantAsk` (`question` 1–500, `locale` "en"), `AssistantLink(topic_id, title, route, tour_id)`, `AssistantMessageOut` (`role`, `link`, `data_question`, `used_data`, `tools_used`, `answered`), `AssistantThreadRow`, `AssistantThreadDetail` (flat, with `messages`), `AssistantThreadsResponse` (`{threads}`), `AssistantAskResponse` (`{thread, question, answer}`), `AssistantStatus` (`enabled`, `remaining`, `limit`, `ai`) on `AssistantStatusBase` (0.35: the three without `ai`, for a client that never had it), `AssistantWire` (an app's subclasses: one id type, its status fields; 0.35: `ask_body`, the body `POST /ask` reads — keksdose's `locale` holds 8 characters —, `link`, the class `link_for` builds, so the app's own description of it is the document's — its `message` re-declares `link: <the app's link> | None = None` too, or the document's message still points at the kit's class —, and a `status` on `AssistantStatusBase`), `MAX_QUESTION` |
| Refusals | `AssistantError(code, *, limit=None, coded=True)`: `assistant_disabled` 404, `assistant_not_found` 404, `assistant_empty_question` 400, `assistant_demo_refused` 403, `assistant_quota` 429 (`limit` on the answer) — answered by `install_contract_error_handlers`; `coded=False` (0.35, the service's `coded_refusals=False`) answers the sentence alone and keeps the code on the exception |
| Routes (`assistant.router`) | `AssistantDeps(service=, user=, toolkit=, status_extra=, guards=(), ask_guards=(), thread_id_type=uuid.UUID, wire=, locale_max_length=10, operations=AssistantOperations(), after_status=None)` — 0.35: `locale_max_length=None` takes the thread's `?locale=` of any length (keksdose's); `toolkit` may answer, instead of a `Toolkit`, a function of the validated body (a `wire.ask_body`) answering one, for tools that need the question (keksdose's headlines in the ask's `locale`; not a dependency on the body, which FastAPI would validate once per reader, listing a malformed body's errors as often); a `status_extra` field that answers only while the feature is offered asks `service.offered(user)`; `operations` holds the five routes' `AssistantOperation(name, description=None)` — the operation id `<name>_<path>_<method>`, the summary and the description, the kit's by default (`status`, `list_threads`, `read_thread`, `ask`, `delete_thread`); `after_status` is the app's own router, with no prefix or tags of its own, put right after `GET /status` under the kit's prefix, tags and `guards` (keksdose's `PUT /data-consent`). `assistant_router(deps, *, prefix="/assistant", tags=("assistant",))` → a `DeferredRouter` (built at once with an `after_status`): `GET /status` (answers while off), `GET /threads`, `GET /threads/{id}?locale=`, `POST /ask?thread_id=` (201; the sign-in, the body, the switch — 401, 422, then 404, keksdose's order, 0.35; the switch came first —, then `ask_guards` — the billing gate —, then the app's `toolkit`), `DELETE /threads/{id}` (204) |
| Gemini (`assistant.gemini`) | `GeminiAssistant(corpus, prompts, *, model, location, project=None, client=None, max_output_tokens=800, timeout_s=30, thinking_budget=0, tool_rounds=2, calls_per_round=3, context_topics=5, index_links=True, record=None, kind="assistant")`: keyless `genai.Client(vertexai=True, …)` built on first use; a turn without tools is one JSON request, a truncated, empty or unreadable reply an `AssistantModelError` with its tokens; with `system_with_tools` and a granted toolkit, the function-calling loop (the last round without tools; a round's turn cut to its answered calls, thought signatures kept); one `ModelCall` per request to `record`; `usage_tokens(response)` (thinking tokens bill as output) |
| Testing (`assistant.testing`) | `InMemoryAssistantStore(*, int_ids=False, demo_users=())` (both ports; `entries` is the ledger), `ScriptedAssistant(script=[answers or exceptions])` (`calls`: what reached the model) |

```python
CORPUS = HelpCorpus.from_file(resources.files("keksdose.domain.data").joinpath("help_corpus.json"))
PRICES = PriceBook(KEKSDOSE_PRICES, fallback=lambda: (settings.ai_cost_usd_per_mtok_input, settings.ai_cost_usd_per_mtok_output))


def assistant_model() -> AssistantModel:
    if settings.assistant_model_provider != "vertex":
        return CorpusAssistant(CORPUS, texts=TEXTS, is_data_question=is_data_question, pick_tool=pick_tool)
    return GeminiAssistant(
        CORPUS, PROMPTS, model=settings.assistant_model_name, location=settings.vertex_location,
        project=settings.invoice_vertex_project or None, thinking_budget=settings.assistant_thinking_budget,
        tool_rounds=settings.assistant_tool_rounds, record=lambda call: metrics.record_ai_call(**asdict(call)),
    )


async def assistant_service(session: DbSession) -> AssistantService:
    store = SqlAssistantStore(session)  # the app's, over its three tables
    return AssistantService(store, store, assistant_model(), CORPUS, enabled=settings.assistant_enabled,
                            limits=AssistantLimits(daily=settings.assistant_daily_limit, …), texts=TEXTS, wire=WIRE)


mount(app, assistant_router(AssistantDeps(
    service=assistant_service, user=assistant_user, toolkit=assistant_toolkit,
    ask_guards=(refuse_lapsed,), status_extra=data_status, wire=WIRE,
    operations=OPERATIONS, after_status=consent_router,  # keksdose's document, 0.35
)), prefix="/api/v1")
install_contract_error_handlers(app)
```

**Where the two apps differed, and what the kit does.** Both corpora were checked against the
apps' own code: over ~2,900 queries (every topic's title, a keyword and a phrase of its body, in
every locale) the kit's search ranks keksdose's 84 topics and kastlan's 102 exactly as each app's
own does, and `render_corpus` writes both files byte for byte.

| | keksdose | kastlan | The kit |
|---|---|---|---|
| Search | substring tokens, no stopword cut | word-start under 5 characters, common tokens dropped, `qr` kept, tours × 0.75 | keksdose's by default, kastlan's as `SearchTuning` |
| Locales | corpus by language (`de`) | corpus by tag (`de-CH`) | either, both ways |
| Links | `?focus=` on settings cards; a tour's `tour_id` beside its route | `?focus=` on any card, `?tour=` in the href, role-gated topics | `?focus=` on any anchor (the same for keksdose's), `tour_query="tour"` for kastlan, `roles` honoured in `link_for` |
| Index line | `id \| title \| link` | `id \| title` | `index_links=True`, kastlan may pass `False` |
| Wire | `route`/`tour_id`, `USER`, `{threads}`, flat detail, UUIDs | `href`/`tour`, `user`, a bare list, `{thread, messages}`, ints | keksdose's; ids `UUID \| int`; kastlan's client moves with the ui-kit chat part |
| Status | `enabled`, `remaining` (-1), `limit`, `data_*` | `enabled`, `ai`, nullable counters | keksdose's plus `ai`; `data_*` through `status_extra`; a status on `AssistantStatusBase` answers without `ai` (0.35) |
| Counting | the usage ledger (a deleted thread gives nothing back) | its stored questions | the ledger port; kastlan may answer it from its messages, keeping its hole |
| A 0 ceiling | none | blocks everything | none (keksdose) |
| The reply's `answered` | true when omitted | false when omitted | true when omitted, false for an empty answer |
| Model failure | any exception → the search, tokens kept, a metric and no log line | only its provider error; a bug is a 500 | any exception, logged by class only; `log_model_failures=False` logs nothing (0.35) |
| An empty answer | stored empty | `NO_ANSWER` | `texts.no_match`, not answered; `fill_empty_answers=False` stores it empty (0.35) |
| A refusal | `{"detail"}` (`HTTPException`) | its own | `{"detail", "code"}` (and `limit`); `coded_refusals=False` answers `{"detail"}` (0.35) |
| The locale | the ask body's 8 characters, the thread's `?locale=` any | — | 10 and 10; `wire.ask_body` and `locale_max_length=None` keep keksdose's (0.35) |
| The document | its endpoints' names and docstrings, `/data-consent` after `/status`, its `AssistantLink`'s description | — | the kit's names and descriptions; `operations`, `after_status` and `wire.link` keep keksdose's (0.35) |
| `POST /ask` while off | 401 unsigned, 422 malformed, then 404 | — | the same (0.35; the switch answered first before) |
| System prompt | first content (no tools), `system_instruction` (tools) | `system_instruction` | `system_instruction` on both paths |
| Commit | flushes | the service commits | flushes; the app's session commits |
| Retention | none | 90 days, daily | `delete_expired_conversations`, opt-in |

**Per app** (Marcel 2026-12-01: kastlan follows keksdose's, so a second app needs it):

* **keksdose** deletes `domain/services/help_corpus_service.py` (one `HelpCorpus.from_file` on its
  package data), from `scripts/build_help_corpus.py` the helpers (`read` stays; `lookup`,
  `keyword_list`, `first_prose`, `prose_for`, the yields as `require_yield`, `main` as
  `corpus_main(build, OUT_PATH, script=…)`; its extractors, `REPORT_TABS`, `EXTRA_PAGES`,
  `PAGE_NAMESPACES`, `PAGE_PROSE_KEYS` and the gated groups and tours stay), from
  `adapters/external/assistant_provider.py` everything but its prompts, its
  `NO_DATA_REASONS` (as `no_data_notes`), its refusal sentences (as `AssistantTexts.refusals`)
  and the fake's rules (`is_data_question`, `_TOOL_ROUTES` as `pick_tool`) — `AssistantAnswer`,
  `ToolsRanError`, the protocol, `build_prompt`, `_best_relevant`, `FakeAssistantProvider`,
  `VertexAssistantProvider` and its loop helpers, `_from_model_json`, the override pair (a test
  passes `ScriptedAssistant` through the service dependency) —, from `assistant_service.py`
  everything but its admin reads (`admin_recent_threads`, `thread_count`, `unanswered_count`,
  `admin_unanswered`) and `data_access_for` (its gate, which calls `service.data_used_today`),
  from `assistant_tools.py` the mechanism (`DataAccess`, `ToolSpec`, `ToolOutcome`,
  `coerce_arguments`, `run_tool`, `ToolKit`, `NO_TOOLS`, `toolkit_for`, `declarations`; the six
  tools, `ToolContext`, the reasons, `access_for` and `opt_in_refused` stay, and `toolkit_for`
  becomes `Toolkit.granted(TOOL_SPECS, access, ctx, isolate=lambda c: c.session.begin_nested())`),
  from `infrastructure/metrics.py` `ModelPrice`, `price_per_mtok` and `ai_cost_usd`'s arithmetic
  (`PRICE_BOOK`'s prices stay, as a `PriceBook`), and from `assistant_router.py` the five routes
  (`/data-consent` stays). Its `assistant_threads`/`messages`/`usage` tables stay; it writes
  `SqlAssistantStore` over them (both ports). It subclasses the five wire models to keep
  `string` ids in its generated client, and `AssistantStatusBase` for its `data_*` fields (no
  `ai`). Changes it sees: the no-tools request sends the system prompt as `system_instruction`;
  `remaining` stays -1 for no ceiling; a thread's `last_message_at` is its answer's time (its own
  was the question's). The rest it keeps with the 0.35 options: `fill_empty_answers=False` (an
  empty answer stored empty), `coded_refusals=False` (its refusals `{"detail"}` alone),
  `log_model_failures=False` (its metric and no log line), `locale_max_length=None` (the thread
  detail's `locale` of any length), its `AssistantAsk` as `wire.ask_body` (the ask's `locale` held
  to 8), its `AssistantLink` as `wire.link`, its endpoints' names and docstrings as `operations`,
  `PUT /data-consent` as `after_status` and a toolkit answering a function of the body (its tools'
  headlines in the ask's `locale`); its `status_extra` asks `service.offered(user)`.
* **kastlan** (paused) deletes `help_corpus_service.py` (`HelpCorpus(…, default_locale="de-CH",
  tour_query="tour", tuning=SearchTuning(short_tokens={"qr"}, kind_weights={"tour": 0.75},
  infix_min=5, drop_common_tokens=True))`), `assistant_provider.py` (its `SYSTEM_PROMPT` as
  `AssistantPrompts(system=…)`, `NO_ANSWER` as `AssistantTexts(no_match=…)`,
  `CorpusAssistant(…, excerpt=first_sentences(2))` and `GeminiAssistant(…,
  location=settings.assistant_location, index_links=False)`), `assistant_service.py` (its retention
  job calls `delete_expired_conversations`), `assistant_router.py` (`thread_id_type=int`,
  `user=` its `require_staff` as an `AssistantUser` with its roles, its billing gate in
  `ask_guards`), and the helpers of `scripts/build_help_corpus.py` (`render_corpus(…,
  sort_keys=False)` keeps its file as it is). Its store implements both ports — best with a usage
  ledger table, else counting its question rows. Its frontend moves to keksdose's wire (or to the
  ui-kit chat part).

## Installing it in an app

Apps depend on a **published** version — the wheel attached to a tagged GitHub Release, whose hash `uv.lock` pins —
never on a path outside their repository (a build must not need anything beside it):

```sh
uv add "eifi1-server-kit @ https://github.com/Eifi1/server-kit/releases/download/v0.38.0/eifi1_server_kit-0.38.0-py3-none-any.whl"
```

With the image guard, the Resend client, the Paddle client, a router, the sync stamping (`[sync]`, 0.15), a cloud object store (`[gcs]`, `[s3]`, 0.26) the account layer's passkeys and ready tables (`[passkeys]`, `[sql]`, 0.29, with `[fastapi]`) its ready signer and hasher (`[jwt]`, `[bcrypt]`, 0.30) or its two-factor seal and encryption at rest (`[seal]`, 0.32 and 0.34), name the extra: `"eifi1-server-kit[billing,fastapi,images,mail] @ https://…/eifi1_server_kit-<version>-py3-none-any.whl"` (kastlan `[billing,fastapi,images,mail,sync]`, keksdose `[billing,fastapi,images]`, Kurvenschmiede `[billing,fastapi,mail]`). uv writes the two halves apart: the dependency with its extras in `[project] dependencies`, the wheel's URL in `[tool.uv.sources]`:

```toml
[project]
dependencies = ["eifi1-server-kit[billing,fastapi,images]"]

[tool.uv.sources]
eifi1-server-kit = { url = "https://github.com/Eifi1/server-kit/releases/download/v0.38.0/eifi1_server_kit-0.38.0-py3-none-any.whl" }
```

**Moving to a new release** (kastlan's 0.51 adoption): edit the URL in `[tool.uv.sources]` —
the tag and the file name both carry the version — and lock that one package:

```sh
uv lock --upgrade-package eifi1-server-kit   # uv.lock: the new version and the new wheel's hash
uv sync
```

Not a second `uv add "eifi1-server-kit… @ <new url>"`: it writes the dependency line again
from the command, so the extras the command names are merged into the app's (uv 0.12.22
turned `[billing,fastapi]` into `[billing,fastapi,mail]` for a `[mail]` copied from another
app's line) and an app ends up installing what it never asked for. The URL edit leaves the
extras exactly as the app wrote them.

The RELEASE WHEEL, not a `git+https` source: slim images (`python:3.14-slim`) have no git
binary, so uv cannot fetch a git source inside a Docker build (keksdose's finding). Each
tag `v*` runs `.github/workflows/release.yml`, which builds the wheel with the full gate and
attaches it to the GitHub Release; uv.lock pins its hash. To try a change locally without
touching an app's `pyproject.toml` or `uv.lock`, run its suite with the kit overlaid:
`uv run --with-editable ../server-kit pytest`. Editable, not `--with ../server-kit`: uv
caches the wheel it builds from a path until the kit's `pyproject.toml` changes, so an edit
made after the first run would not be what gets tested (Kurvenschmiede's S6).

## The dependency audit

Every backend's gate blocks on **high and critical** advisories, as the ui-kit's
`npm audit --audit-level=high` does, and prints the rest (0.21, `eifi1_server_kit.dependency_audit`;
Marcel, 2026-11-04: the gates harmonized). From the directory of the app's `uv.lock`:

```sh
uv run --no-sync python -I -m eifi1_server_kit.dependency_audit
uv run --no-sync python -I -m eifi1_server_kit.dependency_audit --ignore-until-fixed GHSA-xxxx-xxxx-xxxx="dev only, no fix yet"
```

| Exit | Means |
|---|---|
| `0` | nothing high or critical; each moderate or low finding printed as one `audit: warning` line (id, package, severity, fixed in) |
| `1` | a high or critical finding (`audit: BLOCKS …`), or one whose severity is published nowhere — counted as high, its id printed |
| `2` | the audit could not be read or the tool is broken: no `uv audit` (uv ≥ 0.12), a preview flag uv no longer knows, uv's own failure, a report of another shape — or a bad flag. Never a pass (an unreachable OSV is not this: its findings count as high, `1`) |

It runs `uv audit --locked` over the whole lock — runtime, extras, the dev groups — and looks
each finding up on OSV under its id and aliases: GitHub's rating first (what npm audit reads),
else the highest CVSS v3 score, 7.0 and up high. A quarantined project blocks; an archived or
deprecated one prints a line. Standard library only, so it needs no extra.

**An exception is the app's, never an edit of the kit**: `--ignore-until-fixed ID=reason`,
repeatable, the reason required (exit `2` without one) and printed on every run. uv leaves
the advisory out only while no fixed version exists, so it blocks again the day a fix ships.
It replaces `pip-audit` in each app's `check:security:backend`, which failed on any severity;
the [Dependabot check before a push](#the-dependency-check-before-a-push) stays beside it.

## The dependency check before a push

Dependabot, locally (0.33, `eifi1_server_kit.dependency_check`): keksdose's
`scripts/check-dependencies.py` of 2026-10-16, which Kurvenschmiede, Staunlabor, kastlan and this
repository copied and let drift, as one module, each app's differences in its `pyproject.toml`
(Marcel, 2026-12-01: the apps' Python tooling lives in the kit). The app's pre-push hook runs it
from its uv project with the app's own Python, which has the kit and `tomllib`:

```sh
uv run --directory backend --frozen python -I -m eifi1_server_kit.dependency_check </dev/null || exit 1
```

| Exit | Means |
|---|---|
| `0` | no open Dependabot alert, or each one already fixed on this branch; offline, without `gh` or without its login, a warning and a pass (the gate's audits need no GitHub). `SKIP_DEPENDENCY_CHECK=1` skips the whole check |
| `1` | an open alert this branch does not fix, listed with its severity, summary, fixed-in version and link |
| `2` | the configuration cannot be read (a key it does not know, a value of another shape, no `pyproject.toml`), or a bad flag — never a pass |

**The alerts** are one `gh api` call. GitHub files an alert against the default branch's
lockfiles, so the push carrying a fix used to be blocked by the alert it fixes (keksdose,
2026-10-23: 52 of them). An alert passes when the lockfile nearest its manifest in this checkout
(`package-lock.json` for npm, `uv.lock` for pip; a workspace's `frontend/package.json` resolves in
the root's lockfile) holds every copy of the package at or past the first patched version, or no
longer holds it — kastlan's rule (npm only) and keksdose's (both ecosystems, fixed paths) as one.
A lockfile that cannot be read never counts as fixed.

**The report** never blocks: `npm outdated` in each npm project, with `--workspaces
--include-workspace-root` where its `package.json` names workspaces, and `uv pip list --outdated`
for the direct dependencies — `[project] dependencies`, the extras (new: the copies left them
out) and every dependency group. A major is left out as Dependabot's semver-major ignore reads it
(the first number, so a 0.x minor is an update); npm's newest within the current major is still a
line. A tool without an answer is a warning, never "current".

**The configuration** is a table rather than flags, so the hook's line is the same in every app
and each hold keeps its reason beside it:

```toml
[tool.eifi1-server-kit.dependency-check]
repo = "Eifi1/kastlan"   # default: the checkout's GitHub repository, as gh resolves {owner}/{repo}
npm = [".", "frontend"]  # npm projects from the repository's top; default "." when it has a package.json

[tool.eifi1-server-kit.dependency-check.holds]
"@eifi1/ui-kit" = "*"    # never proposed: adopted in kit rounds, not as a bump
fastapi = "0.137"        # the first version NOT to propose (while the app is below it)
```

**Moving an app onto it** — the kit does not edit the apps; each does this in its next round.
`repo` needs no line anywhere: every checkout has one GitHub remote, which gh resolves.

| App | Deletes | Its pre-push hook instead | Its `pyproject.toml` gains |
|---|---|---|---|
| keksdose | `scripts/check-dependencies.py` | `uv run --directory backend --frozen python -I -m eifi1_server_kit.dependency_check </dev/null \|\| exit 1` in `.husky/pre-push` (was the system `python3`, which has no kit) | `backend/pyproject.toml`: `holds` `fastapi = "0.137"`, `"@eifi1/ui-kit" = "*"`, `jsdom = "30.1"`, their reasons as comments |
| Kurvenschmiede | `scripts/check-dependencies.py` | the same line in `.husky/pre-push` (was `… python -I ../scripts/check-dependencies.py`) | `backend/pyproject.toml`: `holds` `"@eifi1/ui-kit" = "*"` |
| Staunlabor | `scripts/check-dependencies.py` | the same line in `.husky/pre-push` | `backend/pyproject.toml`: `holds` `"@eifi1/ui-kit" = "*"` |
| kastlan | `scripts/check-dependencies.py` | `uv run --frozen python -I -m eifi1_server_kit.dependency_check </dev/null \|\| exit 1` in `.husky/pre-push` (was the system `python3`) | `pyproject.toml`: `npm = [".", "frontend"]` (two projects, no workspaces); `holds` `"@eifi1/ui-kit" = "*"`, `eifi1-server-kit = "*"` |
| server-kit | `scripts/check-dependencies.py` (done in 0.33) | `.githooks/pre-push`: `uv run --quiet --no-sync python -I -m eifi1_server_kit.dependency_check` | nothing |

## Adopting layer 1

The same pattern in each app — the app keeps its models, queries, auth and routes:

```python
from eifi1_server_kit import feedback as kit


class FeedbackCreate(kit.FeedbackCreate):
    attachment_url_policy = kit.AttachmentUrlPolicy(kit.UUID32_SHA12_KEY_PATTERN)  # the app's own keys


# PATCH /feedback/{id}
try:
    kit.reject_manual_crash(payload.category)  # 422 before the lookup
    row = await load_visible(feedback_id)  # app query, RLS, 404
    plan = kit.plan_update(
        status=row.status,
        body=row.body,
        changes=payload.model_dump(exclude_unset=True),
        is_admin=is_admin(actor),
        is_author=row.user_id == actor.id,
    )
except kit.FeedbackError as exc:  # 422 / 403, the app may remap
    raise HTTPException(exc.status_code, str(exc)) from exc
for name, value in plan.changes.items():
    setattr(row, name, value)
```

Every app reads an upload with `read_capped_upload` and checks it with `check_upload`;
then, per app:

- **keksdose** (the source): swap its rule code for the imports, keep its key
  (`SHA12_KEY_PATTERN`), take the three fixes (screenshot URL check, `\Z` anchors, rework
  pictures purged on erasure) and keep its limiter order. Its dev#510 guard is the kit's
  `ensure_decodable_image` (the `images` extra) — the same check, raising `NotAnImageError`
  instead of an `HTTPException`.
- **kastlan**: `UUID32_SHA12_KEY_PATTERN`, `is_admin` from its maintainer role set,
  `FeedbackResponse` subclassed with `company_id` / `user_name`.
- **Kurvenschmiede**: its own key string (no `jpeg`), `stamp_identity`, `limiter.hit()`
  in place of `take()` (`None` instead of `0.0` when allowed), and
  `require_utf8_text=True` on `check_upload` / `sniffed_type` / `is_plain_text` to keep its
  UTF-8 rule for text (the kit's default since 0.2.0 is keksdose's: declared `text/plain`
  without NUL, any encoding).

### The refusals

Every kit refusal is a plain exception carrying the contract's status as `status_code`,
and most are `ValueError`s. keksdose (`main.py:166`) and Kurvenschmiede (`main.py:193`)
answer every uncaught `ValueError` with a 400 — so a kit refusal that got past an
endpoint's own `except` came out as 400 instead of 403, 415 or 422, and nothing said so.
One call while building the app closes that:

```python
from eifi1_server_kit.errors import install_contract_error_handlers

install_contract_error_handlers(app)  # FastAPI or Starlette; before, after or without a ValueError handler
```

On FastAPI it also answers every validation 422 without the request's values (0.17.0,
[above](#eifi1_server_kiterrors)) unless the app has its own `RequestValidationError` handler.

Starlette picks a handler along the exception's MRO, so `FeedbackForbiddenError` reaches
the `FeedbackError` handler before the `ValueError` one, whichever was registered first;
an endpoint's own `except` still comes before both (Kurvenschmiede's 404 for a foreign row
stays its own).

- **keksdose**: call it in `create_app` beside `_value_error_to_400`; the routers'
  `except FeedbackError` / `except UploadRejectedError` mappings become optional.
- **Kurvenschmiede**: the same, beside its `_value_error_to_400`; keep `_refused` where an
  endpoint answers differently from the contract.
- **kastlan**: maps its refusals through `DomainError` (`main.py:112`) and may keep doing
  so for the kit's; it has no `ValueError` handler, so a kit refusal nobody caught is a 500
  there — the installer turns that into the contract's status too.

### Behaviour changes on switching over

Two caps are Kurvenschmiede's, now everyone's, and keksdose had neither:

- **`body` ≤ 50 000 characters** (`MAX_BODY_LENGTH`) on create AND on update. A rework
  PATCH sends the whole body with the round appended, so a rework on an already long report
  now answers 422 where it used to be stored. An app that needs more re-declares `body` on
  its `FeedbackCreate` / `FeedbackUpdate` subclass.
- **`context` ≤ 8 KB of JSON** (`MAX_CONTEXT_SIZE`, measured by `context_size`) on create.
  The ten keys fit in a fraction of it, but `url` carries the whole address, so a page with a
  huge query string could have its report refused with a 422. The ui-kit will cap the
  context URL client-side; until an app runs that version, `max_context_size = None` on its
  subclass lifts the cap. The crash payload is unaffected — `CrashReportCreate` truncates
  every field, it never refuses.

## Adopting layer 2

The feedback routes become the kit's (server-services §4.4). Each app writes two adapters
over its own session and store, one actor dependency and its demo guard factory, then
includes the kit's router where its own was; its models, migrations (no schema change),
guards and extra routes stay:

```python
from eifi1_server_kit.errors import install_contract_error_handlers
from eifi1_server_kit.feedback.router import FeedbackDeps, feedback_router
from eifi1_server_kit.limiter import FeedbackLimiters

router = feedback_router(
    FeedbackDeps(
        actor=feedback_actor,  # User -> FeedbackActor (is_admin, is_demo, display_name)
        repository=feedback_repository,  # FeedbackRepository on the request's session
        storage=feedback_storage,  # AttachmentStorage over the app's store
        demo_guard=not_in_the_demo,  # the app's factory around refuse_demo
        admin_guard=require_role(UserRole.ADMIN),  # the app's own guard and 403
        policy=FEEDBACK_ATTACHMENTS,  # == FeedbackCreate.attachment_url_policy
        create_model=FeedbackCreate,
    )
)
app.include_router(router, prefix="/api/v1")  # the app's own extra routes after it
app.state.feedback_limiters = FeedbackLimiters()  # in create_app
install_contract_error_handlers(app)
```

Run `feedback.testing`'s `check_repository` and `check_storage` once against the adapters
on the test database, and `check_round_trip` over the app's client; keep a wiring test per
route and the app's own variations. Then, per app:

- **keksdose** (`[billing,fastapi,images]`): the repository's `get` ignores the viewer
  (`session.get`), `add` and `apply` flush, `urls_named_except` is `id NOT IN`; the
  repository dependency takes `Depends(db_session)`, the session `commit_boundary`
  commits. `decode_images=True`. The support door charges the same window through
  `throttle_upload(request.app.state.feedback_limiters.upload, user.id)`.
  `_anonymise_feedback` calls `erase_author`, prefixes `feedback/` and hands the keys to
  its after-commit purge. Visible: the identity stamp; `Content-Disposition` on every
  download.
- **kastlan** (`[billing,fastapi,images,mail]`): the repository commits after a flush only
  when its `commit` flag is on, and only the router's dependency sets it — the erasure
  builds it with the flag off and stays one commit. `foreign_row="forbidden"`,
  `decode_images=True`; the admin guard is `require_role(*ADMIN_ONLY)`. Its `GET
  /feedback/counts` and `GET /feedback/{feedback_id}` are included after the kit's
  router. On the wire: no `Location`, no `user_name`, the address in the inbox only.
- **Kurvenschmiede** (`[billing,fastapi,mail]`): `get` is `visible_by_id` for the viewer,
  `add` claims the named uploads, `apply` hangs a rework's files as the actor's, clears
  the attachment rows when the erasure nulls the URL columns and writes through
  `save(session, row, actor=…)`; the storage keeps its sweep and HMAC.
  `foreign_row="not_found"`, `require_utf8_text=True`; `{row_id}` becomes
  `{feedback_id}`. Its feedback loop files through `FeedbackService(…).create(first_admin,
  payload)`, and the erasure ignores the keys (files go by report).

The 429's sentence becomes keksdose's (`THROTTLED_DETAIL`) in kastlan and Kurvenschmiede;
the inbox's 403 stays each app's own guard's.

## Adopting the account layer

The account routes become the kit's (auth §12, 0.29). The first app on them, Staunlabor,
showed what an app still writes, in this order.

**1. The extras.** `sql` (the tables and stores, SQLAlchemy's asyncio extension), `fastapi`
(the routers), `passkeys` (py_webauthn), `mail` (Resend), and since 0.30 `jwt` and `bcrypt`
(the ready signer and hasher; leave one out when the app keeps its own). The database driver
and Alembic are the app's:

```toml
dependencies = [
    "eifi1-server-kit[bcrypt,fastapi,jwt,mail,passkeys,sql]",
    "asyncpg",  # the app's driver; the kit names none
    "alembic",  # the migrations are the app's
]
```

**2. The models** are the mixins on the app's own declarative base, whose `MetaData` names
every constraint (the mixins leave them unnamed, so the models and the migrations agree):

```python
class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


class User(AccountColumns, Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('ADMIN', 'MEMBER', 'REVIEWER')", name="role"),)


class UserSession(SessionColumns, Base):
    __tablename__ = "user_sessions"


# OneTimeToken, Invitation, Passkey, SpentChallenge and AdminAction alike.
```

The roles are `AccountPolicy`'s names, upper case (`admin_role="ADMIN"`,
`default_role="MEMBER"`), and so are the contract suites' defaults since 0.30. An account
table with another name sets `__accounts_table__`. Every column is 0.29's schema, the admin
log's group columns included (NULL in an app without groups), and so is the index on
`one_time_tokens.user_id` beside the unique `(user_id, kind)`.

**3. Alembic.** `env.py` hands the kit's hook to autogenerate:

```python
from eifi1_server_kit.auth.sql import alembic_render_item

context.configure(connection=connection, target_metadata=Base.metadata, render_item=alembic_render_item)
```

Without it, `alembic revision --autogenerate` writes the kit's instant type by its module path
and imports nothing for it (`eifi1_server_kit.auth.sql._UtcDateTime()` in 0.29), and the
revision fails; with it, `sa.DateTime(timezone=True)`, the `timestamptz` the database holds,
so the revision needs nothing of the kit. Hold the migrations to the models with a test that
runs `alembic upgrade head` on an empty database and asks Alembic's `compare_metadata` for
the differences (`[]`), as Staunlabor's `tests/api/test_migrations.py` does — since 0.33 the
kit's [`database.testing`](#eifi1_server_kitdatabasetesting) plugin has the database
(`postgres_empty_database`) and the comparison (`schema_differences`).

**4. The unit of work** is one session per request, committed when the route returned and
rolled back when it raised, and it MUST be function-scoped. Since 0.33 it is the kit's
([`database`](#eifi1_server_kitdatabase)):

```python
from eifi1_server_kit.database import Database
from eifi1_server_kit.database.dependencies import RequestSession  # Depends(…, scope="function")

app.state.database = Database(settings, hide_parameters=deployed)  # in create_app; disposed in the lifespan
```

A `yield` dependency's default scope (`"request"`) ends AFTER the response is sent, so a
commit that fails there comes too late: the client was already told 201 for an account that
is not there (keksdose met it as Starlette's "response already started"). Function-scoped,
the commit ends with the route, and its failure is the answer's 500 (`scope=` needs a FastAPI
that has it: the kit's dev lock, 0.157, and Staunlabor's, 0.162, do). The kit's stores flush
and never commit, and `SqlAfterCommit` sends the mails from that commit and drops them on a
rollback. Staunlabor holds the order with a test (the kit's `tests/test_database.py` holds
`RequestSession` to it too):

```python
async def test_a_commit_that_fails_is_the_answer_s_500_and_writes_nothing(accounts, session, monkeypatch):
    async def refuse(_self: AsyncSession) -> None:
        raise RuntimeError("the database went away at the commit")

    # As a server answers: the 500 is sent, and the exception goes to its log.
    transport = ASGITransport(app=accounts._transport.app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with monkeypatch.context() as patch:
            patch.setattr(AsyncSession, "commit", refuse)
            response = await register(client, FIRST_ADMIN)
    assert response.status_code == 500
    assert await session.scalar(select(func.count()).select_from(User)) == 0
```

**5. The stores, the signer and the hasher, mounted.** Each store is a dependency on the
request's session; the signer and the hasher are the kit's (0.30):

```python
async def users(session: RequestSession) -> SqlUserStore[User]:
    return SqlUserStore(session, User)


# sessions, links (SqlOneTimeTokenStore), invitations, passkeys
# (SqlPasskeyStore(session, Passkey, SpentChallenge)), admin_log and after_commit
# (SqlAfterCommit(session)) alike.

deps = AuthDeps(
    users=users,
    sessions=sessions,
    tokens=links,
    invitations=invitations,
    log=admin_log,
    after_commit=after_commit,
    passkeys=passkeys,
    signer=JwtSigner(settings.jwt_secret),  # HS256, a str or a SecretStr
    hasher=BcryptHasher(settings.bcrypt_rounds),  # 12 by default; a suite passes 4
    mailer=mailer,
    mail_backend=settings.mail_backend,
    policy=AccountPolicy(
        app="<app>",
        app_name="<App>",
        links=AccountLinks(base_url=settings.app_base_url),
        contact=settings.contact_email,
        bootstrap=parse_env_list(settings.registration_allowlist) or None,
    ),
    relying_party=RelyingParty(rp_id=settings.webauthn_rp_id, rp_name="<App>", origins=(site_origin,)),
    client_address=caller_address(get_settings, edge_header="x-<app>-edge"),  # limiter's, 0.33
)
budget = [Depends(limit_account_request)]  # the app's own per-address budget, below
app.include_router(auth_router(deps), prefix="/api/v1", dependencies=budget)
app.include_router(invitations_admin_router(deps), prefix="/api/v1", dependencies=budget)
install_account_layer(app, deps)  # 0.32: the app's own import-time routers' account
app.state.auth_limiters = AuthLimiters()
install_contract_error_handlers(app)
```

An app's own routers are made when their module is imported, before `deps` exist, so they
cannot call `current_user(deps)`. They depend on the kit's placeholders instead —
`Annotated[User, Depends(app_current_user)]`, `app_admin`, `app_account_service` — which
`install_account_layer(app, deps)` binds (0.32). The feedback router's actor is one of them:
`FeedbackDeps(actor=app_feedback_actor, …)`. Write it that way, not as a closure over
`current_user(deps)` in a factory: under `from __future__ import annotations` FastAPI resolves
a route's annotations in the module's globals, the closure's dependency is not there, and the
routes drop out of `app.openapi()` without a word (Staunlabor's pilot). The placeholders take
the kit's bearer scheme themselves, so a route on them declares it in `app.openapi()` as the
kit's routes do (Kurvenschmiede's S1). The install binds them through the app's
`dependency_overrides`: a test guard that asserts the shared app carries no overrides compares
against the install's own (`app.dependency_overrides` right after `install_account_layer`),
not an empty mapping (Kurvenschmiede's S2).

Run `auth.testing`'s contract suites (`check_user_store`, `check_session_store`, …) once
against the stores on the test database.

**The test app** waits on nothing real. Since 0.31 every reset request holds its answer to
`answer_floor` (3 s on the real clock), so the app's test `AuthDeps` pass a `sleep` that returns
at once, as the kit's own test world does (it records the waits), or the test policy sets
`answer_floor=timedelta(0)`:

```python
async def no_wait(seconds: float) -> None:
    waits.append(seconds)


deps = replace(production_deps, sleep=no_wait)  # or AccountPolicy(..., answer_floor=timedelta(0))
```

A test of the floor itself passes a fake `timer` too, which its fake `sleep` moves on (the
kit's `tests/auth/test_reset_timing.py`).

**The budget in front.** The kit limits what it must (sign-in, sign-up, every anonymous
redemption, the refresh, every password check) and nothing else: `GET /auth/me`, the
sessions list, `POST /auth/passkey/login/begin` and the admin's list have no window of the
kit's ("—" in the table above). Every route is public, so an app puts its own per-address
budget in front of all of them with `include_router(..., dependencies=[...])`, which runs
before the kit's windows; its 429 answers through `install_contract_error_handlers`.

**6. The boot checks.** Refuse to start a deployment anybody could take over; on a laptop,
warn:

```python
def check_deployment(settings: Settings) -> None:
    deployed = is_deployed(settings.app_base_url)  # Cloud Run, or a public origin
    problems = secret_problems(settings.jwt_secret, name="<APP>_JWT_SECRET")
    if not rp_id_fits(settings.webauthn_rp_id, settings.app_base_url):
        problems.append("<APP>_WEBAUTHN_RP_ID is neither the site's host nor a suffix of it")
    if deployed and not parse_env_list(settings.registration_allowlist):
        problems.append("<APP>_REGISTRATION_ALLOWLIST is empty: whoever signs up first is the admin")
    check_startup(problems, deployed=deployed)  # refuses a deployment, warns on a laptop
```

`secret_problems`, `is_deployed` and `check_startup` are `eifi1_server_kit.settings`' (the
last two since 0.33), `rp_id_fits` `auth.passkeys`' (0.30). keksdose's gate counts only this
machine as a laptop and an empty URL as one (its `app_base_url_is_remote`): since 0.35 that is
`is_deployed(settings.app_base_url, local_origins="this_machine", blank_url="local")`, which
`check_startup` and its engine's `hide_parameters` both read; `settings.app_base_url_is_remote`
can return it, and its table in `test_jwt_secret_gate.py` passes unchanged. Beyond the table, two
kinds of answer move towards "deployed": Cloud Run's variables count besides the URL (a Cloud Run
job set up without `KEKSDOSE_APP_BASE_URL` read as a laptop, so its engine printed a failed
statement's values; `environ={}` keeps the URL alone), and a URL set without its scheme
(`keksdose.app`), which keksdose's reading called a laptop, is a deployment. Three move towards a
laptop, which keksdose's exact `localhost`, `127.0.0.1`, `0.0.0.0` and `::1` called a deployment: a
name under `.localhost` (`http://app.localhost:5174`), any other loopback address
(`http://127.0.0.2:8000`) and `::` (`http://[::]:8000`) — reached from this machine alone like
those four (RFC 6761 for `.localhost`), so a placeholder secret there is no more exposed than
before. `RelyingParty` itself only warns about an origin that does not fit (0.30), and builds
all the same: the browser refuses the ceremony anyway. So on a laptop whose page does not fit
(the dev server opened over the LAN) an app does better to ask `rp_id_fits` first and pass
neither `passkeys` nor `relying_party`: the passkey routes stay unmounted rather than fail in the
browser, and the password works.

**7. The daily jobs: pruning and the due erasures.** Nothing in a request deletes an ended
session, an expired link, an invitation never taken up or a spent challenge. Left alone, an
ended session keeps its IP address and User-Agent for ever, which the privacy policy has to
answer for; and an `after_days` deletion's mail promises a day. **Schedule both before the
first deploy of the account routes, and name the retention (30 days) in the privacy policy.**

`account_jobs_router` (`auth.jobs`, 0.31) is the scheduler's side: `POST /ops/accounts/daily`
runs the due erasures, then the prune, behind the app's jobs token
([`jobs`](#eifi1_server_kitjobs), `X-Jobs-Token`); `/prune` and `/erase-due` run one each. The
kit fixes the retention (`ACCOUNT_ROWS_RETENTION`, 30 days; `retention=` for another), the
order and the answer; the app hands it the two jobs, because the transactions are its own:

```python
async def prune(before: datetime) -> AccountPrune:
    async with sessions() as session, session.begin():
        return await prune_account_rows(
            before=before,
            sessions=SqlSessionStore(session, UserSession),
            passkeys=SqlPasskeyStore(session, Passkey, SpentChallenge),
            links=SqlOneTimeTokenStore(session, OneTimeToken),
            invitations=SqlInvitationStore(session, Invitation),
        )


async def erase_due() -> ErasureRun:  # after_days only; leave it out in operator mode
    async with sessions() as session:
        ids = await SqlRosterStore(session, User).deletion_requested()
    return await erase_due_accounts(ids, erase_one)  # erase_one: see erase_due_accounts


async def sweep_uploads(before: datetime) -> int:  # with feedback.sql's uploads
    async with sessions() as session, session.begin():
        storage = SqlAttachmentStorage(
            session, Upload, objects=store, reports=Feedback, replies=Reply, comments=Comment
        )
        swept = await storage.prune(before=before)
    await purge_objects(store, [storage.object_key(key) for key in swept.keys], reason="upload_sweep")
    return swept.uploads


app.include_router(
    account_jobs_router(
        AccountJobsDeps(
            token=lambda: get_settings().jobs_token, prune=prune, erase_due=erase_due, sweep_uploads=sweep_uploads
        )
    ),
    prefix="/api/v1",
)
```

The daily call runs the due erasures, the prune, then the upload sweep (uploads nothing named
for a day, `UPLOAD_WAIT`): a file `purge_objects` spared because it was written in the last
minutes (0.31, on by default) ends there.

Then one Cloud Scheduler HTTP job, once a day (03:30 Europe/Zurich, say), `POST
https://<host>/api/v1/ops/accounts/daily` with the header `X-Jobs-Token` from Secret Manager —
as kastlan's and Kurvenschmiede's daily jobs already run. A one-off run clears the backlog of
the day it runs and no more: the rows keep coming with every sign-in.

A table kept longer than the others gets its own call to its store's `prune(before=…)`. A
`before` that has not passed is refused: a row that expires later is still in use. "Passed"
is by `now=`, the kit's clock unless given, so an app's test with a frozen clock hands it on.

## Adopting the feedback and translation review tables

The `sql` extra also ships the tables behind layer 2's feedback and translation review
(`eifi1_server_kit.feedback.sql`, `eifi1_server_kit.translation_review.sql`), so an app that
mounts `feedback_router` and `translation_review_router` writes no store of its own. The
recipe is the account layer's:

1. **Models from the mixins**, on the app's declarative base with its naming convention:
   `class Feedback(FeedbackColumns, Base): __tablename__ = "feedback"`, likewise the reply,
   comment, vote and attachment tables and `TranslationReviewColumns`. Every foreign key to an
   account follows `__accounts_table__` (default `"users"`), every key to a report follows
   `__feedback_table__` (default `"feedback"`); set them once on a mixin of your own when your
   tables are called otherwise. A subclass that needs table arguments of its own adds them to
   the mixin's: `__table_args__ = (*FeedbackAttachmentColumns.table_args(), ...)`.
2. **Alembic**: add the tables to your next migration; `alembic_render_item` from
   `eifi1_server_kit.auth.sql` renders their `UtcDateTime` columns as plain
   `sa.DateTime(timezone=True)`.
3. **The stores**, on the request's session, handed to `FeedbackDeps` and
   `TranslationReviewDeps`: `SqlFeedbackRepository`, `SqlFeedbackReplyStore`,
   `SqlFeedbackCommentStore`, `SqlFeedbackVoteStore`, `SqlPeopleLookup`, `SqlAttachmentStorage`
   (the database half; the bytes stay in the app's `ObjectStore`), and
   `SqlTranslationReviewStore(session, TranslationReview, accounts=User)`. Pass `uploads=` where
   the docstrings say so: a writer may then name only a file they uploaded.
4. **The checks**: run `feedback.testing`'s and `translation_review.testing`'s contract suites
   against your stores, as `tests/sql_tables.py` does here; on PostgreSQL too if you can, as
   `tests/test_sql_on_postgresql.py` shows (opt-in through `EIFI1_TEST_POSTGRES_URL`).

5. **The erasure's files** (0.32): set `AuthHooks.purge_files`, or an erased person's files
   stay in the store (the erasure logs a WARNING). The keys it is handed count what the
   reports name, not the uploads: ask `SqlAttachmentStorage.keys_in_use(keys)` on a session
   of its own (the hook runs after the commit) and purge the rest, so the same bytes another
   person uploaded and has not filed yet keep their object:

   ```python
   async def purge_files(keys: Sequence[str]) -> None:
       async with sessions() as session:
           storage = SqlAttachmentStorage(session, Upload, objects=store, reports=Feedback)
           held = await storage.keys_in_use(keys)
       await purge_objects(store, [storage.object_key(k) for k in keys if k not in held], reason="erasure")
   ```

What stays the app's: sealing a column (override it with your own type), a tenant's row
filter, and the mails a reply or a comment sends (the stores fire the ports' notices; the app's
`FeedbackAlerts` words and sends them).

## Adopting billing layer 2

The billing routes, the webhook, the operator's plans, the tables and the notice job's loop
become the kit's (0.34; the previous section). Each app keeps its catalogue, its seam
(`billing_client()` / `provider_client()`), its gate and choke points, its row creation
(`new_row`, `create_row`, the trial's start), its usage counts, its notice words and its
deletion's cancellation. Then, per app:

- **keksdose**: deletes `adapters/api/billing_router.py` (both routers; `gcp_billing_router`
  is another thing), `billing_service`'s `overview`, `EventTable`, `payer_row_for`,
  `apply_event`, `receive_webhook` and `_payer_id`, `admin_router`'s `set_user_plan` and
  `list_plans`, `admin_user_actions_service.set_plan`, and `billing_notice_service.send_due`'s
  loop. It calls instead the three routers on `BillingDeps(sold=SOLD,
  default_currency=CURRENCY, demo_guard=not_in_the_demo, …)` (the example above), a
  `plan_target` that answers its 404 and the demo's 409 and `answer={"user_id": …}` with
  `plan_change_model=AdminSetPlanResponse`, a `plan_changed` hook that writes its richer
  audit when `grant.changed` (from `grant.before` and `grant.after`), and
  `send_billing_notices(SqlBillingNoticeStore(session, Subscription), payer_of, send,
  settings=…)` with its `notice_mail`. Models: `Subscription(SubscriptionColumns,
  UserPayerColumn, Base)` and `BillingEvent(BillingEventColumns, Base)` — Alembic finds
  nothing to change. On the wire: the row-less answers (overview 404, switch 409, portal
  409, a checkout going on) become 503 `billing_not_configured`, a path no payer takes (every
  account but a demo has its row); the plan change's unknown plan is the coded 422
  `billing_plan_not_sold`; its operation id is `change_plan` (was `set_user_plan`); the
  webhook's 400 has no body and is logged.
- **Kurvenschmiede**: deletes `adapters/api/billing_router.py`, `billing_service`'s
  `overview`, `currency_of` (→ the `currency` hook), `checkout_custom_data_for`,
  `EventTable`, `payer_row_for`, `apply_event` and `change_plan` (→ `grant_plan`, with its
  `audit_service.record(…, detail=grant.detail())` in `plan_changed`), `admin_router`'s
  `change_plan` and `list_plans`, and `billing_notice_service.send_due`'s loop (the claim
  comes with the store). Its `payer` dependency answers a `MEMBER` or `ADMIN` person and
  refuses a reviewer with its 404 "No subscription for this account"; `client=lambda:
  billing_service.provider_client()` keeps the tests' seam. Models: one migration widens
  `subscriptions.status`, `.source`, `.provider` and `billing_events.provider` from
  `VARCHAR(16)` to `VARCHAR(20)` (the kit's test pins exactly these four). On the wire: the
  overview gets its `response_model` (the generated types gain `BillingOverview`, the body
  is the same); `GET /billing/plans` is the payer's (a reviewer's 404); the overview's
  currency is the subscription's once it pays (an EUR subscriber reading `de-CH` sees EUR,
  §12.18); the webhook's 404 for off or another provider carries its code.
- **kastlan** (paused on 0.25; at its unpause): deletes `billing_router.py`,
  `billing_webhook_router.py`, `BillingService`'s `overview`, `standing`, `checkout`, the
  switch, `portal`, `cancel`, `resume` and `set_plan`, `EventTable`, `find_payer_row`,
  `apply_event`, `KastlanBillingStatus` and `KastlanPlanOut` (→ `BillingStatusWithStanding`,
  `PayerPlanOut`), and `send_billing_notices`' loop. `BillingDeps(viewer=require_staff,
  payer=<the company admin>, standing=<staff, None for a demo, manages_billing for an admin>,
  payer_prefix="company", record_buyer=True, in_app_cancel=True, mark_current_plan=True,
  webhook_subscriptions=<the store on its system session>, events=<likewise>)`, the hooks'
  `usage` (`EntitlementService.usage`) and `buyer_name` (its active-member lookup), and
  `billing_admin_router(deps, prefix="/platform")` with `plan_path="/companies/{company_id}/plan"`
  and a target without an address. Models: a migration to the mixins (its dates are naive,
  its status and source enum types, its ids `String(100)`, its names its own); the stores
  write aware instants. On the wire: a demo with billing off is 403 `demo_refused` (was
  404); the two shapes' component names change; a checkout sends the admin's language to a
  hosted checkout; a row on a plan the catalogue lost is 503 (was the default plan); an event
  whose company has no row falls back to the subscription id.

## Adopting encryption at rest

`eifi1_server_kit.at_rest` (0.34) is Kurvenschmiede's encryption lifted, so it moves with no data
migration; kastlan moves with one run of the rotation; keksdose has nothing to move. Per app, what
it deletes and what it calls instead (the apps are not edited by the kit):

**Kurvenschmiede** — no data migration: the envelope, the associated data, the setting's format
(`KURVENSCHMIEDE_DATA_KEYS`, unchanged) and the keyed digest (with `label=b"kurvenschmiede/"`) are
its own, byte for byte.

* `infrastructure/encryption.py` goes: `KeyRing`, `parse_key_ring`, `generate_key`,
  `keyed_digest`, `seal`, `open_value`, `key_id_of` and both errors are the kit's
  (`ring.seal(…)`, `ring.open(…)`, `ring.keyed_digest(data, "feedback-attachment",
  label=b"kurvenschmiede/")`). `active_ring()` stays, five lines over `key_ring_spec` and an
  `lru_cache`d `parse_key_ring(spec, name="KURVENSCHMIEDE_DATA_KEYS")`.
* `domain/models/encrypted.py` goes: `EncryptedText = partial(at_rest_sql.EncryptedText,
  ring=active_ring)`, likewise the JSON and bytes types; every column declaration stays as it is
  written. `test_every_plaintext_text_column_is_one_somebody_chose` checks against the kit's
  `EncryptedType`.
* `reencrypt.py` becomes `rotation_command(...)` (the module's example): `sealed_columns`,
  `key_id_sql`, `status`, `stale_page`, `write_back`, `reencrypt` and the printing go. The seed's
  refusal of a deployed database may keep `key_id_sql`'s SQL (the header is unchanged) or ask
  `key_status`.
* `Settings.data_keys` is `AtRestSettings`' (a `SecretStr` now); `effective_data_keys` →
  `key_ring_spec`; `data_keys_are_default` and `verify_deployment`'s block → `key_ring_problems(…,
  shipped=(DEV_DATA_KEYS, f"suite:{TEST_DATA_KEY}"))` through `check_startup`;
  `local_run.is_local_database`'s ring half → `key_ring_is_shipped`. Migration 0033 is not touched
  (its own copy of the envelope still opens what the kit seals).
* Behaviour that moves: `DecryptionError` is a `RuntimeError` (was `Exception`; an
  `except DecryptionError` is unchanged); `EncryptedText` takes `str` only (was `str(value)`);
  `column == None` is answered as `IS NULL` instead of refused; a malformed ring entry is named
  by its position, never by its first eight characters; a "new" id over an old key is refused.

**kastlan** (paused; evidence only) — one data migration, run once:

1. `KASTLAN_DATA_KEYS` with a fresh key (`--new-key`), its own Secret Manager secret, through
   `AtRestSettings`. The ring carries the old key as two legacy readers:
   `root = derive_key(settings.totp_seal_key or settings.jwt_secret, info=b"kastlan data at rest v1")`,
   `legacy=[PrefixedAesGcm(b"enc1:", [root]), PrefixedAesGcm(b"KENC1\x00", [root], base64=False)]`.
2. The five columns take the kit's `EncryptedText("bank_accounts.iban", ring=active_ring,
   stored_as="text")`: no schema change, the columns stay `text`, the `enc1:` values read at once.
   Every value is sealed now: kastlan's type passed a value that already began with `enc1:`
   through as it was, so a typed `enc1:…` was stored in the clear and failed to open on the way back.
   The file adapter seals with `ring.seal(data, "file")` and opens with `ring.open(data, "file")`
   (a file's overhead becomes `30 + len(kid)` bytes: `plain_file_size` follows).
3. Run the rotation (`rotation_command`, or `rotate` from the job registry) with a unit of work
   that sets its RLS bypass; walk the files with `ring.is_current(head)`, `ring.open` and
   `ring.seal`. `key_status` counts the `(legacy)` values left; at none, the readers come off and
   the data no longer hangs on `KASTLAN_TOTP_SEAL_KEY` (its "losing that secret now loses the
   files and bank details").
4. Deletes: `infrastructure/at_rest.py` (but the file walk), `encrypt_at_rest.encrypt_values` and
   `check_data_key` → `stored_key_problems` at start (five columns are cheap) and
   `key_ring_problems(…, distinct_from={"KASTLAN_JWT_SECRET": …, "KASTLAN_TOTP_SEAL_KEY": …})`.
   A value still in the clear is refused by the rotation: run the old start-up pass first. The
   Fernet seal on `users.totp_secret` is kastlan's own and stays.

**keksdose** — nothing to move. Its at-rest use is the kit's own box (`auth.seal.SecretBox` under
`b"keksdose.secret_box.v1"`, the "Kit-Box"), sealing `users.totp_secret` and
`totp_pending_secret` with a per-row AAD; it seals no content column on the server (budgets are
end-to-end in the browser). The seal stays as released. If keksdose wants key ids and a re-seal for
its TOTP key (the box can take a new key but no job re-seals, so the old one never safely comes
off), it moves in **two releases**, because the first `ring:v1:` value written is one the release
before cannot open: a rollback to it would lose that account's second factor (0.35).

1. **Release N reads both and still writes `enc:v1:`.** keksdose has no data-key ring yet, so N
   wires four things:

   * **The ring**: a `KEKSDOSE_DATA_KEYS` secret in Secret Manager (its first key from
     `--new-key`, the one N+1 seals with), read through `AtRestSettings` and an `active_ring()`
     (the module's example), with `key_ring_problems(…, name="KEKSDOSE_DATA_KEYS")` in its startup
     check. It goes where the seal is opened, as `KEKSDOSE_TOTP_ENCRYPTION_KEY` does today: the
     Cloud Run service (its 2FA routes), the job execution that runs the rotation, and the migrate
     job only for a release whose migration itself opens or re-seals values. None of the scheduled
     jobs: `job_accounts()` builds a seal but reads its key only to seal or open, which no job
     does. A job that runs the startup check and refuses a missing ring needs it too (today
     `check_startup` runs in the service's lifespan alone).
   * **One seal**: the two `KeksdoseSeal()` in `adapters/api/account_layer.py` (each account
     layer's `secret_seal=`) become ONE module-level `totp_seal = RingSeal(active_ring,
     writes="secret_box")`, the ring carrying the box (`legacy=[SecretBoxFormat(secret_box.box())]`).
     Every value sealed is the box's, which the release before opens with its plain `SecretBox`; a
     `ring:v1:` value opens too. One object, because the guard below holds only when the seal that
     writes and the column list come from the same one.
   * **The column list**, the two TOTP columns **built from the seal**, never written out by hand:

     ```python
     columns = lambda: [
         *sealed_columns(Base.metadata),
         totp_seal.column(User.__table__, "totp_secret", context=lambda key: totp_secret_aad(key[0])),
         totp_seal.column(User.__table__, "totp_pending_secret", context=lambda key: totp_pending_secret_aad(key[0])),
     ]
     ```

   * **A place to run the rotation**, which keksdose lacks: `keksdose/reencrypt.py`, the
     module's example — `raise SystemExit(rotation_command(ring=active_ring, columns=columns, …,
     variable="KEKSDOSE_DATA_KEYS", prog="python -m keksdose.reencrypt"))` — run once per rotation
     as a one-off execution of one of its Cloud Run jobs with the arguments overridden
     (`gcloud run jobs execute <job> --args=…`, with the secret set on that execution's job), or
     `rotate` from its job registry. In N it moves none of the TOTP columns (held back, below): `--status` is how
     keksdose sees their `(legacy)` count before N+1.

   **The guard**: a column whose seal writes `"secret_box"` is held back by `rotate`, in a run and
   a dry run alike — its values stay `enc:v1:`, `Rotation.held_back` names it with the reason, and
   `rotation_command` prints `users.totp_secret  held back: its seal still writes enc:v1: …`.
   `--status` (`key_status`) still counts its values `(legacy)`: the sign that N+1's rotation is
   due. The rest of the list rotates as usual.
2. **Release N+1 writes `ring:v1:`**: the one seal becomes `RingSeal(active_ring)` (`writes="ring"`,
   the default). Rolling back to N still opens what it wrote; from here, N is the oldest release to
   roll back to. The same column list now rotates the box's values: one run of the rotation, and
   nothing else to remember.
3. **Later**: once `key_status` counts no `(legacy)` value in either column, the `SecretBoxFormat`
   comes off the ring; `KEKSDOSE_TOTP_ENCRYPTION_KEY` goes once N is no rollback target (N seals
   with it).

**An emergency rotation in release N** (the box's key leaked, say) is the step to N+1 taken on
purpose: flip the seal to `writes="ring"`, deploy, run the rotation. That release gives up the
rollback to the release before, whose plain box cannot open `ring:v1:`. There is no flag to rotate
past the guard while the seal still writes the box's values: what is written and what the rotation
may do are one decision.

With `writes="secret_box"` and no `SecretBoxFormat` on the ring, sealing raises
`SecretKeyMissingError` (the two-factor routes' 503): nothing is written in another format instead.

## Developing

```sh
uv sync
bash scripts/check.sh      # the audit (high and critical block), ruff, ruff format --check, mypy --strict, ty (prints, never blocks), pytest + coverage, uv build, the API export
```

CI (`.github/workflows/ci.yml`) runs the same script on Python 3.14.

**ty, on trial beside mypy** (0.35): `check.sh` runs Astral's [ty](https://docs.astral.sh/ty/)
(pinned in the dev group, configured in `[tool.ty]`: the same files, Python and environment as
mypy) right after mypy, prints what it finds and never fails on it; mypy `--strict` stays the
gate until Marcel decides whether ty joins it or replaces it. `uv run ty check src` is clean:
where ty and mypy both object to the same deliberate line (a FastAPI route's annotation built
at runtime from the app's model), the line carries both marks, `# type: ignore[valid-type]  #
ty: ignore[invalid-type-form]` — ty honours only its own codes. The findings it lists are the
tests', mostly what mypy's pydantic plugin lets through (`init_typed = false`: a model takes its
lax inputs, `"CHF"` for an enum) and the deliberate misuse marked for mypy alone.

**The audit blocks on high and critical, as the ui-kit's npm audit does**: `check.sh` starts
with the kit's own [dependency audit](#the-dependency-audit), the command every backend's
gate runs; this repository accepts no advisory today.

**Dependencies before a push** (0.13.1, as keksdose's): enable the hook once per clone with
`git config core.hooksPath .githooks`. `.githooks/pre-push` runs the kit's own
[dependency check](#the-dependency-check-before-a-push) (`python -I -m
eifi1_server_kit.dependency_check`, 0.33; no table in `pyproject.toml`): an open Dependabot alert
blocks the push unless the branch already fixes it, and newer minor/patch versions of the direct
dependencies are listed without blocking. Dependabot no longer opens uv version-update PRs;
GitHub Actions keep theirs. `SKIP_DEPENDENCY_CHECK=1` skips it.

**The API export.** The kit's documentation lives in the ui-kit showcase, as its "Server
kit" group (Marcel, 2026-10-07). `scripts/export_api.py` reads the installed package —
each module's `__all__`, the signatures and docstrings as written, the `#:` comments of
constants and fields, enum values, and the `value` of a constant that is a plain number,
string or boolean (0.21) — and writes `dist/server-kit-api.json` (format
`eifi1-server-kit-api`, version 1), with each module's ui-kit contract and the mail layout
rendered over synthetic samples in `en` and `de-CH` — with the words each sample took, and
the samples again under two synthetic `MailBrand`s (0.39), which the showcase's designer
holds its copy of the branded layout to. `check.sh` runs it right after `uv
build`, so every release attaches it beside the wheel and the showcase pins it the same
way. A new public module needs an `__all__` and a line in the exporter's `MODULES`; a test
fails until it has both. Commits follow
Conventional Commits; a release is a tag `v<version>` on `main` with `pyproject.toml`,
`__version__` and `CHANGELOG.md` agreeing (a test pins it).

## License

MIT — see [LICENSE](LICENSE).

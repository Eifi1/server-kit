"""eifi1-server-kit — the backend sibling of ``@eifi1/ui-kit``.

Layer 1: the cross-app contracts as code. Pure functions, Pydantic models and
Starlette middlewares; no database models, no migrations, no sessions, no repositories,
no routes — those stay in each app. Layer 2 (0.9.0, feedback first): services written
once against ports each app implements, with a router factory; still no database
models, sessions or commits — those come with the extras: the ``sql`` extra's tables and
stores (0.29), and since 0.33 the plumbing every app wrote for itself (the database's unit of
work, the routes built once, the request log, the health and version routes). Import from the
submodules:

* :mod:`eifi1_server_kit.auth` — sign-in, sign-up and the account (addresses, the gate,
  names, one-time tokens, session claims, limits, schemas, coded refusals);
* :mod:`eifi1_server_kit.user_admin` — user administration and the account's own
  settings (the admin rules and confirmation levels, the user list's query, the audit
  row, the wire shapes, deletion, the account export, what waits on the admin);
* :mod:`eifi1_server_kit.settings` — one PATCH rule for every settings body, and the
  account's language from the app's offered ones;
* :mod:`eifi1_server_kit.demo` — the demo: its settings, the start's gate, the refusals,
  model R's read-only guard, the throwaway user and its one lifetime, and (0.34) its accounts
  over the account table (``demo.sql``) and the start's route (``demo.router``);
* :mod:`eifi1_server_kit.dev_switch` — the dev switch (local development only): its
  off-by-default flag, the gate that also needs the app's proof of a local run, the
  startup check against production, the body and its validator, and its two routes
  (``dev_switch.router``, 0.33, the ``fastapi`` extra);
* :mod:`eifi1_server_kit.billing` — billing: its settings, the plan catalogue and limits,
  good standing and the read-only gate, the provider's webhooks (signatures, normalised
  events, a pure dispatcher), the wire shapes;
* :mod:`eifi1_server_kit.jobs` — the scheduler's token routes: ``X-Jobs-Token``, its
  setting and its 401; and (0.34) the app's job registry and its one route (``jobs.router``);
* :mod:`eifi1_server_kit.mail` — mail texts per language, one escaped layout as a whole
  document, Resend and console transports, a notification mail's one-click unsubscribe, and
  (0.34) the transport chosen by the app's settings;
* :mod:`eifi1_server_kit.legal` — a change to the terms or the privacy policy (0.22): the
  record that refuses less than 30 days' notice, the in-app list's shape, the kit's mail
  in seven languages, and every active account mailed once; and (0.34) the record of who was
  mailed, the admin's send and the daily send (``legal.service``, ``legal.sql``, ``legal.router``);
* :mod:`eifi1_server_kit.notifications` — notifications: the app's types, the settings
  resource and its PATCH, delivery, quiet hours and the digest's period, a job's mail
  owed until it went, Web Push's shapes and outcomes, the signed unsubscribe token, the
  inbox's shapes, and (0.34) the stored switches with the settings and unsubscribe routes
  (``notifications.sql``, ``notifications.settings_router``);
* :mod:`eifi1_server_kit.feedback` — the feedback contract (schemas, enums, rules,
  crash filing, erasure, attachment URLs), and layer 2: the feedback service behind ports
  each app implements, its routes as ``feedback.router.feedback_router`` (the ``fastapi``
  extra) and the fakes and conformance checks in ``feedback.testing``; and (0.34) the feedback
  loop as a command (``feedback.loop``);
* :mod:`eifi1_server_kit.at_rest` — encryption at rest (0.34): a key ring with ids, the
  setting and its startup gate, the formats an app moves onto it from, and with the ``sql``
  extra the encrypted column types and the rotation job;
* :mod:`eifi1_server_kit.uploads` — what an uploaded file is, by its bytes;
* :mod:`eifi1_server_kit.objects` — where the apps' stored files live (0.26): one object store
  port by the app's own keys, the local disk, Cloud Storage without a key (the ``gcs`` extra)
  and S3 through minio (the ``s3`` extra), every failure an ``OSError``, and a bounded purge
  that never raises;
* :mod:`eifi1_server_kit.limiter` — an in-process sliding-window limiter, and the client's
  address counted from the right of ``X-Forwarded-For``;
* :mod:`eifi1_server_kit.cors` — narrow, credential-free CORS for extra origins;
* :mod:`eifi1_server_kit.translation_review` — the review schemas, key scope and tokens,
  and layer 2 (0.10.0): the review service behind a store port each app implements, its
  routes as ``translation_review.router.translation_review_router`` (the ``fastapi``
  extra) and the fake and conformance checks in ``translation_review.testing``;
* :mod:`eifi1_server_kit.tours` — tour progress on the account (0.15): the wire shapes,
  the merge rule (the later completion wins) and its two coded 422s, and layer 2: the
  service behind a store port each app implements, its routes as
  ``tours.router.tour_progress_router`` (the ``fastapi`` extra), the fake in
  ``tours.testing``, and (0.34) the table and its store (``tours.sql``);
* :mod:`eifi1_server_kit.sync` — local-first sync (0.15): keksdose's ``/sync`` shapes with
  per-change ``rejections``, the latest edit time wins, a knowledge-counter port, paging,
  named scopes (0.16: ``SyncScope``, ``EntityRule``, ``sort_changes``, ``withhold``), and
  the SQLAlchemy stamping in ``sync.mixin`` (the ``sync`` extra); the fake in ``sync.testing``;
* :mod:`eifi1_server_kit.clock` — layer 2's clock, an aware UTC ``datetime``;
* :mod:`eifi1_server_kit.errors` — every kit refusal answered at its contract status;
* :mod:`eifi1_server_kit.app_routes` — the routes built once (0.33, keksdose's cold start): a
  router that records its routes, ``mount`` building each once on the app, and the shared
  dependencies analysed once (the ``fastapi`` extra);
* :mod:`eifi1_server_kit.database` — the app's database (0.33): its settings with the shared
  pool's cap, the engine, a session per request committed function-scoped
  (``database.dependencies``), a job's one connection (the ``sql`` extra);
* :mod:`eifi1_server_kit.version` — the running version, its changelog parsed, and the
  health check (0.33); ``version.router``'s ``GET /health`` and ``GET /version``;
* :mod:`eifi1_server_kit.request_log` — one line per API request with nothing of the visitor
  (0.33): the route's template, the status, the time and the CPU share; the query and a write's
  body redacted, on request;
* :mod:`eifi1_server_kit.metrics` — OpenTelemetry metrics pushed over OTLP (0.34): requests by
  route template, jobs, the database, and the hooks for an app's own (the ``otel`` extra);
* :mod:`eifi1_server_kit.assistant` — the help assistant (0.34): the help corpus and its search,
  the model port with a corpus-only adapter, named data tools, the price book, the service over
  the app's conversations and usage ledger, its routes as ``assistant.router.assistant_router``
  (the ``fastapi`` extra) and Gemini as ``assistant.gemini`` (the ``gemini`` extra);
* :mod:`eifi1_server_kit.dependency_audit` — the dependency audit for every backend's gate (0.21):
  ``python -m eifi1_server_kit.dependency_audit``, high and critical block, as the ui-kit's npm audit.

The contracts are ``docs/feedback-harmonization.md``, ``docs/auth-harmonization.md``,
``docs/user-admin-harmonization.md``, ``docs/settings-harmonization.md``,
``docs/landing-demo-harmonization.md``, ``docs/billing-harmonization.md``,
``docs/text-size-harmonization.md``, ``docs/notifications-harmonization.md``,
``docs/top-bar-harmonization.md`` and ``docs/legal-harmonization.md`` in
``Eifi1/ui-kit``; the rules are keksdose's,
lifted with a citation on each.
"""

from __future__ import annotations

__version__ = "0.36.0"

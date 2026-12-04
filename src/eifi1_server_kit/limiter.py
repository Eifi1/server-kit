"""An in-process sliding-window rate limiter: at most N hits per key per window.

keksdose ``backend/keksdose/infrastructure/rate_limit.py:45-124``
``SlidingWindowRateLimiter``, unchanged in behaviour — the lock, the blocked-hit rule and
the once-per-window sweep included. kastlan's copy (``infrastructure/rate_limit.py``) has
the same constructor and ``hit``/``reset``, so it swaps in as is.

**Process-local.** The window lives in this process's memory: each Cloud Run instance and
each uvicorn worker keeps its own counters (Kurvenschmiede's 2 workers make "20 an hour"
an effective 40). It bounds one client hammering one process — a browser stuck in a render
loop — not a cross-instance total. ``hit()`` is the whole contract, so a shared store
(Redis, a table) could replace the deques without touching a caller.

**No module globals here.** Build limiters per app — in ``create_app``, on
``app.state`` — so a test that builds an app per test starts with empty windows
(Kurvenschmiede ``infrastructure/security.py:288`` ``AuthLimiters`` / ``FeedbackLimiters``).
:class:`FeedbackLimiters` is that pair for the feedback routes.

**Whose address a window counts** is :func:`client_ip`'s answer: counted from the RIGHT of
``X-Forwarded-For``, as many hops as the app has proxies — never the left-most entry,
which the client writes itself. Where the backend's own URL is public too (Cloud Run's
``run.app``), :func:`vouched_hops` (0.28) trusts those hops only for a request that proves
it crossed the edge proxy. :func:`request_client_ip` (0.33) is the two together on a request
and the app's :class:`EdgeSettings`, and :func:`caller_address` the same as the one-argument
function ``AuthDeps.client_address`` takes — what every app wrote for itself.

**When to charge: before the work.** Call ``hit()`` where a request starts costing the
server something — the feedback contract's rule since round 0.36 (§3.5, §3.6, as all
three apps did; ``docs/server-services-harmonization.md`` §2.11), and what
:mod:`eifi1_server_kit.feedback.service` does:

* uploads — BEFORE the file is read and checked (keksdose
  ``upload_guards.throttle_attachment``), so a refused file uses a slot;
* crashes — BEFORE the dedupe (keksdose ``feedback_router.py:155``), so repeats count and
  ``occurrences`` stops rising after 20 an hour.

**Refusing: one 429** (0.21, the kastlan reuse audit's proposal 10). :func:`charge` charges
one hit and raises :class:`ThrottledError` when the window is full: 429, the app's own
sentence as ``{"detail": …}`` — no ``code``, Marcel's decision of 2026-11-04 — and a
``Retry-After`` in whole seconds (:func:`retry_after_header`), through
:func:`~eifi1_server_kit.errors.install_contract_error_handlers`. It replaces the
``HTTPException`` each app raised by hand: kastlan ``auth_helpers.throttle``, keksdose
``auth_router._throttle``, Kurvenschmiede ``auth_router._hold``.
"""

from __future__ import annotations

import hmac
import logging
import re
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable, Mapping
from typing import Annotated, Any, Protocol

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, SecretStr
from starlette.datastructures import Headers
from starlette.requests import Request

__all__ = [
    "EDGE_TOKEN_PATTERN",
    "FEEDBACK_COMMENTS_PER_HOUR",
    "FEEDBACK_CRASHES_PER_HOUR",
    "FEEDBACK_UPLOADS_PER_HOUR",
    "FEEDBACK_VOTES_PER_HOUR",
    "UNKNOWN_CLIENT",
    "Clock",
    "EdgeConfig",
    "EdgeSettings",
    "FeedbackLimiters",
    "SlidingWindowRateLimiter",
    "ThrottledError",
    "caller_address",
    "charge",
    "client_ip",
    "request_client_ip",
    "retry_after_header",
    "vouched_hops",
]

Clock = Callable[[], float]


class SlidingWindowRateLimiter:
    """Per-key sliding window: at most ``max_hits`` allowed hits within any ``window_seconds``.

    ``clock`` is injectable so tests can drive time. ``max_hits <= 0`` or
    ``window_seconds <= 0`` disables the limiter (every hit allowed).
    """

    def __init__(self, *, max_hits: int, window_seconds: float, clock: Clock = time.monotonic) -> None:
        self._max = max_hits
        self._window = window_seconds
        self._clock = clock
        self._hits: defaultdict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        #: When the map was last swept of keys whose window has fully aged out (:meth:`_sweep`).
        self._last_sweep = clock()

    @property
    def max_hits(self) -> int:
        return self._max

    @property
    def window_seconds(self) -> float:
        return self._window

    @property
    def enabled(self) -> bool:
        return self._max > 0 and self._window > 0

    def hit(self, key: str) -> float | None:
        """Register an attempt for ``key``.

        ``None`` when it is permitted; otherwise the seconds until the oldest hit ages out
        (a ``Retry-After`` hint — see :func:`retry_after_header`). A blocked attempt is NOT
        recorded, so a client that keeps hammering does not push its own unblock time out.
        """
        if not self.enabled:
            return None
        now = self._clock()
        cutoff = now - self._window
        with self._lock:
            self._sweep(now, cutoff)
            hits = self._hits[key]
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= self._max:
                return max(hits[0] + self._window - now, 0.0)
            hits.append(now)
            return None

    def count(self, key: str) -> int:
        """How many hits ``key`` has inside the window now, without recording one.

        Never more than ``max_hits``, since a blocked hit is not recorded. A key never
        hit answers ``0`` and is not added to the map.
        """
        cutoff = self._clock() - self._window
        with self._lock:
            return sum(1 for moment in self._hits.get(key, ()) if moment > cutoff)

    def forget(self, key: str) -> None:
        """Drop ``key``'s window, as if it had never been hit. A sign-in that succeeds
        clears its address's failures this way (:class:`eifi1_server_kit.auth.LoginFailureThrottle`)."""
        with self._lock:
            self._hits.pop(key, None)

    def _sweep(self, now: float, cutoff: float) -> None:
        """Drop every key whose whole window has aged out. Caller holds the lock.

        ``_hits`` is a ``defaultdict``, so ``hit()`` creates an entry for every key it is
        asked about; without this the map grew with every distinct client the process had
        ever seen (keksdose ``rate_limit.py:95``). Once per window, not per hit: O(map) in
        the request path on every call would make a cheap guard a linear one.
        """
        if now - self._last_sweep < self._window:
            return
        self._last_sweep = now
        stale = [key for key, hits in self._hits.items() if not hits or hits[-1] <= cutoff]
        for key in stale:
            del self._hits[key]

    def reset(self) -> None:
        """Drop all windows — the test seam."""
        with self._lock:
            self._hits.clear()
            self._last_sweep = self._clock()


def _whole_seconds(wait_seconds: float) -> int:
    return max(int(wait_seconds) + 1, 1)


def retry_after_header(wait_seconds: float) -> str:
    """The ``Retry-After`` value for a ``hit()`` answer: whole seconds, rounded up past it
    (keksdose ``upload_guards.py:82``: ``str(int(retry_after) + 1)``), so never ``0`` — a
    ``hit()`` of ``0.0`` is ``"1"`` — and a client that waits that long is let in. Every kit
    429 carries it: :class:`ThrottledError`, the feedback routes', the demo's."""
    return str(_whole_seconds(wait_seconds))


class ThrottledError(ValueError):
    """The window is full (→ 429): ``{"detail": <the app's sentence>}`` with a
    ``Retry-After`` in whole seconds, rounded up (:func:`retry_after_header`), answered by
    :func:`~eifi1_server_kit.errors.install_contract_error_handlers` — FastAPI's own
    ``HTTPException`` body, so no client can tell it from the apps' hand-raised 429s.

    **No** ``code`` (Marcel, 2026-11-04): the sentence is for the person, ``Retry-After``
    for everything that is not a browser. A ``ValueError`` like every kit refusal, so an
    app's ``ValueError`` → 400 handler cannot swallow its status. Raise it through
    :func:`charge`, or with a ``hit()`` answer of the app's own.
    """

    status_code: int = 429

    def __init__(self, detail: str, retry_after: float) -> None:
        #: Seconds until the oldest hit leaves the window — the limiter's ``hit()`` answer.
        self.retry_after = retry_after
        super().__init__(detail)

    @property
    def headers(self) -> dict[str, str]:
        """``{"Retry-After": …}`` — the header the answer carries."""
        return {"Retry-After": retry_after_header(self.retry_after)}


def charge(limiter: SlidingWindowRateLimiter, key: str, detail: str | Callable[[int], str]) -> None:
    """Charge one hit to ``key``'s window, or refuse: :class:`ThrottledError` (429,
    ``Retry-After``) when the window is full::

        charge(limiters.login, client_ip(...), "Too many sign-in attempts — please try again in a moment.")

    ``detail`` is the app's sentence, or a function of the seconds the ``Retry-After``
    says, so the sentence and the header agree (Kurvenschmiede's)::

        charge(limiters.register, ip, lambda seconds: f"Too many new accounts from this address. Try again in {seconds} seconds.")

    **A** ``hit()`` **of** ``0.0`` **is a refusal**: the oldest hit leaves the window this
    very instant, and the attempt was not recorded — so the check is ``is not None``,
    never truthiness (keksdose ``_throttle``'s note), and the header says ``1``. A
    disabled limiter allows every hit.
    """
    wait = limiter.hit(key)
    if wait is not None:
        sentence = detail if isinstance(detail, str) else detail(_whole_seconds(wait))
        raise ThrottledError(sentence, wait)


#: What :func:`client_ip` answers when it has no address at all (keksdose ``client_ip``).
UNKNOWN_CLIENT = "unknown"


def client_ip(headers: Mapping[str, str], peer: str | None, *, trusted_hops: int) -> str:
    """The caller's address for a per-IP window, counted from the RIGHT of
    ``X-Forwarded-For`` (``docs/landing-demo-harmonization.md`` §5.1)::

        ip = client_ip(request.headers, request.client.host if request.client else None,
                       trusted_hops=settings.trusted_proxy_hops)

    **Why from the right.** Every proxy APPENDS the address it was connected from, so the
    right end of the header is written by the app's own proxies and the left end by the
    client — who may send any ``X-Forwarded-For`` it likes. The left-most entry (what
    keksdose's ``client_ip`` and Kurvenschmiede's ``caller_address`` read) is therefore the
    client's own choice: a random header per request is a fresh window per request, so the
    demo's five-an-hour per IP would not hold, and 500 scripted starts would fill the live
    cap and close the demo for a day. Counted from the right, the answer is the address the
    outermost trusted proxy saw, which the client cannot choose.

    ``trusted_hops`` is the number of proxies in front of the app that each append to the
    header (Caddy, a Cloud Run front end); it is the app's setting, per environment.
    **Measure it once**: send a request with ``X-Forwarded-For: 203.0.113.7`` and log the
    header that arrives — your own address sits ``trusted_hops`` entries from the right,
    and the fake one left of it. Then:

    * ``0`` — no proxy: the header is ignored and ``peer`` answers (local development, a
      directly exposed process);
    * ``N`` — the ``N``-th entry from the right;
    * a header with fewer than ``N`` entries did not pass every proxy counted, so nothing
      in it is vouched for, and ``peer`` answers — never the left-most entry. Every such
      request shares the peer's window, which is the safe error: it limits too much,
      never too little.

    Repeated ``X-Forwarded-For`` lines count as one comma-joined list, in order, when
    ``headers`` is Starlette's :class:`~starlette.datastructures.Headers` (a plain mapping
    holds one value per name, matched without regard to case). Empty entries are skipped.
    ``peer`` is the TCP peer (``request.client.host``); without one the answer is
    :data:`UNKNOWN_CLIENT`. The entry is returned as written — a limiter key, not a parsed
    address.
    """
    if trusted_hops < 0:
        raise ValueError("trusted_hops counts proxies: 0 or more")
    fallback = peer or UNKNOWN_CLIENT
    if trusted_hops == 0:
        return fallback
    if isinstance(headers, Headers):
        lines = headers.getlist("x-forwarded-for")
    else:
        lines = [value for name, value in headers.items() if name.lower() == "x-forwarded-for"]
    entries = [entry.strip() for line in lines for entry in line.split(",") if entry.strip()]
    if len(entries) < trusted_hops:
        _warn_short_header(len(entries), trusted_hops)
        return fallback
    return entries[-trusted_hops]


logger = logging.getLogger("eifi1_server_kit.limiter")
_short_header_warned = False


def _warn_short_header(entries: int, trusted_hops: int) -> None:
    """Say ONCE per process that a header was shorter than ``trusted_hops`` (0.5.1,
    keksdose). Every such request falls back to the peer, so a mis-measured hop count
    silently puts every caller — sign-in included — into one window; a log line is the
    only way an operator notices. Once, because after a bad measurement every request
    would repeat it. The count only, never an address."""
    global _short_header_warned
    if _short_header_warned:
        return
    _short_header_warned = True
    logger.warning(
        "X-Forwarded-For had %d entries, fewer than trusted_hops=%d: answering the peer. "
        "If this is not a direct request, re-measure trusted_hops.",
        entries,
        trusted_hops,
    )


def vouched_hops(headers: Mapping[str, str], *, trusted_hops: int, edge_header: str, edge_token: str | None) -> int:
    """How many ``X-Forwarded-For`` entries, from the right, this request's proxies vouch for:
    ``trusted_hops`` when the request proves it crossed the edge proxy, otherwise at most
    one. Hand the answer to :func:`client_ip` (0.28, keksdose audit 2026-10-12 B-1)::

        hops = vouched_hops(request.headers, trusted_hops=settings.trusted_proxy_hops,
                            edge_header="x-keksdose-edge", edge_token=settings.edge_token)
        ip = client_ip(request.headers, request.client.host if request.client else None,
                       trusted_hops=hops)

    **Why.** ``trusted_hops`` describes ONE path: Google's front end, the edge Caddy, the
    backend's own front end. The backend has a second one: its ``run.app`` URL is public, so
    a caller can skip the edge. That request gets ONE appended entry, not three, and with
    three trusted a header of ``a, b`` arrives as ``a, b, <caller>`` and keys the window on
    ``a``, which the caller chose: a fresh window per request (Staunlabor measured 150 of 150
    forged requests through, 2026-11-13). Only the edge holds the token, so a request without
    it is counted from the one entry its own front end appended: the caller.

    **The edge sets the header** with the token (Caddy ``header_up <edge_header>
    {$EDGE_TOKEN}`` replaces whatever the browser sent; never ``+``, which appends). The
    name is the app's (keksdose ``x-keksdose-edge``).

    * ``0`` or ``1`` hops have nothing to prove (local development; one proxy, whose
      appended entry the caller cannot write) and come back as they are;
    * above one, the header must hold exactly one value equal to ``edge_token``
      (:func:`hmac.compare_digest` on bytes: Starlette decodes a header as latin-1, so the
      value is encoded back as latin-1; a value that is not latin-1 is no proof);
    * above one with no token configured (``None`` or empty), nothing can prove anything:
      one hop, and a warning once per process. Every request then shares the edge's window,
      which is the safe error: it limits too much, never too little.
    """
    if trusted_hops < 0:
        raise ValueError("trusted_hops counts proxies: 0 or more")
    if trusted_hops <= 1:
        return trusted_hops
    if not edge_token:
        _warn_no_edge_token(trusted_hops, edge_header)
        return 1
    if isinstance(headers, Headers):
        values = headers.getlist(edge_header)
    else:
        values = [value for name, value in headers.items() if name.lower() == edge_header.lower()]
    if len(values) != 1:
        return 1
    try:
        proof = values[0].encode("latin-1")
    except UnicodeEncodeError:
        return 1
    return trusted_hops if hmac.compare_digest(proof, edge_token.encode()) else 1


_no_edge_token_warned = False


def _warn_no_edge_token(trusted_hops: int, edge_header: str) -> None:
    """Say ONCE per process that hops above one came without a token to check (keksdose's
    ``_warn_no_edge_token``): every per-IP window then counts the edge as one caller. The
    count and the header's name only, never the token or an address."""
    global _no_edge_token_warned
    if _no_edge_token_warned:
        return
    _no_edge_token_warned = True
    logger.warning(
        "trusted_hops=%d but no edge token is configured for %s: no request can prove it "
        "crossed the edge proxy, so every per-IP window counts one hop.",
        trusted_hops,
        edge_header,
    )


#: What an edge token is, matched whole (0.34; keksdose's and Kurvenschmiede's rule): 32 or more
#: URL-safe characters, as ``secrets.token_urlsafe(32)`` makes. Caddy SETS the edge header from
#: the secret (``header_up <edge_header> {$EDGE_TOKEN}``) and reads ``{…}`` in it as a placeholder,
#: and a trailing newline (``echo`` into the secret store) makes every proxied request an invalid
#: one: either way the header stops matching, and the edge is one caller again.
EDGE_TOKEN_PATTERN = r"[A-Za-z0-9_-]{32,}"


def _secret_first(value: Any) -> Any:
    return SecretStr(value) if isinstance(value, str) else value


def _caddy_safe(token: SecretStr | None) -> SecretStr | None:
    value = "" if token is None else token.get_secret_value()
    if value and not re.fullmatch(EDGE_TOKEN_PATTERN, value):
        raise ValueError(
            "the edge token is 32 or more URL-safe characters (letters, digits, '-' and '_'), "
            "as secrets.token_urlsafe(32) makes: Caddy reads '{…}' in a header value as a "
            "placeholder, and a newline or a space makes the header it sets an invalid one"
        )
    return token


#: :data:`EDGE_TOKEN_PATTERN` checked on the ``SecretStr``, never on the ``str``: the token is
#: wrapped BEFORE the check, so a refusal shows ``SecretStr('**********')``. A field validator
#: would run outside that wrapping and quote the value it refused — a malformed secret is still
#: a secret.
_EdgeToken = Annotated[SecretStr | None, AfterValidator(_caddy_safe), BeforeValidator(_secret_first)]


class EdgeSettings(BaseModel):
    """The proxies in front of the app, for the app's settings to INHERIT, so each reads its own
    variables (``KEKSDOSE_TRUSTED_PROXY_HOPS``, ``STAUNLABOR_EDGE_TOKEN``)::

        class Settings(BaseSettings, EdgeSettings, JobsSettings):
            model_config = SettingsConfigDict(env_prefix="STAUNLABOR_")

    The two settings every app's caller address reads (0.33, round A of the kit inventory A3):
    keksdose, Kurvenschmiede, Staunlabor and kastlan each declared them, under these names.
    """

    model_config = ConfigDict(from_attributes=True)

    #: How many proxies in front of this process append to ``X-Forwarded-For``: every per-IP
    #: window counts the caller's address this many entries from the RIGHT (:func:`client_ip`),
    #: never the left-most, which the client writes. 0, the default, is the TCP peer: right for
    #: a process nothing stands in front of. Measured once per environment: Caddy alone is 1,
    #: Cloud Run behind the web service's Caddy 3.
    trusted_proxy_hops: int = Field(default=0, ge=0, le=10)
    #: What proves a request came through the edge proxy, which SETS the app's edge header to it
    #: (:func:`vouched_hops`): only then are more than one of the hops above trusted. A secret,
    #: from the secret store. Unset with more than one hop, every request counts one hop, and
    #: every caller shares the edge's window: the safe error. Set, it is
    #: :data:`EDGE_TOKEN_PATTERN` or the settings refuse to load (0.34): a token Caddy would
    #: mangle is refused at start, not found by a window that quietly counts everyone as one.
    edge_token: _EdgeToken = None


class EdgeConfig(Protocol):
    """What :func:`request_client_ip` reads: :class:`EdgeSettings`, or an app's own settings
    with the same two names (a plain ``str`` token too)."""

    @property
    def trusted_proxy_hops(self) -> int: ...

    @property
    def edge_token(self) -> SecretStr | str | None: ...


def request_client_ip(request: Request, settings: EdgeConfig, *, edge_header: str) -> str:
    """The caller's address for a per-IP window, from the request and the app's
    :class:`EdgeSettings` (0.33) — the function every app wrote around :func:`client_ip` and
    :func:`vouched_hops` (keksdose ``infrastructure/rate_limit.client_ip``, Kurvenschmiede and
    Staunlabor ``security.caller_address``, kastlan ``auth_helpers.client_ip``)::

        ip = request_client_ip(request, get_settings(), edge_header="x-staunlabor-edge")

    The hops are trusted only for a request that carries the edge's token in ``edge_header``
    (the app's own name, the one its Caddy sets); any other is counted from the one entry its
    own front end appended, the caller. Then counted from the RIGHT of ``X-Forwarded-For``;
    with no hops, or a header shorter than them, the TCP peer; without a peer,
    :data:`UNKNOWN_CLIENT`.
    """
    token = settings.edge_token
    hops = vouched_hops(
        request.headers,
        trusted_hops=settings.trusted_proxy_hops,
        edge_header=edge_header,
        edge_token=token.get_secret_value() if isinstance(token, SecretStr) else token,
    )
    return client_ip(request.headers, request.client.host if request.client else None, trusted_hops=hops)


def caller_address(settings: EdgeConfig | Callable[[], EdgeConfig], *, edge_header: str) -> Callable[[Request], str]:
    """:func:`request_client_ip` as the one-argument function the kit's routers take for the
    caller's address — ``AuthDeps.client_address`` — and an app's own windows (0.33)::

        caller = caller_address(get_settings, edge_header="x-staunlabor-edge")
        deps = AuthDeps(..., client_address=caller)
        charge(request.app.state.experiments_limiters.runs, caller(request), …)

    ``settings`` is the app's settings, or a function answering them (``get_settings``), asked
    at every request — so a test that changes the hops or the token is heard.
    """

    def address(request: Request) -> str:
        current = settings() if callable(settings) else settings
        return request_client_ip(request, current, edge_header=edge_header)  # ty: ignore[invalid-argument-type] — no EdgeConfig is callable

    return address


#: The contract's budgets (§3.5, §3.6): 20 uploads and 20 crash reports per user per hour.
FEEDBACK_UPLOADS_PER_HOUR = 20
FEEDBACK_CRASHES_PER_HOUR = 20
#: Public feedback's budgets (feedback §9.2 decision 19): 20 comments and 60 votes (a vote
#: and an unvote alike) per user per hour.
FEEDBACK_COMMENTS_PER_HOUR = 20
FEEDBACK_VOTES_PER_HOUR = 60


class FeedbackLimiters:
    """The feedback routes' budgets, keyed by user — one instance per app.

    ``upload``, ``comment`` and ``vote`` answer a refusal with 429 + ``Retry-After``;
    ``crash`` answers with a 202 ``stored: false``, never an error status (a crashed page
    must not collect failures). Each is charged before the work (§3.5).
    """

    def __init__(
        self,
        *,
        uploads_per_hour: int = FEEDBACK_UPLOADS_PER_HOUR,
        crashes_per_hour: int = FEEDBACK_CRASHES_PER_HOUR,
        clock: Clock = time.monotonic,
        comments_per_hour: int = FEEDBACK_COMMENTS_PER_HOUR,
        votes_per_hour: int = FEEDBACK_VOTES_PER_HOUR,
    ) -> None:
        self.upload = SlidingWindowRateLimiter(max_hits=uploads_per_hour, window_seconds=3600, clock=clock)
        self.crash = SlidingWindowRateLimiter(max_hits=crashes_per_hour, window_seconds=3600, clock=clock)
        self.comment = SlidingWindowRateLimiter(max_hits=comments_per_hour, window_seconds=3600, clock=clock)
        self.vote = SlidingWindowRateLimiter(max_hits=votes_per_hour, window_seconds=3600, clock=clock)

    def reset(self) -> None:
        self.upload.reset()
        self.crash.reset()
        self.comment.reset()
        self.vote.reset()

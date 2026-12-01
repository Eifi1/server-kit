"""The feedback loop: read what people reported, then write back what was done — a command.

Kurvenschmiede's ``feedback_loop.py`` (round B of the kit inventory), on the kit's
:class:`~eifi1_server_kit.feedback.FeedbackService` and the app's stores, so the three apps run
one command: keksdose's ``scripts/feedback-live-*.sh`` and kastlan's ``scripts/feedback-db.sh``
typed their SQL by hand over a Cloud SQL proxy. The proxy, the role and the password stay the
app's operations; the command runs on whatever database the app's session factory opens::

    python -m kurvenschmiede.feedback_loop                            # the queue
    python -m kurvenschmiede.feedback_loop --all                      # every report
    python -m kurvenschmiede.feedback_loop --show 13                  # one report in full
    python -m kurvenschmiede.feedback_loop --show 13 --save-attachments /tmp
    python -m kurvenschmiede.feedback_loop --resolve 13 --outcome "…" # → IN_EVALUATION
    python -m kurvenschmiede.feedback_loop --resolve 19 --status POSTPONED --outcome "…" --page /hysteresis
    python -m kurvenschmiede.feedback_loop --file --title "…" --body "…" --category BUG

The app's module is its binding and one call (:class:`FeedbackLoopDeps`,
:func:`run_feedback_loop`)::

    DEPS = FeedbackLoopDeps(
        session=database.sessions,
        ready=lambda: database.ensure_reachable(hint="Run once: npm run db:setup"),
        close=database.dispose,
        service=loop_feedback_service,  # the app's FeedbackService on the session, without alerts
        acting_admin=lambda session: first_admin_actor(session, User, role="ADMIN"),
        files=lambda session: SqlAttachmentStorage(session, FeedbackUpload, store, …),
        mail_guard=lambda: mail_reaches_nobody(
            active_backend(), database_url=settings.database_url,
            database_is_local=database_is_local(settings.database_url), app="kurvenschmiede",
        ),
        mails_sent=sent_after_commit,
    )

    if __name__ == "__main__":
        run_feedback_loop(DEPS)

**Why a command and not a SQL prompt** (Kurvenschmiede's reasoning). The loop is run against
the local database and the deployed one, often by an agent. Hand-written SQL writes a status the
vocabulary does not have (the column is a plain string, so the row goes in and the list 500s on
the way out) and forgets ``updated_at``; it writes an answer nobody is told of. Here every write
is the admin's own: :meth:`~eifi1_server_kit.feedback.FeedbackService.reply` and
:meth:`~eifi1_server_kit.feedback.FeedbackService.create`, on the app's stores, with the kit's
bounds and plans (``resolved_at`` included), and the reply store's ``add`` arms the
``feedback_answered`` mail for the app's commit. It signs in as nobody: it acts as the app's
first admin (``acting_admin``; :func:`~eifi1_server_kit.feedback.sql.first_admin_actor`).

**The rules it keeps:**

* **The queue** is the contract's (:data:`~eifi1_server_kit.feedback.QUEUE_STATUSES`: released
  for work, or being worked on); Kurvenschmiede, whose loop runs beside its one admin, adds OPEN
  (``queue=QUEUE_STATUSES | {FeedbackStatus.OPEN}``). ``--all`` lists every report.
* **A verdict parks the report in IN_EVALUATION** by default: the reporter is the one who can
  say whether it is fixed, and sends it back for rework if not. DONE is never the loop's.
* **A verdict mails somebody, so the loop will not write one that mails nobody**: while the mail
  goes to the console and the database is not this machine's own (:func:`mail_reaches_nobody`),
  ``--resolve`` refuses — the reporter's mail would be printed on a laptop.
* **Work found on the way gets filed, not mentioned**: ``--file``, under the first admin, with
  ``"ua": "feedback-loop"`` in the context where a browser would be.
* **Never an address on the screen**: authors and writers by name (the app's
  :class:`~eifi1_server_kit.feedback.PeopleLookup`), ``?`` for an account the lookup does not
  name, "a deleted user" for an erased one.

The loop commits once, at the end of a write (``commit``). No FastAPI, no SQLAlchemy: the app's
session, service and stores are what it runs on.
"""

from __future__ import annotations

import argparse
import asyncio
import enum
import textwrap
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from eifi1_server_kit.auth.accounts import full_name
from eifi1_server_kit.feedback.enums import (
    PICKABLE_CATEGORIES,
    QUEUE_STATUSES,
    FeedbackCategory,
    FeedbackEntryKind,
    FeedbackStatus,
)
from eifi1_server_kit.feedback.ports import (
    AttachmentStorage,
    FeedbackActor,
    FeedbackCommentRow,
    FeedbackReplyRow,
    FeedbackRow,
)
from eifi1_server_kit.feedback.schemas import FeedbackCreate, FeedbackReplyCreate
from eifi1_server_kit.feedback.service import FeedbackService

__all__ = [
    "LOOP_USER_AGENT",
    "USAGE",
    "FeedbackLoopDeps",
    "LoopFile",
    "LoopThread",
    "feedback_loop",
    "feedback_loop_parser",
    "mail_line",
    "mail_reaches_nobody",
    "page_of",
    "queue_line",
    "report_text",
    "run_feedback_loop",
    "save_attachments",
]

#: What a report filed by ``--file`` says it was filed from, where a browser would be.
LOOP_USER_AGENT = "feedback-loop"

#: The parser's description when the app gives none.
USAGE = """The feedback loop: read what people reported, then write back what was done.

  (no option)                              the queue
  --all                                    every report, whatever its status
  --show ID [--save-attachments DIR]       one report in full, its files on disk
  --resolve ID --outcome TEXT [--status S] [--page PATH]
                                           a reply as the first admin (default: IN_EVALUATION)
  --file --title TEXT [--body TEXT] [--category C] [--page PATH]
                                           file a new report under the first admin
"""

#: Width of a wrapped body, indented four spaces.
_WRAP = 96
#: A saved file keeps its suffix only when it looks like one.
_MAX_SUFFIX = 8


def _word(value: object) -> str:
    """A status, category or kind as its column stores it: an enum's value, a string as it is.
    (A ``str``-mixin enum formats as ``FeedbackStatus.OPEN`` in an f-string since Python 3.12.)"""
    return str(value.value) if isinstance(value, enum.Enum) else str(value)


async def _commit(session: Any) -> None:
    await session.commit()


@dataclass(frozen=True, slots=True, kw_only=True)
class FeedbackLoopDeps:
    """What an app hands the loop: its session, its service on that session, whom the loop acts
    as, and the guard on its mail."""

    #: A zero-argument callable answering an async context manager that yields the app's session:
    #: ``Database.sessions`` (an ``async_sessionmaker``), or a ``background_session`` bound.
    session: Callable[[], AbstractAsyncContextManager[Any]]
    #: The app's :class:`~eifi1_server_kit.feedback.FeedbackService` on the session, with its reply
    #: and comment stores and its people lookup, built WITHOUT ``alerts`` (Kurvenschmiede's
    #: loop): an admin's own report tells no admin.
    service: Callable[[Any], FeedbackService[Any]]
    #: Whom the loop acts as, on the session: the app's first admin, or ``None`` (refused).
    acting_admin: Callable[[Any], Awaitable[FeedbackActor | None]]
    #: Why ``--resolve`` must not run here, or ``None``: :func:`mail_reaches_nobody`.
    mail_guard: Callable[[], str | None]
    #: The app's attachment storage on the session, for ``--show``'s sizes and
    #: ``--save-attachments``; ``None``: files are listed, not read.
    files: Callable[[Any], AttachmentStorage] | None = None
    #: What became of the mails the commit sent, ``[(kind, sent)]`` (Kurvenschmiede's
    #: ``sent_after_commit``), for ``--resolve``'s line; ``None``: the line says nothing of mail.
    mails_sent: Callable[[Any], Sequence[tuple[str, bool]]] | None = None
    #: The statuses a bare run lists.
    queue: Collection[FeedbackStatus] = QUEUE_STATUSES
    #: Commits the session after a write; ``session.commit()`` by default.
    commit: Callable[[Any], Awaitable[None]] = _commit
    #: Awaited before the session opens: ``Database.ensure_reachable`` (its
    #: ``DatabaseUnreachableError`` is printed as the sentence it is, without the driver's
    #: traceback).
    ready: Callable[[], Awaitable[None]] | None = None
    #: Awaited at the end, whatever happened: ``Database.dispose``.
    close: Callable[[], Awaitable[None]] | None = None
    #: Where the loop's lines go.
    out: Callable[[str], object] = print


# --- the pure parts ----------------------------------------------------------------------


def page_of(row: FeedbackRow) -> str:
    """Where a report is about: its context's ``url`` (what the reporter's browser showed, and
    what ``--page`` corrects), else its ``route``, else ``""``."""
    context = row.context or {}
    return str(context.get("url") or context.get("route") or "")


def queue_line(row: FeedbackRow, author: str, reworks: int = 0) -> str:
    """One report as the queue lists it: id, status, category, page, title, how often it was
    sent back (``[rework ×2]``) and its author's name."""
    marker = f" [rework ×{reworks}]" if reworks else ""
    category = _word(getattr(row, "category", ""))
    return (
        f"#{row.id:<4} {_word(row.status):<16} {category:<9} {page_of(row) or '—':<28} {row.title}{marker}   ({author})"
    )


@dataclass(frozen=True, slots=True)
class LoopThread:
    """What has been said under a report since it was filed: the entries (replies and
    reworks) and the comments, and the names of their writers by id."""

    replies: Sequence[FeedbackReplyRow] = ()
    comments: Sequence[FeedbackCommentRow] = ()
    names: Mapping[int, str] | None = None


@dataclass(frozen=True, slots=True)
class LoopFile:
    """One of a report's files as ``--show`` reads it: its URL, its bytes (``None``: missing, or
    not read), the name it was uploaded with, and where ``--save-attachments`` wrote it."""

    url: str
    data: bytes | None = None
    filename: str | None = None
    #: ``False`` when the loop has no storage to read it from (``FeedbackLoopDeps.files``).
    read: bool = True
    saved: str | None = None

    @property
    def size(self) -> str:
        """``"123 bytes"``, ``"missing"``, or ``"not read"``."""
        if not self.read:
            return "not read"
        return "missing" if self.data is None else f"{len(self.data)} bytes"


def _wrap(text: str) -> str:
    return textwrap.indent(textwrap.fill(text, width=_WRAP), "    ")


def _entry_lines(entry: FeedbackReplyRow, names: Mapping[int, str]) -> list[str]:
    what = "rework" if _word(entry.kind) == FeedbackEntryKind.REWORK.value else "reply"
    # No author on a reply is a migrated outcome or a hand-written loop's: the admin's word. On
    # a rework it is an erased author's.
    nobody = "a deleted user" if what == "rework" else "Admin"
    who = names.get(entry.author_id, "?") if entry.author_id is not None else nobody
    moved = f" → {_word(entry.status_to)}" if entry.status_to else ""
    lines = ["", f"    {what} by {who} at {entry.created_at:%Y-%m-%d %H:%M}{moved}:", _wrap(entry.body)]
    if entry.attachment_url:
        lines.append(f"    with {entry.attachment_url}")
    return lines


def _comment_lines(comment: FeedbackCommentRow, names: Mapping[int, str]) -> list[str]:
    who = names.get(comment.user_id, "?") if comment.user_id is not None else "a deleted user"
    hidden = " [hidden]" if comment.hidden_at is not None else ""
    lines = ["", f"    comment by {who} at {comment.created_at:%Y-%m-%d %H:%M}{hidden}:", _wrap(comment.body)]
    if comment.attachment_url:
        lines.append(f"    with {comment.attachment_url}")
    return lines


def report_text(row: FeedbackRow, author: str, thread: LoopThread | None = None, files: Sequence[LoopFile] = ()) -> str:
    """One report in full, as ``--show`` prints it: the head (id, category, status, title, who
    filed it where and when, the browser, the build, a crash's count), the body, then what was
    said under it — entries and comments merged in the order they were written, as the detail
    page merges them — and its files, each with its size and where it was saved."""
    category = _word(getattr(row, "category", ""))
    parts = [
        f"#{row.id}  {category}  {_word(row.status)}",
        f"    {row.title}",
        f"    filed by {author} on {page_of(row) or '—'} at {row.created_at:%Y-%m-%d %H:%M}",
    ]
    context = row.context or {}
    if context.get("ua"):
        parts.append(f"    browser: {context['ua']}")
    if context.get("version") or context.get("environment"):
        parts.append(f"    build: {context.get('version') or '?'} ({context.get('environment') or '?'})")
    if context.get("occurrences"):
        parts.append(f"    seen {context['occurrences']} times, last at {context.get('last_seen_at', '?')}")
    if row.body:
        parts += ["", _wrap(row.body)]
    thread = thread or LoopThread()
    names = thread.names or {}
    said: list[tuple[datetime, int, int, list[str]]] = [
        (entry.created_at, entry.id, 0, _entry_lines(entry, names)) for entry in thread.replies
    ]
    said += [(comment.created_at, comment.id, 1, _comment_lines(comment, names)) for comment in thread.comments]
    for *_, lines in sorted(said, key=lambda item: item[:3]):
        parts += lines
    for index, file in enumerate(files):
        label = "screenshot" if index == 0 and file.url == row.screenshot_url else "attachment"
        named = f", {file.filename}" if file.filename else ""
        where = f" → {file.saved}" if file.saved is not None else ""
        parts += ["", f"    {label}: {file.url} ({file.size}{named}){where}"]
    return "\n".join(parts)


def save_attachments(feedback_id: int, files: Sequence[LoopFile], directory: Path) -> list[LoopFile]:
    """Write a report's files into ``directory`` so they can be looked at, and answer them with
    where each went: ``feedback-<id>-<n><suffix>``, so two runs overwrite rather than pile up.
    Only the suffix of the uploaded name is kept, and only when it looks like one (eight
    characters at most): the name is the reporter's and may be anything. A file whose bytes are
    gone is not written and says ``(missing)``."""
    directory.mkdir(parents=True, exist_ok=True)
    written: list[LoopFile] = []
    for index, file in enumerate(files, start=1):
        if file.data is None:
            written.append(replace(file, saved="(missing)"))
            continue
        suffix = Path(file.filename or file.url).suffix
        target = directory / f"feedback-{feedback_id}-{index}{suffix if len(suffix) <= _MAX_SUFFIX else ''}"
        target.write_bytes(file.data)
        written.append(replace(file, saved=str(target)))
    return written


def mail_line(sent: Sequence[tuple[str, bool]]) -> str:
    """What became of a verdict's mails, for ``--resolve``'s line: a reply tells the reporter
    and everybody who commented, so it may be several."""
    if not sent:
        return "no mail (nobody following the report gets these)"
    went = sum(1 for _kind, ok in sent if ok)
    if went == len(sent):
        return "the reporter was mailed" if went == 1 else f"{went} people following the report were mailed"
    return f"{len(sent) - went} of {len(sent)} mails were NOT sent"


def _where(database_url: str) -> str:
    """The database's host, port and name — never its user, password or query (a password can
    ride in ``?password=``)."""
    parts = urlsplit(database_url)
    return f"{parts.netloc.rpartition('@')[2]}{parts.path}"


def mail_reaches_nobody(backend: str, *, database_url: str, database_is_local: bool, app: str) -> str | None:
    """Why ``--resolve`` must not run here, or ``None`` (Kurvenschmiede's guard): the mail goes to
    the console (``backend``, the app's active transport) while the database is not this
    machine's own — a reply would mail the reporter on a laptop's screen. ``database_is_local``
    is :func:`~eifi1_server_kit.dev_switch.database_is_local` of the URL (a proxy to a deployment
    on 127.0.0.1 is not local). ``app`` prefixes the settings the sentence names
    (``KURVENSCHMIEDE_EMAIL_BACKEND``). The URL is named without its user and password."""
    if backend != "console" or database_is_local:
        return None
    prefix = app.upper()
    return (
        f"--resolve mails the reporter that their report has an answer, and {prefix}_EMAIL_BACKEND is console "
        f"here: the mail would be printed on this machine, while the database at {_where(database_url)} is not "
        f"this machine's own. Set {prefix}_EMAIL_BACKEND=resend (and {prefix}_RESEND_API_KEY) to answer "
        "reports there."
    )


def feedback_loop_parser(*, prog: str | None = None, description: str | None = None) -> argparse.ArgumentParser:
    """The command line. Two defaults are the loop's rules: ``--status`` is IN_EVALUATION (the
    reporter looks next; DONE is never the loop's) and ``--page`` is empty (a report filed from
    the loop was filed from nowhere, which is why ``--resolve --page`` exists). ``--category``
    offers :data:`~eifi1_server_kit.feedback.PICKABLE_CATEGORIES`: never CRASH."""
    parser = argparse.ArgumentParser(
        prog=prog, description=description or USAGE, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--all", dest="all_rows", action="store_true", help="every report, not just the queue")
    parser.add_argument("--show", type=int, metavar="ID", help="one report, in full")
    parser.add_argument("--resolve", dest="resolve_id", type=int, metavar="ID", help="write a verdict")
    parser.add_argument(
        "--status",
        default=FeedbackStatus.IN_EVALUATION.value,
        choices=[status.value for status in FeedbackStatus],
        help="the status --resolve moves the report to (default: IN_EVALUATION — the reporter looks next)",
    )
    parser.add_argument("--outcome", metavar="TEXT", help="what was done about it, in words")
    parser.add_argument("--file", dest="new", action="store_true", help="file a new report")
    parser.add_argument("--title", metavar="TEXT", help="the new report's subject")
    parser.add_argument("--body", metavar="TEXT", help="the new report, in words")
    parser.add_argument(
        "--category",
        default=FeedbackCategory.IDEA.value,
        choices=[category.value for category in PICKABLE_CATEGORIES],
        help="what kind of report --file writes (default: IDEA)",
    )
    parser.add_argument(
        "--page",
        default="",
        metavar="PATH",
        help="where it is about: the page --file records, or the one --resolve corrects it to",
    )
    parser.add_argument(
        "--save-attachments",
        dest="save_attachments_to",
        metavar="DIR",
        help="with --show: write the report's files there, so they can be looked at",
    )
    return parser


# --- the reads ---------------------------------------------------------------------------


async def _names(service: FeedbackService[Any], user_ids: Collection[int | None]) -> dict[int, str]:
    """Each account's name in the order of names it reads in, by the app's people lookup."""
    wanted = {user_id for user_id in user_ids if user_id is not None}
    if service.people is None or not wanted:
        return {}
    found = await service.people.names(wanted)
    return {user_id: full_name(first, last, None) or "?" for user_id, (first, last) in found.items()}


def _author(row: FeedbackRow, names: Mapping[int, str]) -> str:
    return names.get(row.user_id, "?") if row.user_id is not None else "a deleted user"


async def _reworks(service: FeedbackService[Any], rows: Sequence[FeedbackRow]) -> dict[int, int]:
    """How often each report was sent back: its rework entries."""
    if service.reply_store is None:
        return {}
    entries = await service.reply_store.for_reports([row.id for row in rows])
    rework = FeedbackEntryKind.REWORK.value
    return {
        feedback_id: sum(1 for entry in found if _word(entry.kind) == rework) for feedback_id, found in entries.items()
    }


async def _thread(service: FeedbackService[Any], feedback_id: int) -> LoopThread:
    replies: Sequence[FeedbackReplyRow] = ()
    comments: Sequence[FeedbackCommentRow] = ()
    if service.reply_store is not None:
        replies = (await service.reply_store.for_reports([feedback_id])).get(feedback_id, ())
    if service.comment_store is not None:
        comments = await service.comment_store.for_report(feedback_id)
    people = [entry.author_id for entry in replies] + [comment.user_id for comment in comments]
    return LoopThread(replies=replies, comments=comments, names=await _names(service, people))


def _urls(row: FeedbackRow) -> list[str]:
    """The report's own files: the screenshot first, then the others, each once."""
    urls: list[str] = []
    for url in [row.screenshot_url, *(row.attachment_urls or ())]:
        if url and url not in urls:
            urls.append(url)
    return urls


async def _files(
    service: FeedbackService[Any], storage: AttachmentStorage | None, row: FeedbackRow, viewer: FeedbackActor
) -> list[LoopFile]:
    """The report's files, read through the app's storage as ``viewer`` (the admin may read
    every file a report names); a URL that is not the app's, or a file the store no longer has,
    is missing."""
    files: list[LoopFile] = []
    for url in _urls(row):
        if storage is None:
            files.append(LoopFile(url, read=False))
            continue
        key = service.policy.key_of(url)
        stored = await storage.read(key, viewer=viewer) if key is not None else None
        files.append(LoopFile(url) if stored is None else LoopFile(url, data=stored.data, filename=stored.filename))
    return files


# --- the flows ---------------------------------------------------------------------------


async def _admin(deps: FeedbackLoopDeps, session: Any) -> FeedbackActor:
    admin = await deps.acting_admin(session)
    if admin is None:
        raise SystemExit("There is no admin to act as. Register an account first.")
    return admin


async def _list(deps: FeedbackLoopDeps, service: FeedbackService[Any], everything: bool) -> None:
    wanted = None if everything else {status.value for status in deps.queue}
    rows = sorted(
        (
            row
            for row, _address in await service.repository.inbox(None)
            if wanted is None or _word(row.status) in wanted
        ),
        key=lambda row: row.id,
    )
    if not rows:
        deps.out("There is no feedback yet." if everything else "Nothing open. The queue is empty.")
        return
    names = await _names(service, [row.user_id for row in rows])
    reworks = await _reworks(service, rows)
    deps.out("\n".join(queue_line(row, _author(row, names), reworks.get(row.id, 0)) for row in rows))
    if not everything:
        deps.out(f"\n{len(rows)} open. --all for everything, --show <id> for one in full.")


async def _show(deps: FeedbackLoopDeps, session: Any, service: FeedbackService[Any], args: argparse.Namespace) -> None:
    directory = Path(args.save_attachments_to) if args.save_attachments_to else None
    if directory is not None and deps.files is None:
        raise SystemExit("--save-attachments reads the files through the app's storage, and this loop has none.")
    admin = await _admin(deps, session)
    row = await service.repository.get(args.show, viewer=admin)
    if row is None:
        raise SystemExit(f"There is no feedback #{args.show}.")
    files = await _files(service, deps.files(session) if deps.files is not None else None, row, admin)
    if directory is not None:
        files = save_attachments(row.id, files, directory)
    names = await _names(service, [row.user_id])
    deps.out(report_text(row, _author(row, names), await _thread(service, row.id), files))


async def _resolve(
    deps: FeedbackLoopDeps, session: Any, service: FeedbackService[Any], args: argparse.Namespace
) -> None:
    if args.outcome is None:
        raise SystemExit("--resolve needs --outcome: the point is to say what was done.")
    if (refusal := deps.mail_guard()) is not None:
        raise SystemExit(refusal)
    # The body's bounds before anything is read or written: 1–8000 characters after trimming.
    payload = FeedbackReplyCreate(body=args.outcome, status=FeedbackStatus(args.status))
    admin = await _admin(deps, session)
    row = await service.repository.get(args.resolve_id, viewer=admin)
    if row is None:
        raise SystemExit(f"There is no feedback #{args.resolve_id}.")
    if args.page:
        # Where the report is about, corrected with the verdict (a report filed from nowhere, a
        # split-off one): a new dict, through the repository, as every write.
        moved = {**(row.context or {}), "url": args.page, "route": args.page.split("?", 1)[0]}
        row = await service.repository.apply(row, {"context": moved}, actor=admin)
    row = await service.reply(admin, row.id, payload)
    # The reply's mail goes at this commit (the reply store armed it).
    await deps.commit(session)
    line = f"#{row.id} → {_word(row.status)}"
    if deps.mails_sent is not None:
        line += f" — {mail_line(deps.mails_sent(session))}"
    deps.out(line)


async def _file(deps: FeedbackLoopDeps, session: Any, service: FeedbackService[Any], args: argparse.Namespace) -> None:
    if not args.title:
        raise SystemExit("--file needs --title.")
    admin = await _admin(deps, session)
    page: str = args.page
    payload = FeedbackCreate(
        title=args.title,
        body=args.body or "",
        category=FeedbackCategory(args.category),
        # Where it came from, in the field that says what the reporter was using: a report filed
        # by the loop was filed from no browser, and saying so beats an invented user agent.
        context={"url": page, "route": page.split("?", 1)[0], "ua": LOOP_USER_AGENT},
    )
    row = await service.create(admin, payload)
    await deps.commit(session)
    deps.out(f"#{row.id} filed — {row.title}")


async def feedback_loop(deps: FeedbackLoopDeps, args: argparse.Namespace) -> None:
    """Run one command line (:func:`feedback_loop_parser`'s) on one session: ``--file``, else
    ``--resolve``, else ``--show``, else the list. A refusal is a :class:`SystemExit` with its
    sentence — no report by that id, no admin to act as, ``--resolve`` without ``--outcome`` or
    against the mail guard, ``--file`` without ``--title``, a database that cannot be reached
    (``ready``) — before anything is written."""
    if deps.ready is not None:
        from eifi1_server_kit.database.engine import DatabaseUnreachableError

        try:
            await deps.ready()
        except DatabaseUnreachableError as exc:
            # The message, without the driver's traceback over the top of it.
            raise SystemExit(f"\n{exc}\n") from None
    try:
        async with deps.session() as session:
            service = deps.service(session)
            if args.new:
                await _file(deps, session, service, args)
            elif args.resolve_id is not None:
                await _resolve(deps, session, service, args)
            elif args.show is not None:
                await _show(deps, session, service, args)
            else:
                await _list(deps, service, args.all_rows)
    finally:
        if deps.close is not None:
            await deps.close()


def run_feedback_loop(
    deps: FeedbackLoopDeps, argv: Sequence[str] | None = None, *, parser: argparse.ArgumentParser | None = None
) -> None:
    """The app's ``python -m <app>.feedback_loop``: parse ``argv`` (the process's when ``None``)
    with :func:`feedback_loop_parser` or the app's own ``parser``, and run it."""
    args = (parser or feedback_loop_parser()).parse_args(argv)
    asyncio.run(feedback_loop(deps, args))

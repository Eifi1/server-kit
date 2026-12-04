"""The feedback loop (``feedback.loop``, round B of the kit inventory): Kurvenschmiede's
``feedback_loop.py`` on the kit's service. The flows on the in-memory fakes, every refusal
before a write, the guard on the mail, the files on disk, and one pass on SQLite with the
kit's own stores and :func:`~eifi1_server_kit.feedback.sql.first_admin_actor`."""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from eifi1_server_kit.database import DatabaseUnreachableError
from eifi1_server_kit.feedback import (
    QUEUE_STATUSES,
    SHA12_KEY_PATTERN,
    AttachmentUrlPolicy,
    FeedbackActor,
    FeedbackCategory,
    FeedbackEntryKind,
    FeedbackService,
    FeedbackStatus,
    NewFeedback,
    NewFeedbackComment,
    NewFeedbackReply,
    StoredAttachment,
)
from eifi1_server_kit.feedback.loop import (
    LOOP_USER_AGENT,
    USAGE,
    FeedbackLoopDeps,
    LoopFile,
    LoopThread,
    feedback_loop,
    feedback_loop_parser,
    mail_line,
    mail_reaches_nobody,
    page_of,
    queue_line,
    report_text,
    run_feedback_loop,
    save_attachments,
)
from eifi1_server_kit.feedback.sql import (
    SqlFeedbackCommentStore,
    SqlFeedbackReplyStore,
    SqlFeedbackRepository,
    SqlPeopleLookup,
    first_admin_actor,
)
from eifi1_server_kit.feedback.testing import (
    InMemoryAttachmentStorage,
    InMemoryCommentStore,
    InMemoryFeedbackRepository,
    InMemoryPeopleLookup,
    InMemoryReplyStore,
    MemoryFeedbackRow,
    actor,
    fixed_clock,
)
from tests.sql_tables import Base, Feedback, FeedbackComment, FeedbackReply, User, person, report

NOW = datetime(2026, 11, 20, 9, 30, tzinfo=UTC)
POLICY = AttachmentUrlPolicy(SHA12_KEY_PATTERN)
AUTHOR = actor()
ADMIN = actor(id=2, email="admin@example.test", display_name="Ann Admin", is_admin=True)
STRANGER = actor(id=3, email="sam@example.test", display_name="Sam Stranger")
#: Not named by the people lookup, as a demo account is not.
DEMO_ID = 4
NAMES = {AUTHOR.id: ("Ada", "Lovelace"), ADMIN.id: ("Ann", "Admin"), STRANGER.id: ("Sam", "Stranger")}

SCREENSHOT_KEY = "aaaaaaaaaaaa.png"
PDF_KEY = "bbbbbbbbbbbb.pdf"
GONE_KEY = "cccccccccccc.png"

#: A remote database, behind a proxy, with its password in the user part and the query.
REMOTE = "postgresql+asyncpg://kurvenschmiede_app:s3cret@127.0.0.1:5433/kurvenschmiede?password=other"


class Session:
    """The app's session, as far as the loop sees it: it commits."""

    def __init__(self) -> None:
        self.commits = 0

    async def commit(self) -> None:
        self.commits += 1


@dataclass
class World:
    """The fakes one loop runs on, and what it printed."""

    repository: InMemoryFeedbackRepository
    replies: InMemoryReplyStore
    comments: InMemoryCommentStore
    storage: InMemoryAttachmentStorage
    service: FeedbackService[Any]
    session: Session = field(default_factory=Session)
    printed: list[str] = field(default_factory=list)
    opened: int = 0
    closed: int = 0
    admin: FeedbackActor | None = ADMIN
    guard: str | None = None
    sent: list[tuple[str, bool]] = field(default_factory=list)

    @asynccontextmanager
    async def open(self) -> AsyncGenerator[Session]:
        self.opened += 1
        yield self.session

    async def acting_admin(self, session: Any) -> FeedbackActor | None:
        assert session is self.session
        return self.admin

    async def close(self) -> None:
        self.closed += 1

    def deps(self, **options: Any) -> FeedbackLoopDeps:
        values: dict[str, Any] = {
            "session": self.open,
            "service": lambda session: self.service,
            "acting_admin": self.acting_admin,
            "mail_guard": lambda: self.guard,
            "files": lambda session: self.storage,
            "mails_sent": lambda session: list(self.sent),
            "close": self.close,
            "out": self.printed.append,
        }
        values.update(options)
        return FeedbackLoopDeps(**values)

    async def run(self, *argv: str, **options: Any) -> str:
        await feedback_loop(self.deps(**options), feedback_loop_parser().parse_args(list(argv)))
        return "\n".join(self.printed)

    def row(self, feedback_id: int) -> MemoryFeedbackRow:
        return self.repository.rows[feedback_id]


def _world(*, people: bool = True, stores: bool = True) -> World:
    clock = fixed_clock(NOW)
    replies, comments = InMemoryReplyStore(now=clock), InMemoryCommentStore(now=clock)
    repository = InMemoryFeedbackRepository(now=clock, policy=POLICY, replies=replies, comments=comments)
    service: FeedbackService[Any] = FeedbackService(
        repository,
        policy=POLICY,
        now=clock,
        replies=replies if stores else None,
        comments=comments if stores else None,
        people=InMemoryPeopleLookup(NAMES) if people else None,
    )
    return World(repository, replies, comments, InMemoryAttachmentStorage(), service)


async def _report(
    world: World, user_id: int | None, title: str, status: FeedbackStatus, **fields: Any
) -> MemoryFeedbackRow:
    new = NewFeedback(
        user_id=user_id or 0,
        title=title,
        body=fields.pop("body", ""),
        category=fields.pop("category", FeedbackCategory.BUG),
        status=status,
        context=fields.pop("context", None),
        **fields,
    )
    row = await world.repository.add(new)
    row.user_id = user_id
    return row


async def _queue(world: World) -> None:
    """Five reports: one in each of the queue's states, one OPEN, one DONE."""
    await _report(world, AUTHOR.id, "Open one", FeedbackStatus.OPEN)
    await _report(world, STRANGER.id, "Ready one", FeedbackStatus.READY, context={"url": "/curves?x=1"})
    reworked = await _report(world, AUTHOR.id, "Sent back", FeedbackStatus.REWORK, category=FeedbackCategory.IDEA)
    await _report(world, None, "Erased author's", FeedbackStatus.IN_PROGRESS, context={"route": "/gear"})
    await _report(world, DEMO_ID, "Done one", FeedbackStatus.DONE)
    for day in (1, 2):
        await world.replies.add(
            NewFeedbackReply(
                feedback_id=reworked.id,
                author_id=AUTHOR.id,
                body="Not yet",
                kind=FeedbackEntryKind.REWORK,
                created_at=NOW - timedelta(days=day),
            ),
            actor=AUTHOR,
        )
    await world.replies.add(
        NewFeedbackReply(feedback_id=reworked.id, author_id=ADMIN.id, body="Looked", created_at=NOW), actor=ADMIN
    )


# ── The command line ────────────────────────────────────────────────────────


def test_the_parser_s_defaults_are_the_loop_s_rules() -> None:
    args = feedback_loop_parser().parse_args([])
    assert args.status == "IN_EVALUATION", "the reporter looks next; DONE is never the loop's"
    assert args.category == "IDEA"
    assert args.page == ""
    assert not args.all_rows and not args.new
    assert args.show is None and args.resolve_id is None and args.save_attachments_to is None
    parser = feedback_loop_parser()
    assert parser.description == USAGE
    with pytest.raises(SystemExit):
        parser.parse_args(["--file", "--title", "x", "--category", "CRASH"])


def test_the_parser_takes_the_app_s_name_and_words(capsys: pytest.CaptureFixture[str]) -> None:
    parser = feedback_loop_parser(prog="npm run feedback", description="Kurvenschmiede's loop.")
    parser.print_help()
    shown = capsys.readouterr().out
    assert shown.startswith("usage: npm run feedback")
    assert "Kurvenschmiede's loop." in shown


# ── The list ────────────────────────────────────────────────────────────────


async def test_a_bare_run_lists_the_contract_s_queue_by_id_with_names_and_reworks() -> None:
    world = _world()
    await _queue(world)
    printed = await world.run()
    lines = printed.splitlines()
    assert [line.split()[0] for line in lines[:3]] == ["#2", "#3", "#4"]
    assert "Open one" not in printed and "Done one" not in printed
    assert "/curves?x=1" in lines[0] and "(Sam Stranger)" in lines[0]
    assert "IDEA" in lines[1] and "[rework ×2]" in lines[1] and "(Ada Lovelace)" in lines[1]
    assert "/gear" in lines[2] and "(a deleted user)" in lines[2]
    assert lines[-1] == "3 open. --all for everything, --show <id> for one in full."
    assert "@" not in printed, "never an address"
    assert world.session.commits == 0 and world.closed == 1


async def test_the_queue_is_the_app_s_and_all_lists_everything() -> None:
    world = _world()
    await _queue(world)
    printed = await world.run(queue=QUEUE_STATUSES | {FeedbackStatus.OPEN})
    assert "Open one" in printed and "4 open." in printed
    world.printed.clear()
    everything = await world.run("--all")
    assert len(everything.splitlines()) == 5
    assert "Done one" in everything and "(?)" in everything, "an account the lookup does not name"
    assert "open." not in everything


async def test_an_empty_queue_and_an_empty_install_say_so() -> None:
    world = _world()
    await _report(world, AUTHOR.id, "Settled", FeedbackStatus.DONE)
    assert await world.run() == "Nothing open. The queue is empty."
    world.printed.clear()
    assert await _world().run("--all") == "There is no feedback yet."


async def test_without_a_people_lookup_or_stores_nobody_is_named_and_nothing_counted() -> None:
    world = _world(people=False, stores=False)
    await _queue(world)
    printed = await world.run()
    assert "(?)" in printed and "rework" not in printed and "(a deleted user)" in printed


# ── One report ──────────────────────────────────────────────────────────────


async def _shown(world: World) -> MemoryFeedbackRow:
    """A report with everything --show prints."""
    row = await _report(
        world,
        AUTHOR.id,
        "The curve jumps",
        FeedbackStatus.IN_EVALUATION,
        body="It jumps at 40 °C. " * 12,
        context={
            "url": "/curves/7",
            "ua": "Firefox 140",
            "environment": "production",
            "occurrences": 3,
            "last_seen_at": "2026-11-19",
        },
        screenshot_url=POLICY.url_for(SCREENSHOT_KEY),
        attachment_urls=[POLICY.url_for(PDF_KEY), POLICY.url_for(GONE_KEY), "/elsewhere/x.png"],
    )
    world.storage.files[SCREENSHOT_KEY] = (StoredAttachment(b"png-bytes", "image/png", "screen.png"), AUTHOR.id)
    world.storage.files[PDF_KEY] = (StoredAttachment(b"%PDF", "application/pdf", "notes.verylongsuffix"), AUTHOR.id)
    early, late = NOW - timedelta(hours=3), NOW - timedelta(hours=1)
    await world.replies.add(
        NewFeedbackReply(
            feedback_id=row.id,
            author_id=ADMIN.id,
            body="Fixed in 0.5.",
            status_from=FeedbackStatus.IN_PROGRESS,
            status_to=FeedbackStatus.IN_EVALUATION,
            attachment_url=POLICY.url_for(PDF_KEY),
            created_at=late,
        ),
        actor=ADMIN,
    )
    await world.replies.add(
        NewFeedbackReply(feedback_id=row.id, author_id=None, body="Migrated outcome", created_at=early), actor=None
    )
    await world.replies.add(
        NewFeedbackReply(
            feedback_id=row.id,
            author_id=None,
            body="Gone author's rework",
            kind=FeedbackEntryKind.REWORK,
            created_at=late,
        ),
        actor=None,
    )
    seen = await world.comments.add(_comment(row.id, STRANGER.id, "Me too"), actor=STRANGER)
    seen.created_at = NOW - timedelta(hours=2)
    seen.attachment_url = POLICY.url_for(SCREENSHOT_KEY)
    hidden = await world.comments.add(_comment(row.id, STRANGER.id, "Spam"), actor=STRANGER)
    hidden.created_at, hidden.hidden_at = NOW - timedelta(minutes=30), NOW
    erased = await world.comments.add(_comment(row.id, DEMO_ID, "By a demo"), actor=STRANGER)
    erased.created_at, erased.user_id = NOW - timedelta(minutes=10), None
    unnamed = await world.comments.add(_comment(row.id, DEMO_ID, "Unnamed"), actor=STRANGER)
    unnamed.created_at = NOW - timedelta(minutes=5)
    return row


def _comment(feedback_id: int, user_id: int, body: str) -> NewFeedbackComment:
    return NewFeedbackComment(feedback_id=feedback_id, user_id=user_id, body=body)


async def test_show_prints_the_report_its_conversation_in_order_and_its_files() -> None:
    world = _world()
    row = await _shown(world)
    printed = await world.run("--show", str(row.id))
    assert printed.startswith(f"#{row.id}  BUG  IN_EVALUATION\n    The curve jumps\n")
    assert f"    filed by Ada Lovelace on /curves/7 at {NOW:%Y-%m-%d %H:%M}" in printed
    assert "    browser: Firefox 140" in printed
    assert "    build: ? (production)" in printed
    assert "    seen 3 times, last at 2026-11-19" in printed
    assert "It jumps at 40 °C." in printed
    order = [
        "reply by Admin",
        "comment by Sam Stranger",
        "reply by Ann Admin",
        "rework by a deleted user",
        "comment by Sam Stranger at",  # the hidden one
        "comment by a deleted user",
        "comment by ? at",
    ]
    at = 0
    for marker in order:
        at = printed.index(marker, at) + 1
    assert " → IN_EVALUATION:" in printed and "[hidden]" in printed
    assert f"    with {POLICY.url_for(PDF_KEY)}" in printed
    assert f"    with {POLICY.url_for(SCREENSHOT_KEY)}" in printed
    assert f"    screenshot: {POLICY.url_for(SCREENSHOT_KEY)} (9 bytes, screen.png)" in printed
    assert f"    attachment: {POLICY.url_for(PDF_KEY)} (4 bytes, notes.verylongsuffix)" in printed
    assert f"    attachment: {POLICY.url_for(GONE_KEY)} (missing)" in printed
    assert "    attachment: /elsewhere/x.png (missing)" in printed, "not one of the app's URLs"
    assert world.session.commits == 0


async def test_save_attachments_writes_each_file_and_names_the_missing(tmp_path: Path) -> None:
    world = _world()
    row = await _shown(world)
    target = tmp_path / "files"
    printed = await world.run("--show", str(row.id), "--save-attachments", str(target))
    assert (target / f"feedback-{row.id}-1.png").read_bytes() == b"png-bytes"
    assert (target / f"feedback-{row.id}-2").read_bytes() == b"%PDF", "a suffix that is no suffix is dropped"
    assert sorted(path.name for path in target.iterdir()) == [f"feedback-{row.id}-1.png", f"feedback-{row.id}-2"]
    assert f"→ {target / f'feedback-{row.id}-1.png'}" in printed
    assert printed.count("(missing) → (missing)") == 2


async def test_without_a_storage_the_files_are_listed_and_not_saved(tmp_path: Path) -> None:
    world = _world()
    row = await _shown(world)
    printed = await world.run("--show", str(row.id), files=None)
    assert f"screenshot: {POLICY.url_for(SCREENSHOT_KEY)} (not read)" in printed
    with pytest.raises(SystemExit, match="--save-attachments reads the files through the app's storage"):
        await world.run("--show", str(row.id), "--save-attachments", str(tmp_path), files=None)


async def test_show_refuses_an_unknown_report_and_a_missing_admin() -> None:
    world = _world()
    with pytest.raises(SystemExit, match=r"There is no feedback #9\."):
        await world.run("--show", "9")
    world.admin = None
    with pytest.raises(SystemExit, match="There is no admin to act as"):
        await world.run("--show", "9")
    assert world.closed == 2, "closed whatever happened"


async def test_show_without_stores_prints_the_report_alone() -> None:
    world = _world(stores=False)
    row = await _report(world, AUTHOR.id, "Bare", FeedbackStatus.OPEN)
    assert await world.run("--show", str(row.id)) == "\n".join(
        [f"#{row.id}  BUG  OPEN", "    Bare", f"    filed by Ada Lovelace on — at {NOW:%Y-%m-%d %H:%M}"]
    )


# ── A verdict ───────────────────────────────────────────────────────────────


async def test_resolve_writes_a_reply_as_the_admin_parks_it_in_evaluation_and_commits_once() -> None:
    world = _world()
    row = await _report(world, AUTHOR.id, "Broken", FeedbackStatus.IN_PROGRESS)
    world.sent = [("feedback_answered", True)]
    printed = await world.run("--resolve", str(row.id), "--outcome", "  Fixed in 0.5.  ")
    assert printed == f"#{row.id} → IN_EVALUATION — the reporter was mailed"
    [(reply, by)] = world.replies.added
    assert by == ADMIN and reply.author_id == ADMIN.id and reply.body == "Fixed in 0.5."
    assert reply.status_to == FeedbackStatus.IN_EVALUATION
    assert world.row(row.id).status == FeedbackStatus.IN_EVALUATION
    assert world.session.commits == 1


async def test_resolve_takes_a_status_and_corrects_the_page() -> None:
    world = _world()
    row = await _report(world, AUTHOR.id, "Elsewhere", FeedbackStatus.READY, context={"url": "/old", "ua": "x"})
    printed = await world.run(
        "--resolve", str(row.id), "--status", "POSTPONED", "--outcome", "Later", "--page", "/hysteresis?tab=2"
    )
    assert printed == f"#{row.id} → POSTPONED — no mail (nobody following the report gets these)"
    assert world.row(row.id).context == {"url": "/hysteresis?tab=2", "route": "/hysteresis", "ua": "x"}
    assert world.repository.writes == [("add", row.id), ("apply", row.id), ("apply", row.id)]


async def test_resolve_without_a_mail_record_says_nothing_of_mail() -> None:
    world = _world()
    row = await _report(world, AUTHOR.id, "Quiet", FeedbackStatus.READY)
    assert await world.run("--resolve", str(row.id), "--outcome", "Done", mails_sent=None) == (
        f"#{row.id} → IN_EVALUATION"
    )


@pytest.mark.parametrize(
    ("argv", "setup", "refusal"),
    [
        (["--resolve", "1"], None, "--resolve needs --outcome"),
        (["--resolve", "1", "--outcome", "x"], "guard", "the mail would be printed"),
        (["--resolve", "1", "--outcome", "x"], "no admin", "There is no admin to act as"),
        (["--resolve", "9", "--outcome", "x"], None, "There is no feedback #9."),
    ],
)
async def test_resolve_refuses_before_anything_is_written(argv: list[str], setup: str | None, refusal: str) -> None:
    world = _world()
    await _report(world, AUTHOR.id, "Broken", FeedbackStatus.READY)
    if setup == "guard":
        world.guard = mail_reaches_nobody("console", database_url=REMOTE, database_is_local=False, app="ks")
    elif setup == "no admin":
        world.admin = None
    with pytest.raises(SystemExit, match=refusal):
        await world.run(*argv)
    assert world.replies.added == [] and world.repository.writes == [("add", 1)]
    assert world.session.commits == 0


async def test_an_empty_outcome_is_refused_by_the_kit_s_bounds_before_a_read() -> None:
    world = _world()
    with pytest.raises(ValidationError):
        await world.run("--resolve", "1", "--outcome", "   ")
    assert world.repository.writes == []


# ── Filing ──────────────────────────────────────────────────────────────────


async def test_file_files_under_the_first_admin_from_no_browser() -> None:
    world = _world()
    printed = await world.run("--file", "--title", "Split off", "--body", "The second half", "--category", "BUG")
    row = world.row(1)
    assert printed == "#1 filed — Split off"
    assert row.user_id == ADMIN.id and row.category == FeedbackCategory.BUG and row.body == "The second half"
    assert row.context is not None
    assert {key: row.context[key] for key in ("url", "route", "ua")} == {"url": "", "route": "", "ua": LOOP_USER_AGENT}
    assert world.session.commits == 1


async def test_file_records_the_page_and_defaults_to_an_idea() -> None:
    world = _world()
    await world.run("--file", "--title", "Idea", "--page", "/gear?id=3")
    row = world.row(1)
    assert row.category == FeedbackCategory.IDEA and row.body == ""
    assert row.context is not None and (row.context["url"], row.context["route"]) == ("/gear?id=3", "/gear")


async def test_file_refuses_without_a_title_or_an_admin() -> None:
    world = _world()
    with pytest.raises(SystemExit, match=r"--file needs --title\."):
        await world.run("--file")
    world.admin = None
    with pytest.raises(SystemExit, match="There is no admin to act as"):
        await world.run("--file", "--title", "x")
    assert world.repository.rows == {}


# ── The pure parts ──────────────────────────────────────────────────────────


def test_the_mail_line_says_who_was_told() -> None:
    assert mail_line([]) == "no mail (nobody following the report gets these)"
    assert mail_line([("feedback_answered", True)]) == "the reporter was mailed"
    assert mail_line([("a", True), ("a", True)]) == "2 people following the report were mailed"
    assert mail_line([("a", True), ("a", False), ("a", False)]) == "2 of 3 mails were NOT sent"


def test_the_guard_refuses_the_console_against_a_database_that_is_not_this_machine_s() -> None:
    refusal = mail_reaches_nobody("console", database_url=REMOTE, database_is_local=False, app="kurvenschmiede")
    assert refusal is not None
    assert "KURVENSCHMIEDE_EMAIL_BACKEND is console here" in refusal
    assert "KURVENSCHMIEDE_RESEND_API_KEY" in refusal
    assert "the database at 127.0.0.1:5433/kurvenschmiede is not" in refusal
    assert "s3cret" not in refusal and "other" not in refusal and "kurvenschmiede_app" not in refusal
    assert mail_reaches_nobody("resend", database_url=REMOTE, database_is_local=False, app="ks") is None
    assert mail_reaches_nobody("console", database_url=REMOTE, database_is_local=True, app="ks") is None
    socket = mail_reaches_nobody(
        "console", database_url="postgresql://u:p@/keksdose?host=/cloudsql/x", database_is_local=False, app="kd"
    )
    assert socket is not None and "the database at /keksdose is not" in socket and "cloudsql" not in socket


def test_page_of_reads_the_url_then_the_route() -> None:
    row = MemoryFeedbackRow(1, 1, "t", "", FeedbackCategory.BUG, FeedbackStatus.OPEN, None, None, None, NOW, NOW)
    assert page_of(row) == ""
    row.context = {"route": "/a"}
    assert page_of(row) == "/a"
    row.context = {"url": "/a?b=1", "route": "/a"}
    assert page_of(row) == "/a?b=1"


def test_the_formatters_read_a_sql_row_s_strings_as_its_enums() -> None:
    """A SQL row holds its status and category as strings; the fakes as enums."""

    @dataclass
    class Row:
        id: int = 7
        user_id: int | None = 1
        status: str = "READY"
        category: str = "QUESTION"
        title: str = "Strings"
        body: str = ""
        context: dict[str, Any] | None = None
        crash_fingerprint: str | None = None
        screenshot_url: str | None = None
        attachment_urls: list[str] | None = None
        created_at: datetime = NOW

    line = queue_line(Row(), "Ada")
    assert line.split()[:4] == ["#7", "READY", "QUESTION", "—"] and line.endswith("Strings   (Ada)")
    assert report_text(Row(), "Ada", LoopThread()).startswith("#7  QUESTION  READY")
    shown = report_text(Row(), "Ada", files=[LoopFile("/api/v1/feedback/attachments/x.png", b"x")])
    assert "    attachment: /api/v1/feedback/attachments/x.png (1 bytes)" in shown


def test_save_attachments_keeps_a_short_suffix_from_the_url_when_there_is_no_name(tmp_path: Path) -> None:
    saved = save_attachments(3, [LoopFile("/api/v1/feedback/attachments/k.pdf", b"x"), LoopFile("/u")], tmp_path)
    assert saved[0].saved == str(tmp_path / "feedback-3-1.pdf") and saved[1].saved == "(missing)"
    assert LoopFile("/u", read=False).size == "not read"


# ── The entry point ─────────────────────────────────────────────────────────


def test_run_feedback_loop_parses_the_line_and_runs_it() -> None:
    world = _world()
    run_feedback_loop(world.deps(), ["--file", "--title", "From the shell"])
    assert world.printed == ["#1 filed — From the shell"] and world.opened == 1 and world.closed == 1
    world.printed.clear()
    run_feedback_loop(world.deps(), ["--all"], parser=feedback_loop_parser(prog="loop"))
    assert world.printed[0].startswith("#1 ")


def test_an_unreachable_database_is_its_sentence_and_no_session_opens() -> None:
    world = _world()

    async def unreachable() -> None:
        raise DatabaseUnreachableError("Cannot reach the database at 127.0.0.1:5433/ks")

    with pytest.raises(SystemExit) as refused:
        run_feedback_loop(world.deps(ready=unreachable), [])
    assert refused.value.code == "\nCannot reach the database at 127.0.0.1:5433/ks\n"
    assert world.opened == 0


async def test_a_reachable_database_is_asked_first_and_the_default_commit_is_the_session_s() -> None:
    world = _world()
    asked: list[str] = []

    async def ready() -> None:
        asked.append("ready")

    deps = world.deps(ready=ready, close=None)
    await feedback_loop(deps, feedback_loop_parser().parse_args(["--file", "--title", "x"]))
    assert asked == ["ready"] and world.session.commits == 1 and world.closed == 0


# ── On SQLite, with the kit's stores ────────────────────────────────────────


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)

    @event.listens_for(engine.sync_engine, "connect")
    def on(connection: Any, record: Any) -> None:
        connection.execute("PRAGMA foreign_keys=ON")

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


def _sql_service(session: AsyncSession) -> FeedbackService[Any]:
    return FeedbackService(
        SqlFeedbackRepository(session, Feedback, accounts=User, policy=POLICY, replies=FeedbackReply),
        policy=POLICY,
        replies=SqlFeedbackReplyStore(session, FeedbackReply, policy=POLICY),
        comments=SqlFeedbackCommentStore(session, FeedbackComment, policy=POLICY),
        people=SqlPeopleLookup(session, User),
    )


async def test_first_admin_actor_is_the_active_admin_with_the_lowest_id(engine: AsyncEngine) -> None:
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as session:
        assert await first_admin_actor(session, User, role="ADMIN") is None
        member = await person(session, User, "member@example.test")
        gone = await person(session, User, "gone@example.test", first="Old", last="Admin")
        gone.role, gone.is_active = "ADMIN", False
        first = await person(session, User, "first@example.test", first="Ann", last="Admin")
        second = await person(session, User, "second@example.test", first="Bo", last="Admin")
        first.role = second.role = "ADMIN"
        await session.flush()
        found = await first_admin_actor(session, User, role="ADMIN")
    assert found == FeedbackActor(
        id=first.id, email="first@example.test", display_name="Ann Admin", is_admin=True, is_demo=False, role="ADMIN"
    )
    assert member.id < gone.id < first.id


async def test_the_loop_runs_on_the_kit_s_sql_stores(engine: AsyncEngine) -> None:
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as session:
        author = await person(session, User, "ada@example.test")
        admin = await person(session, User, "admin@example.test", first="Ann", last="Admin")
        admin.role = "ADMIN"
        await SqlFeedbackRepository(session, Feedback, accounts=User).add(report(author.id, "On SQLite"))
        await session.commit()
    printed: list[str] = []
    deps = FeedbackLoopDeps(
        session=sessions,
        service=_sql_service,
        acting_admin=lambda session: first_admin_actor(session, User, role="ADMIN"),
        mail_guard=lambda: None,
        out=printed.append,
    )

    async def run(*argv: str) -> None:
        await feedback_loop(deps, feedback_loop_parser().parse_args(list(argv)))

    await run("--all")
    assert printed[-1].split()[:2] == ["#1", "OPEN"] and printed[-1].endswith("On SQLite   (Ada Lovelace)")
    await run("--resolve", "1", "--status", "READY", "--outcome", "Released", "--page", "/curves?x=1")
    assert printed[-1] == "#1 → READY"
    await run()
    assert "/curves?x=1" in printed[-2] and printed[-1].startswith("\n1 open.")
    await run("--show", "1")
    assert "reply by Ann Admin at" in printed[-1] and "→ READY:" in printed[-1]
    async with sessions() as session:
        row = await session.get(Feedback, 1)
        assert row is not None and row.context is not None and row.context["route"] == "/curves"

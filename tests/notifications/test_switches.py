"""The stored switches' flows (0.34, round B of the kit inventory): the settings' ``GET`` and
``PATCH`` and the one-click unsubscribe over the port — keksdose's, Kurvenschmiede's and kastlan's
services as one — on the fake, and the port's contract suite."""

from __future__ import annotations

from collections.abc import Mapping

import pytest
from pydantic import SecretStr

from eifi1_server_kit.notifications import (
    NotificationChannelError,
    NotificationType,
    NotificationTypeError,
    NotificationTypes,
    StoredSwitches,
    TypeSwitches,
    TypeSwitchesPatch,
    UnsubscribeTokenError,
    unsubscribe_token,
)
from eifi1_server_kit.notifications.switches import NotificationSwitches, Unsubscribed
from eifi1_server_kit.notifications.testing import InMemoryNotificationSwitchStore, check_notification_switch_store

SECRET = "the-unsubscribe-secret"
#: keksdose's shape: push, an e-mail type for the admins, a type that sends no mail.
TYPES = NotificationTypes(
    NotificationType("feedback_answered", app=True, email=True),
    NotificationType("share_granted", app=False, email=False),
    NotificationType("support_chat", app=True, quiet=False),
    NotificationType("feedback_received", app=True, email=True),
)
#: A member's narrowing: no admin alert.
MEMBER = TYPES.receivable(lambda item: item.id != "feedback_received")


def service(store: InMemoryNotificationSwitchStore) -> NotificationSwitches:
    return NotificationSwitches(store, TYPES)


async def test_the_get_answers_every_receivable_type_with_its_defaults() -> None:
    store = InMemoryNotificationSwitchStore(
        {1: {"share_granted": StoredSwitches(email=True), "gone": StoredSwitches()}}
    )
    switches = await service(store).switches(1, MEMBER)
    assert list(switches) == ["feedback_answered", "share_granted", "support_chat"]
    assert switches["share_granted"] == TypeSwitches(app=False, push=False, email=True)
    assert switches["support_chat"] == TypeSwitches(app=True, push=True, email=None)


async def test_the_patch_writes_what_changed_and_answers_the_whole_resource() -> None:
    store = InMemoryNotificationSwitchStore({1: {"feedback_answered": StoredSwitches(app=False)}})
    answer = await service(store).update(
        1,
        MEMBER,
        {
            "feedback_answered": None,
            "share_granted": TypeSwitchesPatch(email=True),
            "support_chat": TypeSwitchesPatch(push=False),
        },
    )
    assert answer["feedback_answered"] == TypeSwitches(app=True, push=True, email=True)
    assert answer["share_granted"].email is True and answer["support_chat"] == TypeSwitches(
        app=True, push=False, email=None
    )
    assert store.rows[1] == {"share_granted": StoredSwitches(email=True), "support_chat": StoredSwitches(push=False)}


async def test_a_patch_naming_nothing_writes_nothing() -> None:
    store = InMemoryNotificationSwitchStore()
    assert (await service(store).update(1, MEMBER, None))["feedback_answered"].email is True
    await service(store).update(1, MEMBER, {})
    assert store.writes == []


async def test_a_refused_patch_writes_nothing() -> None:
    store = InMemoryNotificationSwitchStore()
    with pytest.raises(NotificationTypeError):
        await service(store).update(1, MEMBER, {"feedback_received": TypeSwitchesPatch(email=False)})
    with pytest.raises(NotificationChannelError):
        await service(store).update(1, MEMBER, {"support_chat": TypeSwitchesPatch(email=False)})
    assert store.writes == []


async def test_stopping_one_type_keeps_its_other_switches() -> None:
    store = InMemoryNotificationSwitchStore({1: {"feedback_answered": StoredSwitches(app=False, push=True)}})
    await service(store).stop_emails(1, type_id="feedback_answered")
    assert store.rows[1] == {"feedback_answered": StoredSwitches(app=False, push=True, email=False)}


async def test_stopping_every_type_turns_off_each_that_sends_mail() -> None:
    store = InMemoryNotificationSwitchStore()
    await service(store).stop_emails(1)
    assert store.rows[1] == {
        "feedback_answered": StoredSwitches(email=False),
        "share_granted": StoredSwitches(email=False),
        "feedback_received": StoredSwitches(email=False),
    }


async def test_a_type_without_mail_an_unknown_one_or_a_gone_account_changes_nothing() -> None:
    store = InMemoryNotificationSwitchStore(accounts={1})
    await service(store).stop_emails(1, type_id="support_chat")
    await service(store).stop_emails(1, type_id="retired_type")
    await service(store).stop_emails(2)
    assert store.writes == []


async def test_a_valid_token_turns_its_type_off_or_every_type() -> None:
    store = InMemoryNotificationSwitchStore()
    token = unsubscribe_token(SECRET, 1, "feedback_answered")
    assert await service(store).unsubscribe(SECRET, token) == Unsubscribed(stopped="these")
    assert store.rows[1] == {"feedback_answered": StoredSwitches(email=False)}
    assert await service(store).unsubscribe(SecretStr(SECRET), token, every=True) == Unsubscribed(stopped="all")
    assert set(store.rows[1]) == {"feedback_answered", "share_granted", "feedback_received"}
    assert (await service(store).unsubscribe(SECRET.encode(), token)).stopped == "these"


async def test_a_token_is_answered_the_same_for_an_account_that_is_gone() -> None:
    store = InMemoryNotificationSwitchStore(accounts=set())
    assert await service(store).unsubscribe(SECRET, unsubscribe_token(SECRET, 9, "feedback_answered")) == Unsubscribed(
        stopped="these"
    )
    assert store.writes == []


async def test_a_bad_token_or_no_secret_is_400() -> None:
    store = InMemoryNotificationSwitchStore()
    token = unsubscribe_token(SECRET, 1, "feedback_answered")
    for secret in (None, "", SecretStr(""), b""):
        with pytest.raises(UnsubscribeTokenError):
            await service(store).unsubscribe(secret, token)
    with pytest.raises(UnsubscribeTokenError):
        await service(store).unsubscribe("another-secret", token)
    assert store.writes == []


async def test_a_claim_that_is_no_integer_id_changes_nothing() -> None:
    """Only another app sharing the secret signs a UUID: answered, nothing written."""
    store = InMemoryNotificationSwitchStore()
    token = unsubscribe_token(SECRET, "0b7c4b0e-2c0f-4a1e-9a39-2f1d1c7e9b11", "feedback_answered")
    assert (await service(store).unsubscribe(SECRET, token, every=True)).stopped == "all"
    assert store.writes == []


async def test_the_fake_keeps_the_contract() -> None:
    await check_notification_switch_store(
        InMemoryNotificationSwitchStore(accounts={1, 2}), user_id=1, other_user_id=2, missing_user_id=3
    )
    await check_notification_switch_store(
        InMemoryNotificationSwitchStore(accounts={1, 2}),
        user_id=1,
        other_user_id=2,
        missing_user_id=3,
        channels=("email",),
    )


async def test_the_suite_s_own_refusals() -> None:
    store = InMemoryNotificationSwitchStore()
    with pytest.raises(ValueError, match="two different accounts"):
        await check_notification_switch_store(store, user_id=1, other_user_id=1, missing_user_id=3)
    with pytest.raises(ValueError, match="e-mail switch"):
        await check_notification_switch_store(store, user_id=1, other_user_id=2, missing_user_id=3, channels=("app",))


class _KeepsUnsetRows(InMemoryNotificationSwitchStore):
    """A store that keeps a row whose switches are all unset (Kurvenschmiede's before 0.34)."""

    async def write(self, user_id: int, changed: Mapping[str, StoredSwitches]) -> None:
        self.rows.setdefault(user_id, {}).update(changed)


async def test_the_suite_names_a_broken_promise() -> None:
    with pytest.raises(AssertionError, match="loses its row"):
        await check_notification_switch_store(
            _KeepsUnsetRows(accounts={1, 2}), user_id=1, other_user_id=2, missing_user_id=3
        )

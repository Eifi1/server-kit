"""The ring's setting and the startup gate (0.34): Kurvenschmiede's ``effective_data_keys``,
``data_keys_are_default`` and ``is_local_database``, through ``check_startup``."""

from __future__ import annotations

import base64
import logging

import pytest
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from eifi1_server_kit.at_rest import (
    AtRestSettings,
    generate_key,
    key_ring_is_shipped,
    key_ring_problems,
    key_ring_spec,
    new_key_entry,
)
from eifi1_server_kit.settings import StartupRefusedError, check_startup

# The repository's own rings, as an app ships them: in the code, therefore no secret at all.
DEV = "dev:" + base64.b64encode(b"garden-planner-dev-only-NOTSECRE").decode()
SUITE = "suite:" + base64.b64encode(b"garden-planner-test-suite-key-32").decode()
SHIPPED = (DEV, SUITE)
NAME = "GARDEN_DATA_KEYS"


class _Settings(BaseSettings, AtRestSettings):
    model_config = SettingsConfigDict(env_prefix="GARDEN_")


def test_the_setting_is_the_apps_variable_and_never_in_a_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _Settings().data_keys is None
    entry = new_key_entry("k1")
    monkeypatch.setenv("GARDEN_DATA_KEYS", entry)
    settings = _Settings()
    assert settings.data_keys is not None and settings.data_keys.get_secret_value() == entry
    assert entry not in repr(settings)
    assert AtRestSettings.model_validate(settings).data_keys == settings.data_keys


def test_a_laptop_runs_on_the_development_ring_and_a_deployment_never() -> None:
    mine = new_key_entry("k1")
    assert key_ring_spec(f" {mine} ", development=DEV, deployed=True) == mine
    assert key_ring_spec(SecretStr(mine), development=DEV, deployed=False) == mine
    assert key_ring_spec(None, development=DEV, deployed=False) == DEV
    assert key_ring_spec("  ", development=DEV, deployed=True) == ""


def test_a_deployment_on_a_shipped_key_does_not_start_and_a_laptop_is_told(caplog: pytest.LogCaptureFixture) -> None:
    for configured in (DEV, f"{new_key_entry('k2')},{SUITE}"):
        problems = key_ring_problems(configured, name=NAME, shipped=SHIPPED)
        assert len(problems) == 1 and "which is in the repository" in problems[0]
        with pytest.raises(StartupRefusedError, match=rf"Refusing to start a deployment: {NAME} holds the key"):
            check_startup(problems, deployed=True)
        with caplog.at_level(logging.WARNING, logger="eifi1_server_kit.settings"):
            check_startup(problems, deployed=False)
        assert "Development only." in caplog.text
    unset = key_ring_problems(None, name=NAME, shipped=SHIPPED)
    assert unset == [f"{NAME} is not set"]
    with pytest.raises(StartupRefusedError, match=f"{NAME} is not set"):
        check_startup(unset, deployed=True)


def test_a_deployments_own_ring_passes() -> None:
    assert key_ring_problems(SecretStr(new_key_entry("k1")), name=NAME, shipped=SHIPPED) == []
    assert key_ring_problems(new_key_entry("k1"), name=NAME) == []
    assert key_ring_problems(new_key_entry("k1"), name=NAME, shipped=DEV) == []  # one spec alone


@pytest.mark.parametrize(
    ("configured", "problem"),
    [
        ("change-me", f"{NAME} is a placeholder, public in the repository"),
        (f"k1:{generate_key()},b c", f"{NAME}: entry 2 is not kid:base64key"),
        (f"zeros:{base64.b64encode(bytes(32)).decode()}", f"{NAME}: the key 'zeros' is not random; generate one"),
    ],
)
def test_what_is_no_ring_or_no_random_key_is_said(configured: str, problem: str) -> None:
    problems = key_ring_problems(configured, name=NAME, shipped=SHIPPED)
    assert problems[0].startswith(problem) and len(problems) == 1


def test_a_key_that_is_another_secret_is_said() -> None:
    """kastlan's rule for the ring: a seal key (or a JWT secret) pasted as a data key ties them."""
    key = generate_key()
    problems = key_ring_problems(
        f"k2:{generate_key()},k1:{key}",
        name=NAME,
        distinct_from={"GARDEN_TOTP_SEAL_KEY": SecretStr(f" {key} "), "GARDEN_JWT_SECRET": "x" * 40, "UNSET": None},
    )
    assert problems == [f"{NAME}: the key 'k1' is the same as GARDEN_TOTP_SEAL_KEY; each must be its own"]
    assert all(key not in problem for problem in problems)


def test_only_shipped_keys_are_evidence_of_a_local_database() -> None:
    assert key_ring_is_shipped(DEV, SHIPPED) is True
    assert key_ring_is_shipped(SecretStr(f"{SUITE},{DEV}"), SHIPPED) is True
    assert key_ring_is_shipped(f"{new_key_entry('k2')},{DEV}", SHIPPED) is False
    assert key_ring_is_shipped(DEV, ()) is False
    assert key_ring_is_shipped("", SHIPPED) is False
    assert key_ring_is_shipped("unreadable", SHIPPED) is False

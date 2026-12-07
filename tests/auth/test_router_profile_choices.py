"""The app's choices on the account (0.36, keksdose's Simple/Enhanced round): one name may be
enough (``AuthDeps.last_name_required``), and the feature level and areas
(``AuthDeps.feature_levels``, ``feature_areas``). Both opt-in: an app that sets nothing answers
as in 0.35.

No ``from __future__ import annotations``: FastAPI reads the models below.
"""

import json
from typing import Any, cast

import pytest
from pydantic import BaseModel

from eifi1_server_kit.auth import ProfileUpdate, RegisterRequest, TokenResponse, UserResponse
from eifi1_server_kit.auth.router import AuthDeps, auth_router
from tests.auth._world import World
from tests.auth_fakes import FeatureUser

LEVELS = ("simple", "enhanced")
AREAS = ("shopping", "assets", "tax")
SIGN_UP = {"email": "ada@example.com", "password": "correct horse battery", "first_name": "Ada", "locale": "en"}


class OneNameUser(UserResponse):
    last_name_required = False


def _deps(world: World, **changes: Any) -> AuthDeps:
    values = {name: getattr(world.deps, name) for name in AuthDeps.__dataclass_fields__}
    values.update(changes)
    return AuthDeps(**values)


# --- one name may be enough ------------------------------------------------------------------


async def test_left_alone_an_empty_last_name_is_0_35_s_422(world: World) -> None:
    """The contract's 422 (``install_contract_error_handlers``: type, loc and msg), as before."""
    response = await world.call("POST", "/auth/register", json={**SIGN_UP, "last_name": " "})
    assert response.status_code == 422
    assert response.json()["detail"] == [
        {"type": "string_too_short", "loc": ["body", "last_name"], "msg": "String should have at least 1 character"}
    ]
    token = await world.token_of(world.account())
    refused = await world.call("PATCH", "/auth/me", token=token, json={"last_name": ""})
    assert refused.status_code == 422 and refused.json()["detail"][0]["type"] == "string_too_short"


async def test_where_one_name_is_enough_it_signs_up_and_is_never_asked_for_another() -> None:
    world = World(last_name_required=False, me_model=OneNameUser)
    async with world.client:
        signed_up = await world.call("POST", "/auth/register", json={**SIGN_UP, "last_name": ""})
        assert signed_up.status_code == 201, signed_up.text
        session = signed_up.json()
        assert (session["user"]["last_name"], session["user"]["name_incomplete"]) == ("", False)
        token = session["access_token"]
        me = (await world.call("GET", "/auth/me", token=token)).json()
        assert (me["display_name"], me["name_incomplete"]) == ("Ada", False)
        named = await world.call("PATCH", "/auth/me", token=token, json={"last_name": "Lovelace"})
        assert named.json()["display_name"] == "Ada Lovelace"
        cleared = await world.call("PATCH", "/auth/me", token=token, json={"last_name": " "})
        assert cleared.status_code == 200 and cleared.json()["last_name"] == ""
        assert world.users.rows[1].last_name == "", "the profile clears it"
        no_first = await world.call("PATCH", "/auth/me", token=token, json={"first_name": ""})
        assert no_first.status_code == 422, "a first name is still required"


async def test_the_router_sets_the_knob_on_the_app_s_own_bodies_the_answer_says_it_itself() -> None:
    """keksdose's subclasses: the router sets the knob on each body that says nothing, keeping
    its name, so the OpenAPI names no new schema; the answer says it itself, as the demo's
    start answers the same class."""

    class Register(RegisterRequest):
        reporting_currency: str | None = None

    class Profile(ProfileUpdate):
        pass

    class Me(UserResponse):
        last_name_required = False
        is_demo: bool = False

    world = World(last_name_required=False, register_model=Register, profile_model=Profile, me_model=Me)
    async with world.client:
        signed_up = await world.call(
            "POST", "/auth/register", json={**SIGN_UP, "last_name": "", "reporting_currency": "CHF"}
        )
        assert signed_up.status_code == 201, signed_up.text
        assert signed_up.json()["user"]["name_incomplete"] is False
        token = signed_up.json()["access_token"]
        assert (await world.call("PATCH", "/auth/me", token=token, json={"last_name": ""})).status_code == 200
        schemas = world.app.openapi()["components"]["schemas"]
        assert {"Register", "Profile", "Me"} <= set(schemas)
        assert "minLength" not in schemas["Register"]["properties"]["last_name"]
    assert Register.last_name_required and Profile.last_name_required, "the app's own classes are left as they are"


async def test_a_model_that_already_says_so_is_taken_as_it_is() -> None:
    world = World(last_name_required=False, me_model=OneNameUser, token_model=TokenResponse[OneNameUser])
    async with world.client:
        signed_up = await world.call("POST", "/auth/register", json={**SIGN_UP, "last_name": ""})
        assert signed_up.json()["user"]["name_incomplete"] is False


def test_a_model_that_disagrees_is_refused_when_the_router_is_built() -> None:
    """The sign-up must never take one name that the prompt then asks to complete."""
    world = World()

    class OneNameRegister(RegisterRequest):
        last_name_required = False

    with pytest.raises(ValueError, match=r"OneNameRegister.last_name_required False disagrees with AuthDeps"):
        auth_router(_deps(world, register_model=OneNameRegister))
    with pytest.raises(ValueError, match=r"me_model OneNameUser.last_name_required False disagrees"):
        auth_router(_deps(world, me_model=OneNameUser))
    with pytest.raises(ValueError, match=r"me_model UserResponse.last_name_required True disagrees.* = False"):
        auth_router(_deps(world, last_name_required=False))
    with pytest.raises(ValueError, match=r"token_model's user UserResponse.last_name_required True disagrees"):
        auth_router(
            _deps(world, last_name_required=False, me_model=OneNameUser, token_model=TokenResponse[UserResponse])
        )
    with pytest.raises(ValueError, match=r"token_model's user OneNameUser.last_name_required False disagrees"):
        auth_router(_deps(world, token_model=TokenResponse[OneNameUser]))
    one = {"last_name_required": False, "me_model": OneNameUser}
    auth_router(_deps(world, **one, token_model=TokenResponse[OneNameUser]))
    auth_router(_deps(world, **one, token_model=TokenResponse))


def test_a_me_model_the_app_wrote_out_answers_its_own_way() -> None:
    """Kurvenschmiede's written-out answer (0.34.1) has no knob: the router leaves it alone."""

    class WrittenOut(BaseModel):
        id: int
        name_incomplete: bool

    auth_router(_deps(World(), last_name_required=False, me_model=WrittenOut))


# --- the feature level and areas -------------------------------------------------------------


async def test_left_alone_the_profile_takes_no_feature_field_and_me_answers_none(world: World) -> None:
    token = await world.token_of(world.account())
    me = (await world.call("GET", "/auth/me", token=token)).json()
    assert (me["feature_level"], me["feature_areas"]) == (None, None), "no columns: None"
    applied = len(world.users.applied)
    bodies: tuple[dict[str, Any], ...] = ({"feature_level": "simple"}, {"feature_areas": []})
    for body in bodies:
        response = await world.call("PATCH", "/auth/me", token=token, json=body)
        assert response.status_code == 422 and response.json()["detail"][0]["loc"] == ["body", next(iter(body))]
    assert len(world.users.applied) == applied, "nothing written"


async def test_the_profile_writes_the_level_and_areas_the_app_offers() -> None:
    world = World(features=True, feature_levels=LEVELS, feature_areas=AREAS)
    async with world.client:
        user = cast(FeatureUser, world.account())
        token = await world.token_of(user)
        fresh = (await world.call("GET", "/auth/me", token=token)).json()
        assert (fresh["feature_level"], fresh["feature_areas"]) == (None, None), "never chosen"
        response = await world.call(
            "PATCH", "/auth/me", token=token, json={"feature_level": "enhanced", "feature_areas": ["tax", "shopping"]}
        )
        assert response.status_code == 200, response.text
        assert (response.json()["feature_level"], response.json()["feature_areas"]) == ("enhanced", ["shopping", "tax"])
        assert (user.feature_level, user.feature_areas) == ("enhanced", ["shopping", "tax"])
        for body, loc in (
            ({"feature_level": "expert"}, "feature_level"),
            ({"feature_areas": ["garden"]}, "feature_areas"),
            ({"feature_areas": ["tax", "tax"]}, "feature_areas"),
            ({"feature_level": None}, "body"),
        ):
            refused = await world.call("PATCH", "/auth/me", token=token, json=body)
            assert refused.status_code == 422, body
            assert refused.json()["detail"][0]["loc"][-1] == loc
        assert user.feature_level == "enhanced", "nothing refused was written"
        schema = world.app.openapi()["components"]["schemas"]["ProfileUpdate"]["properties"]
        assert schema["feature_level"]["anyOf"][0]["enum"] == list(LEVELS)


async def test_a_demo_explores_the_levels_its_other_picks_stay_on_its_device() -> None:
    """A demo's level and areas are written, its language is not (the module's rule)."""
    world = World(features=True, feature_levels=LEVELS, feature_areas=AREAS)
    async with world.client:
        demo = cast(FeatureUser, world.account(is_demo=True))
        token = await world.token_of(demo)
        response = await world.call(
            "PATCH", "/auth/me", token=token, json={"feature_level": "enhanced", "feature_areas": [], "locale": "fr"}
        )
        assert response.status_code == 200, response.text
        assert (demo.feature_level, demo.feature_areas, demo.locale) == ("enhanced", [], "en")


def test_a_profile_model_whose_vocabulary_disagrees_is_refused_when_the_router_is_built() -> None:
    class Profile(ProfileUpdate):
        feature_levels = ("basic", "full")

    world = World()
    with pytest.raises(ValueError, match=r"Profile.feature_levels \('basic', 'full'\) disagrees"):
        auth_router(_deps(world, feature_levels=LEVELS, profile_model=Profile))
    auth_router(_deps(world, profile_model=Profile))  # AuthDeps says nothing: the app's own list


async def test_the_export_names_the_level_and_areas_where_the_account_has_them(world: World) -> None:
    token = await world.token_of(world.account())
    plain = json.loads((await world.call("GET", "/auth/me/export", token=token)).content)["account"]
    assert "feature_level" not in plain and "feature_areas" not in plain, "as in 0.35"
    featured = World(features=True)
    async with featured.client:
        user = featured.account(feature_level="simple", feature_areas=["tax"])
        token = await featured.token_of(user)
        account = json.loads((await featured.call("GET", "/auth/me/export", token=token)).content)["account"]
        assert (account["feature_level"], account["feature_areas"]) == ("simple", ["tax"])
        assert list(account).index("feature_level") == list(account).index("device_timezone") + 1

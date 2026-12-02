"""The dev switch's two routes as one router factory: ``dev_switch_router(DevSwitchDeps(...))``.

The top-bar contract §2.7, §6.1–§6.3 in ``Eifi1/ui-kit``, behind the ``fastapi`` extra
(``eifi1-server-kit[fastapi]``). :mod:`eifi1_server_kit.dev_switch` has the rules — the gate,
the body, the validator, the refusals — and each app wrote the same two routes around them
(keksdose, Kurvenschmiede and kastlan ``adapters/api/dev_router.py``, 90–125 lines each; round
A of the kit inventory A8). The routes are this module's; what a switch WRITES stays the app's,
behind :class:`DevSwitcher`::

    class KurvenschmiedeSwitcher:  # the caller's own row, on the request's session
        def __init__(self, session: AsyncSession, user: User) -> None: ...
        async def current(self) -> DevSwitchAnswer: ...
        async def switch(self, request: DevSwitchRequest) -> DevSwitchAnswer: ...

    async def switcher(user: User = Depends(not_a_demo), session: AsyncSession = Depends(db_session)):
        return KurvenschmiedeSwitcher(session, user)

    if dev_switch_on(settings):  # otherwise the routes are absent: 404
        app.include_router(
            dev_switch_router(DevSwitchDeps(
                gate=lambda: dev_switch_on(get_settings()),
                switcher=switcher,
                roles=[role.value for role in UserRole],
                plans=list(PLANS),
            )),
            prefix="/api/v1",
        )

* ``GET /dev/switch`` — the client's probe: a 404 means the gate is shut and no switcher is
  drawn; an answer is :meth:`DevSwitcher.current`, the role and plan in effect (and the dev
  clock's date, with ``clock=True``).
* ``POST /dev/switch {role?, plan?, today?}`` — :func:`~eifi1_server_kit.dev_switch.validate_dev_switch`
  first (the app's spelling back; 422 for a role, plan or date it does not offer), then
  :meth:`DevSwitcher.switch` with the validated body; its answer is the route's.

**The gate runs first**, before the guards and before the caller is asked for: shut, both
routes answer 404 to anybody, signed in or not, so the route's existence never shows. Then the
app's ``guards`` (a demo's refusal), then the switcher dependency, which signs the caller in —
**any signed-in account, never only an admin**: a switch to a lesser role must be able to
switch back. Never in the OpenAPI schema. The kit never commits: the app's unit of work does.

No ``from __future__ import annotations`` here, on purpose: the routes' parameters name the
factory's locals, which FastAPI cannot resolve from a string.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Protocol

from pydantic import BaseModel

from eifi1_server_kit.dev_switch import (
    DEV_SWITCH_PATH,
    DevSwitchAnswer,
    DevSwitchRequest,
    require_dev_switch,
    validate_dev_switch,
)

try:
    from fastapi import APIRouter, Depends

    from eifi1_server_kit.app_routes import DeferredRouter
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.dev_switch.router needs FastAPI: install the kit with its fastapi extra, "
        "eifi1-server-kit[fastapi]."
    ) from exc

__all__ = ["DevSwitchDeps", "DevSwitcher", "dev_switch_router"]


class DevSwitcher(Protocol):
    """The app's half, for the signed-in caller, on the request's session: how its role and
    plan are read and written (keksdose ``users.role`` and ``set_plan``; kastlan the acting
    company's role assignments and ``BillingService.set_plan``; Kurvenschmiede the caller's own
    row and ``change_plan``). What the app's own rules refuse is
    ``DevSwitchError(DEV_SWITCH_REFUSED, …)``, 409."""

    async def current(self) -> DevSwitchAnswer:
        """The role and the plan in effect — the plan billing on or off — and the dev clock's
        date while one is set (``None`` otherwise)."""
        ...

    async def switch(self, request: DevSwitchRequest) -> Any:
        """Act as ``request.role`` and on ``request.plan`` from the next request on, and take
        ``request.today`` for the date when ``request.sets_today``; the body is validated, the
        role and plan in the app's own spelling. The answer is the route's: a
        :class:`~eifi1_server_kit.dev_switch.DevSwitchAnswer`, or what ``answer_model`` names
        (kastlan's re-minted session)."""
        ...


@dataclass(frozen=True, slots=True, kw_only=True)
class DevSwitchDeps:
    """What an app hands :func:`dev_switch_router`."""

    #: The gate, asked at every call (``lambda: dev_switch_on(get_settings())``): anything but
    #: ``True`` is a 404 (:func:`~eifi1_server_kit.dev_switch.require_dev_switch`). The second
    #: lock behind the app's conditional mount.
    gate: Callable[[], bool]
    #: The app's dependency answering a :class:`DevSwitcher` for the signed-in caller, on the
    #: request's session; it signs the caller in (401 for nobody).
    switcher: Callable[..., Any]
    #: The roles a developer may act as, in the app's spelling (``[role.value for role in Role]``).
    roles: Sequence[str]
    #: The plans one may switch to; empty, a plan in the body is a 422.
    plans: Sequence[str] = ()
    #: Whether the app keeps the dev clock (0.20): without it a ``today`` is a 422
    #: ``dev_switch_no_clock``, so an override nobody reads never answers 200.
    clock: bool = False
    #: The app's dependencies run after the gate and before the caller is asked for: a demo's
    #: refusal, a limiter. A refusal they raise is the answer.
    guards: Sequence[Callable[..., Any]] = ()
    #: The POST's answer: :class:`~eifi1_server_kit.dev_switch.DevSwitchAnswer`, or the app's
    #: own (kastlan answers a fresh ``TokenResponse``, its role being in the token).
    answer_model: type[BaseModel] = DevSwitchAnswer


def dev_switch_router(deps: DevSwitchDeps, *, tags: Sequence[str] = ("dev",)) -> APIRouter:
    """``GET`` and ``POST`` :data:`~eifi1_server_kit.dev_switch.DEV_SWITCH_PATH` on a
    ``DeferredRouter`` out of the OpenAPI schema, the gate and ``deps.guards`` as its
    dependencies, in that order. Mount it only while the gate holds; it answers 404 when it
    does not anyway."""
    router = DeferredRouter(
        tags=list(tags),
        include_in_schema=False,
        dependencies=[Depends(require_dev_switch(deps.gate)), *(Depends(guard) for guard in deps.guards)],
    )

    @router.get(DEV_SWITCH_PATH, response_model=DevSwitchAnswer)
    async def dev_switch_state(switcher: Annotated[DevSwitcher, Depends(deps.switcher)]) -> DevSwitchAnswer:
        """The client's probe: answered at all means the gate is open."""
        return await switcher.current()

    @router.post(DEV_SWITCH_PATH, response_model=deps.answer_model)
    async def dev_switch(body: DevSwitchRequest, switcher: Annotated[DevSwitcher, Depends(deps.switcher)]) -> Any:
        """Act as ``role`` and on ``plan``, and take ``today`` for the date, from the next request on."""
        return await switcher.switch(validate_dev_switch(body, roles=deps.roles, plans=deps.plans, clock=deps.clock))

    return router

"""Building an app's routes once, and quickly: the cold start's largest share, halved.

keksdose ``backend/keksdose/infrastructure/app_routes.py`` (Marcel's cold-start question,
2026-11-30), lifted unchanged in behaviour. A cold start of ``keksdose-backend`` took 13–17 s
on Cloud Run, and importing the app was most of it: about 60 % of the import was FastAPI
building its ~390 routes. Two things made that slow, and every app with routers has both.

* **Every route was built twice.** ``APIRouter`` analyses an endpoint when its decorator runs
  (its signature, every dependency below it, its response model), and including the router
  builds it again under the app's prefix and with the app's own dependencies — at once in
  ``include_router`` in keksdose's FastAPI (0.136), on the first request or the first
  ``openapi()`` in the kit's (0.157, which keeps the router's route and builds an effective
  one per inclusion). :class:`DeferredRouter` only records what its decorators were given, and
  :func:`mount` builds each route once, on the app, from exactly what including it would have
  passed on.
* **The shared dependencies were analysed again for every route.** keksdose's
  ``get_dependant`` ran 15,822 times; of the ~3,200 sub-dependencies it met, 85 % had been
  analysed already (the session, the user, the budget's access).
  :func:`shared_dependency_analysis` remembers each sub-dependency's analysis while the app is
  assembled.

keksdose's import went from 4.3–5.7 s to 2.8–2.9 s with both, its generated OpenAPI byte for
byte the same; its test builds the app both ways and compares every route and the schema, as
the kit's own does over a router with every option an inclusion merges.

The ``fastapi`` extra (``eifi1-server-kit[fastapi]``). Both halves stand on FastAPI's own
building blocks — the private ``get_dependant`` among them — so each falls back to FastAPI's
ordinary path when a FastAPI it does not know is installed: a router read before it is
mounted is an ``APIRouter``, and the analysis cache steps aside for a ``get_dependant`` whose
parameters changed (:data:`GET_DEPENDANT_PARAMETERS`). Correct either way, only slower.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Any

try:
    import fastapi.dependencies.utils as fastapi_dependencies
    from fastapi import APIRouter, FastAPI
    from fastapi.datastructures import Default
    from fastapi.responses import JSONResponse
    from fastapi.routing import _merge_lifespan_context
    from fastapi.utils import generate_unique_id, get_path_param_names, get_value_or_default
except ImportError as exc:
    raise ImportError(
        "eifi1_server_kit.app_routes needs FastAPI: install the kit with its fastapi extra, eifi1-server-kit[fastapi]."
    ) from exc
from starlette.routing import BaseRoute

__all__ = ["GET_DEPENDANT_PARAMETERS", "DeferredRouter", "mount", "shared_dependency_analysis"]

#: ``fastapi.dependencies.utils.get_dependant``'s keyword parameters, which the cache of
#: :func:`shared_dependency_analysis` forwards one by one (keksdose's FastAPI 0.136, the kit's 0.157). A
#: FastAPI whose function takes others is built uncached rather than guessed at, and the kit's
#: test fails on it, so the upgrade is looked at.
GET_DEPENDANT_PARAMETERS = (
    "path",
    "call",
    "name",
    "own_oauth_scopes",
    "parent_oauth_scopes",
    "use_cache",
    "scope",
)


class DeferredRouter(APIRouter):
    """An ``APIRouter`` whose decorators record their route instead of building it::

        router = DeferredRouter(prefix="/budgets", tags=["budgets"])

        @router.get("/{budget_id}")
        async def read_budget(...) -> BudgetOut: ...

    :func:`mount` builds the records once, on the app. Anything else that reads ``routes`` (a
    test that includes the router into an app of its own, ``include_router`` itself) gets real
    routes, built on that first read, so the router works wherever a plain one does and costs
    what a plain one did. A route added after that read is built at once, like a plain one's.
    A router given ``routes=`` when it is made is built from the start: those routes are
    already built, and they come before the recorded ones.

    The kit's own router factories make one (0.34): ``auth_router``, ``feedback_router`` and
    the rest are built once when mounted, and are the routers they were when included.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._pending: list[tuple[str, Callable[..., Any], dict[str, Any]]] = []
        self._built = False
        super().__init__(*args, **kwargs)
        if self._routes:
            self._built = True

    @property
    def routes(self) -> list[BaseRoute]:
        if not self._built:
            self._built = True
            for path, endpoint, kwargs in self._pending:
                super().add_api_route(path, endpoint, **kwargs)
        return self._routes

    @routes.setter
    def routes(self, value: list[BaseRoute]) -> None:
        self._routes = value

    def add_api_route(self, path: str, endpoint: Callable[..., Any], **kwargs: Any) -> None:
        if self._built:
            super().add_api_route(path, endpoint, **kwargs)
        else:
            self._pending.append((path, endpoint, kwargs))

    @property
    def deferred(self) -> bool:
        """Whether its routes still wait for :func:`mount` (nothing has read ``routes``)."""
        return not self._built


def mount(app: FastAPI, router: APIRouter, *, prefix: str = "") -> None:
    """``app.include_router(router, prefix=prefix)``, building a :class:`DeferredRouter`'s
    routes once instead of twice::

        with shared_dependency_analysis():
            mount(app, budgets_router, prefix="/api/v1")
            mount(app, feedback_router(deps), prefix="/api/v1")  # the kit's are deferred too
            mount(app, legacy_router, prefix="/api/v1")  # a plain router: include_router

    Each record becomes the route an inclusion would have made of the route the router's own
    ``add_api_route`` would have built: the router's tags, dependencies, responses and
    callbacks before the route's, its response class, operation-id function and content-type
    rule as the defaults, then the app's own (an app-wide unit of work first) as the app's
    ``add_api_route`` adds them. A plain router, or one something has already built, is
    included the ordinary way, so every router may go through here.
    """
    if not isinstance(router, DeferredRouter) or not router.deferred:
        app.include_router(router, prefix=prefix)
        return
    if prefix:
        # include_router's own refusals, so the two paths take the same prefixes.
        assert prefix.startswith("/"), "A path prefix must start with '/'"
        assert not prefix.endswith("/"), "A path prefix must not end with '/', as the routes will start with '/'"
    target = app.router
    # An older FastAPI has no content-type rule on its routers, so none to merge.
    strict = hasattr(router, "strict_content_type") and hasattr(target, "strict_content_type")
    for path, endpoint, kwargs in router._pending:
        given = dict(kwargs)
        # What `router.add_api_route` merges into the route it builds ...
        response_class = get_value_or_default(
            given.pop("response_class", Default(JSONResponse)), router.default_response_class
        )
        unique_id = get_value_or_default(
            given.pop("generate_unique_id_function", Default(generate_unique_id)), router.generate_unique_id_function
        )
        if strict:
            given["strict_content_type"] = get_value_or_default(
                get_value_or_default(given.pop("strict_content_type", Default(True)), router.strict_content_type),
                router.strict_content_type,
                target.strict_content_type,
            )
        # ... and what including that route under `prefix` passes on.
        target.add_api_route(
            prefix + router.prefix + path,
            endpoint,
            tags=[*router.tags, *(given.pop("tags", None) or [])],
            dependencies=[*router.dependencies, *(given.pop("dependencies", None) or [])],
            responses={**router.responses, **(given.pop("responses", None) or {})},
            callbacks=[*router.callbacks, *(given.pop("callbacks", None) or [])],
            deprecated=given.pop("deprecated", None) or router.deprecated or target.deprecated,
            include_in_schema=given.pop("include_in_schema", True)
            and router.include_in_schema
            and target.include_in_schema,
            response_class=get_value_or_default(
                response_class, router.default_response_class, Default(JSONResponse), target.default_response_class
            ),
            generate_unique_id_function=get_value_or_default(
                unique_id,
                router.generate_unique_id_function,
                Default(generate_unique_id),
                target.generate_unique_id_function,
            ),
            route_class_override=given.pop("route_class_override", None) or router.route_class,
            **given,
        )
    # The rest of an inclusion: the router's own event handlers and lifespan.
    for handler in router.on_startup:
        target.add_event_handler("startup", handler)
    for handler in router.on_shutdown:
        target.add_event_handler("shutdown", handler)
    target.lifespan_context = _merge_lifespan_context(target.lifespan_context, router.lifespan_context)


@contextmanager
def shared_dependency_analysis() -> Generator[None]:
    """Analyse each sub-dependency once while the app's routes are built::

        def create_app() -> FastAPI:
            app = FastAPI(dependencies=[...])
            with shared_dependency_analysis():
                mount(app, health_router, prefix="/api/v1")
                ...
            return app

    FastAPI analyses a route's dependencies afresh for every route, recursively, so the
    session, the user and the budget's access below most of an app's routes are analysed
    hundreds of times over. Inside this block a sub-dependency met again under the same terms
    gets the analysis made the first time.

    The terms are everything ``get_dependant`` reads: the callable, the name it has in its
    parent, the OAuth scopes around it, its cache and scope settings, and which parameters the
    route's PATH names (a parameter of the dependency is a path parameter on one route and a
    query parameter on another). The analysis remembers the path of the route it was made for;
    FastAPI reads that only to re-analyse an override in ``dependency_overrides``, which needs
    nothing but the path's parameter names, the same for every route sharing the entry.

    Only the sub-dependencies: a route's own analysis goes through ``fastapi.routing``'s own
    reference and stays fresh, because ``APIRoute`` puts the route's dependencies into it.
    Outside the block FastAPI's own function is back, so a test's ``dependency_overrides``,
    analysed per request, are never kept. A FastAPI whose ``get_dependant`` takes other
    parameters than :data:`GET_DEPENDANT_PARAMETERS` is left alone: the block does nothing.
    """
    original = fastapi_dependencies.get_dependant
    if tuple(inspect.signature(original).parameters) != GET_DEPENDANT_PARAMETERS:
        yield
        return
    cache: dict[tuple[Any, ...], Any] = {}

    def get_dependant(
        *,
        path: str,
        call: Callable[..., Any],
        name: str | None = None,
        own_oauth_scopes: list[str] | None = None,
        parent_oauth_scopes: list[str] | None = None,
        use_cache: bool = True,
        scope: Any = None,
    ) -> Any:
        arguments = {
            "path": path,
            "call": call,
            "name": name,
            "own_oauth_scopes": own_oauth_scopes,
            "parent_oauth_scopes": parent_oauth_scopes,
            "use_cache": use_cache,
            "scope": scope,
        }
        key = (
            call,
            frozenset(get_path_param_names(path)),
            name,
            tuple(own_oauth_scopes or ()),
            tuple(parent_oauth_scopes or ()),
            use_cache,
            scope,
        )
        try:
            hit = cache.get(key)
        except TypeError:  # an unhashable callable: analysed every time, as without the block
            return original(**arguments)
        if hit is None:
            hit = cache[key] = original(**arguments)
        return hit

    fastapi_dependencies.get_dependant = get_dependant  # ty: ignore[invalid-assignment] — the swap is the point
    try:
        yield
    finally:
        fastapi_dependencies.get_dependant = original

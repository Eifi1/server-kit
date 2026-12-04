"""The app's routes, built once and with their shared dependencies analysed once
(``eifi1_server_kit.app_routes``, keksdose's cold-start lift).

Both halves change how FastAPI builds routes, not what it builds, so the test that matters is
the first: the app :func:`mount` assembles and the app FastAPI's own ``include_router`` would
have assembled from the same routers are the same, route for route and in the schema — over
routers using every option an inclusion merges.

No ``from __future__ import annotations``: the endpoints below are read by FastAPI, as an
app's would be.
"""

import importlib
import inspect
import sys
import warnings
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any

import fastapi.dependencies.utils as fastapi_dependencies
import fastapi.routing
import pytest
from fastapi import APIRouter, Body, Depends, FastAPI, Header, Security
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.routing import APIRoute
from fastapi.security import SecurityScopes
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel
from starlette.routing import Route

from eifi1_server_kit import app_routes
from eifi1_server_kit.app_routes import (
    GET_DEPENDANT_PARAMETERS,
    DeferredRouter,
    mount,
    shared_dependency_analysis,
)

# --- a small app with every option an inclusion merges ---------------------------------------


class Item(BaseModel):
    name: str
    size: int = 1


async def session() -> AsyncIterator[str]:
    yield "session"


async def unit_of_work(s: Annotated[str, Depends(session)]) -> AsyncIterator[None]:
    yield


def current_user(s: Annotated[str, Depends(session)], x_user: Annotated[str | None, Header()] = None) -> str:
    return x_user or "anonymous"


def scoped(scopes: SecurityScopes, user: Annotated[str, Depends(current_user)]) -> str:
    return f"{user}:{' '.join(scopes.scopes)}"


def audit() -> None:
    return None


def custom_id(route: APIRoute) -> str:
    return f"custom-{route.name}"


def _callbacks() -> list[Any]:
    callback = APIRouter()

    @callback.post("{$callback_url}/done")
    def done(body: Item) -> None:
        return None

    return callback.routes


@asynccontextmanager
async def router_lifespan(app: Any) -> AsyncGenerator[None]:
    yield


def _routers(router_class: type[APIRouter]) -> list[tuple[APIRouter, str]]:
    """The same routers, made anew for every app (so neither build sees the other's)."""
    items = router_class(
        prefix="/items",
        tags=["items"],
        dependencies=[Depends(audit)],
        responses={404: {"description": "No such item"}},
        callbacks=_callbacks(),
        default_response_class=JSONResponse,
        generate_unique_id_function=custom_id,
        lifespan=router_lifespan,
    )

    @items.get("/{item_id}", response_model=Item, summary="One item")
    def read_item(item_id: int, user: Annotated[str, Depends(current_user)]) -> Item:
        return Item(name=f"{user}-{item_id}")

    @items.post("", status_code=201, tags=["writes"], responses={409: {"description": "Taken"}})
    def create_item(item: Item, who: Annotated[str, Security(scoped, scopes=["items:write"])]) -> Item:
        return item

    @items.put("/{item_id}", deprecated=True, dependencies=[Depends(audit)], openapi_extra={"x-kit": True})
    def replace_item(item_id: int, item: Annotated[Item, Body(embed=True)]) -> Item:
        return item

    @items.get("/{item_id}/text", response_class=PlainTextResponse, include_in_schema=False)
    def item_text(item_id: int) -> str:
        return f"item {item_id}"

    @items.delete("/{item_id}", status_code=204, name="drop_item", operation_id="dropItem")
    def delete_item(item_id: int, s: Annotated[str, Depends(session, scope="function")]) -> None:
        return None

    hidden = router_class(prefix="/hidden", include_in_schema=False, deprecated=True)

    @hidden.get("/probe")
    def probe(q: str = "x", user: Annotated[str, Depends(current_user)] = "") -> dict[str, str]:
        return {"q": q, "user": user}

    plain = router_class()

    @plain.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return [(items, "/api/v1"), (hidden, "/api/v1"), (plain, "")]


def _app(build: Callable[[FastAPI, APIRouter, str], None], router_class: type[APIRouter]) -> FastAPI:
    app = FastAPI(dependencies=[Depends(unit_of_work, scope="function")])
    for router, prefix in _routers(router_class):
        build(app, router, prefix)
    return app


def _named(call: Any) -> str:
    target = call if hasattr(call, "__qualname__") else type(call)
    return f"{getattr(target, '__module__', '')}.{target.__qualname__}"


def _tree(dependant: Any) -> tuple[Any, ...]:
    """A dependency tree as FastAPI solves it: who is called, under which name, with which
    parameters from where, and what hangs below."""
    return (
        _named(dependant.call) if dependant.call else None,
        dependant.name,
        dependant.use_cache,
        getattr(dependant, "scope", None),
        tuple(dependant.own_oauth_scopes or ()),
        tuple(dependant.parent_oauth_scopes or ()),
        tuple(f.name for f in dependant.path_params),
        tuple(f.name for f in dependant.query_params),
        tuple(f.name for f in dependant.header_params),
        tuple(f.name for f in dependant.cookie_params),
        tuple(f.name for f in dependant.body_params),
        dependant.request_param_name,
        dependant.response_param_name,
        dependant.background_tasks_param_name,
        dependant.security_scopes_param_name,
        tuple(_tree(sub) for sub in dependant.dependencies),
    )


def _routes(app: FastAPI) -> list[Any]:
    """The app's routes as served: in the kit's FastAPI (0.157) an included router stays one entry of
    ``app.routes``, its routes behind it as route contexts."""
    contexts = getattr(fastapi.routing, "iter_route_contexts", None)
    return list(app.routes) if contexts is None else list(contexts(app.routes))


def _describe(app: FastAPI) -> list[tuple[Any, ...]]:
    described: list[tuple[Any, ...]] = []
    for route in _routes(app):
        if not hasattr(route, "dependant"):
            described.append((type(getattr(route, "original_route", route)).__name__, getattr(route, "path", None)))
            continue
        described.append(
            (
                route.path,
                route.name,
                tuple(sorted(route.methods)),
                route.unique_id,
                route.operation_id,
                repr(route.response_class),
                route.status_code,
                tuple(route.tags),
                tuple((_named(d.dependency), d.use_cache, getattr(d, "scope", None)) for d in route.dependencies),
                route.include_in_schema,
                route.deprecated,
                repr(route.responses),
                repr(route.response_model),
                route.summary,
                route.description,
                route.response_description,
                repr(route.openapi_extra),
                repr(getattr(route, "strict_content_type", None)),
                tuple(getattr(c, "path", None) for c in route.callbacks or ()),
                route.dependency_overrides_provider is app,
                repr(route.body_field.field_info.annotation) if route.body_field else None,
                _tree(route.dependant),
            )
        )
    return described


def _mounted(app: FastAPI, router: APIRouter, prefix: str) -> None:
    mount(app, router, prefix=prefix)


def _included(app: FastAPI, router: APIRouter, prefix: str) -> None:
    app.include_router(router, prefix=prefix)


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.filterwarnings("ignore:Duplicate Operation ID:UserWarning")  # one callback on five routes
def test_the_app_is_the_one_include_router_would_have_built() -> None:
    """Every route :func:`mount` builds once, from records and with shared dependency analyses,
    equals the route FastAPI's ``include_router`` builds twice from the same router with
    nothing shared: path, operation id, response class, dependencies down the whole tree, the
    app's own unit of work first; and so does the schema."""
    with shared_dependency_analysis():
        built = _app(_mounted, DeferredRouter)
    reference = _app(_included, APIRouter)

    mine, theirs = _describe(built), _describe(reference)
    assert len(mine) == len(theirs) == 11  # FastAPI's four docs routes, and seven
    for route, expected in zip(mine, theirs, strict=True):
        assert route == expected
    assert built.openapi() == reference.openapi()
    assert "/api/v1/items/{item_id}" in built.openapi()["paths"]


async def test_the_mounted_app_answers_as_the_included_one() -> None:
    for app in (_app(_mounted, DeferredRouter), _app(_included, APIRouter)):
        async with _client(app) as client:
            read = await client.get("/api/v1/items/3", headers={"x-user": "ada"})
            assert read.json() == {"name": "ada-3", "size": 1}
            assert (await client.post("/api/v1/items", json={"name": "x"})).status_code == 201
            replaced = await client.put("/api/v1/items/3", json={"item": {"name": "y", "size": 2}})
            assert replaced.json()["size"] == 2
            assert (await client.get("/api/v1/items/3/text")).text == "item 3"
            assert (await client.delete("/api/v1/items/3")).status_code == 204
            assert (await client.get("/api/v1/hidden/probe")).json() == {"q": "x", "user": "anonymous"}
            assert (await client.get("/health")).json() == {"status": "ok"}


def _endpoint_session() -> str:
    return "real"


def _item(item_id: int, s: Annotated[str, Depends(_endpoint_session)]) -> int:
    return item_id


@pytest.fixture
def routes_built(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every ``APIRoute`` FastAPI builds, and every effective route the kit's FastAPI (0.157) builds for
    an included one, by path."""
    built: list[str] = []
    original = APIRoute.__init__

    def counting(self: APIRoute, path: str, *args: Any, **kwargs: Any) -> None:
        built.append(path)
        original(self, path, *args, **kwargs)

    monkeypatch.setattr(APIRoute, "__init__", counting)
    effective = getattr(fastapi.routing, "_EffectiveRouteContext", None)
    if effective is not None:
        from_api_route = effective.from_api_route.__func__

        def counting_effective(cls: Any, *, original_route: APIRoute, include_context: Any) -> Any:
            context = from_api_route(cls, original_route=original_route, include_context=include_context)
            built.append(context.path)
            return context

        monkeypatch.setattr(effective, "from_api_route", classmethod(counting_effective))
    return built


async def test_mount_builds_each_route_once_where_include_router_builds_it_twice(routes_built: list[str]) -> None:
    def endpoint() -> dict[str, str]:
        return {"ok": "yes"}

    plain = APIRouter(prefix="/plain")
    plain.add_api_route("/x", endpoint)
    included = FastAPI()
    included.include_router(plain, prefix="/api/v1")
    included.openapi()  # the kit's FastAPI builds the included route here, lazily
    assert routes_built == ["/plain/x", "/api/v1/plain/x"]

    routes_built.clear()
    deferred = DeferredRouter(prefix="/deferred")
    deferred.add_api_route("/x", endpoint)
    app = FastAPI()
    mount(app, deferred, prefix="/api/v1")
    app.openapi()
    assert routes_built == ["/api/v1/deferred/x"]
    async with _client(app) as client:
        assert (await client.get("/api/v1/deferred/x")).json() == {"ok": "yes"}


async def test_a_deferred_router_still_works_where_a_plain_one_is_expected() -> None:
    """A test that includes a module's router into an app of its own, the ordinary way."""
    router = DeferredRouter(prefix="/r", tags=["t"])

    @router.get("/hello")
    def hello() -> dict[str, str]:
        return {"hi": "there"}

    assert router.deferred
    assert [getattr(route, "path", None) for route in router.routes] == ["/r/hello"]
    assert not router.deferred

    @router.get("/later")
    def later() -> dict[str, str]:
        return {"built": "at once"}

    assert [getattr(route, "path", None) for route in router.routes] == ["/r/hello", "/r/later"]
    app = FastAPI()
    mount(app, router, prefix="/api/v1")  # built already: included the ordinary way
    async with _client(app) as client:
        assert (await client.get("/api/v1/r/hello")).json() == {"hi": "there"}
        assert (await client.get("/api/v1/r/later")).json() == {"built": "at once"}


async def test_a_router_made_with_routes_is_built_from_the_start_and_keeps_their_order() -> None:
    async def first(request: Any) -> PlainTextResponse:
        return PlainTextResponse("first")

    router = DeferredRouter(routes=[Route("/first", first)])
    assert not router.deferred

    @router.get("/second")
    def second() -> str:
        return "second"

    assert [getattr(route, "path", None) for route in router.routes] == ["/first", "/second"]
    app = FastAPI()
    mount(app, router)
    async with _client(app) as client:
        assert (await client.get("/first")).text == "first"
        assert (await client.get("/second")).json() == "second"


async def test_a_plain_router_is_included_the_ordinary_way() -> None:
    router = APIRouter()

    @router.get("/plain")
    def plain() -> str:
        return "plain"

    app = FastAPI()
    mount(app, router, prefix="/api")
    async with _client(app) as client:
        assert (await client.get("/api/plain")).json() == "plain"


async def test_a_fastapi_without_the_content_type_rule_merges_none() -> None:
    """An older FastAPI's router has no ``strict_content_type``: nothing to pass on."""
    router = DeferredRouter()
    router.add_api_route("/x", lambda: "x")
    del router.strict_content_type
    app = FastAPI()
    mount(app, router)
    async with _client(app) as client:
        assert (await client.get("/x")).json() == "x"


def test_mount_refuses_the_prefixes_include_router_refuses() -> None:
    router = DeferredRouter()
    router.add_api_route("/x", lambda: None)
    with pytest.raises(AssertionError, match="must start with '/'"):
        mount(FastAPI(), router, prefix="api")
    with pytest.raises(AssertionError, match="must not end with '/'"):
        mount(FastAPI(), router, prefix="/api/")


async def test_mount_carries_the_router_s_event_handlers_and_lifespan_over() -> None:
    seen: list[str] = []

    @asynccontextmanager
    async def lifespan(app: Any) -> AsyncGenerator[None]:
        seen.append("lifespan")
        yield

    with warnings.catch_warnings():
        # A FastAPI that deprecates on_startup says so here; the router still has to carry it.
        warnings.simplefilter("ignore", DeprecationWarning)
        router = DeferredRouter(
            lifespan=lifespan,
            on_startup=[lambda: seen.append("startup")],
            on_shutdown=[lambda: seen.append("shutdown")],
        )
    router.add_api_route("/x", lambda: "x")
    app = FastAPI()
    mount(app, router)
    async with app.router.lifespan_context(app):
        pass
    assert sorted(seen) == ["lifespan", "shutdown", "startup"]


async def test_a_shared_dependency_is_analysed_once_per_terms(monkeypatch: pytest.MonkeyPatch) -> None:
    """The session-like dependency below three routes is analysed once; the one whose
    parameter is a PATH parameter on one route and a QUERY parameter on another is analysed
    once for each, because the terms differ."""
    calls: list[str] = []
    original = fastapi_dependencies.get_dependant

    # FastAPI's own signature, so the block takes it for FastAPI's function and caches it.
    def counting(
        *,
        path: str,
        call: Any,
        name: str | None = None,
        own_oauth_scopes: list[str] | None = None,
        parent_oauth_scopes: list[str] | None = None,
        use_cache: bool = True,
        scope: Any = None,
    ) -> Any:
        calls.append(call.__name__)
        return original(
            path=path,
            call=call,
            name=name,
            own_oauth_scopes=own_oauth_scopes,
            parent_oauth_scopes=parent_oauth_scopes,
            use_cache=use_cache,
            scope=scope,
        )

    monkeypatch.setattr(fastapi_dependencies, "get_dependant", counting)
    router = DeferredRouter()

    @router.get("/items/{item_id}")
    def by_path(value: Annotated[int, Depends(_item)]) -> int:
        return value

    @router.get("/items")
    def by_query(value: Annotated[int, Depends(_item)]) -> int:
        return value

    @router.get("/other/{item_id}")
    def by_path_again(value: Annotated[int, Depends(_item)]) -> int:
        return value

    app = FastAPI()
    with shared_dependency_analysis():
        mount(app, router)
    # Without the block: item and session three times each.
    assert calls.count("_item") == 2
    assert calls.count("_endpoint_session") == 2

    async with _client(app) as client:
        assert (await client.get("/items/5")).json() == 5
        assert (await client.get("/items", params={"item_id": 7})).json() == 7
        assert (await client.get("/other/9")).json() == 9


def test_an_unhashable_dependency_is_analysed_every_time() -> None:
    """Not kept, and not refused: the analysis goes on as without the block (FastAPI itself
    cannot serve such a dependency, so the cache is asked directly)."""

    class Unhashable:
        __hash__ = None  # type: ignore[assignment]

        def __call__(self) -> str:
            return "called"

    dependency = Unhashable()
    with shared_dependency_analysis():
        first = fastapi_dependencies.get_dependant(path="/a", call=dependency)
        second = fastapi_dependencies.get_dependant(path="/a", call=dependency)
    assert first is not second
    assert first.call is second.call is dependency


async def test_overrides_are_analysed_fresh_after_the_block() -> None:
    """``dependency_overrides`` are analysed per request, outside the block, so a test's
    override is never kept, and it still replaces a dependency the block shared."""
    router = DeferredRouter()

    @router.get("/a/{item_id}")
    def a(item_id: int, s: Annotated[str, Depends(_endpoint_session)]) -> str:
        return f"{s}-{item_id}"

    @router.get("/b")
    def b(s: Annotated[str, Depends(_endpoint_session)]) -> str:
        return s

    original = fastapi_dependencies.get_dependant
    app = FastAPI()
    with shared_dependency_analysis():
        assert fastapi_dependencies.get_dependant is not original
        mount(app, router)
    assert fastapi_dependencies.get_dependant is original

    app.dependency_overrides[_endpoint_session] = lambda: "override"
    async with _client(app) as client:
        assert (await client.get("/a/3")).json() == "override-3"
        assert (await client.get("/b")).json() == "override"


def test_the_block_steps_aside_for_a_get_dependant_it_does_not_know(monkeypatch: pytest.MonkeyPatch) -> None:
    """Another FastAPI's function, taking other parameters: built uncached, and correct."""

    def other(*, path: str, call: Any, name: str | None = None, security_scopes: Any = None) -> Any:
        raise AssertionError("never called here")

    monkeypatch.setattr(fastapi_dependencies, "get_dependant", other)
    with shared_dependency_analysis():
        assert fastapi_dependencies.get_dependant is other
    assert fastapi_dependencies.get_dependant is other


def test_fastapi_still_analyses_dependencies_the_way_the_cache_forwards() -> None:
    """The cache stands in for ``fastapi.dependencies.utils.get_dependant``, FastAPI's own and
    not public. If an upgrade changes what it takes, the app is built uncached (correct, slower)
    and this fails, so the upgrade gets looked at instead of quietly undoing the speed-up."""
    assert tuple(inspect.signature(fastapi_dependencies.get_dependant).parameters) == GET_DEPENDANT_PARAMETERS


def test_the_module_names_its_extra_without_fastapi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "eifi1_server_kit.app_routes", raising=False)
    monkeypatch.setitem(sys.modules, "fastapi", None)
    with pytest.raises(
        ImportError,
        match=r"app_routes needs FastAPI: install the kit with its fastapi extra, eifi1-server-kit\[fastapi\]",
    ):
        importlib.import_module("eifi1_server_kit.app_routes")
    assert app_routes.DeferredRouter is DeferredRouter

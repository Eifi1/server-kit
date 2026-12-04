"""The assistant's OpenAPI document: the kit's default, pinned, and keksdose's, kept its own.

No ``from __future__ import annotations``: the routes below are read by FastAPI.
"""

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI

from eifi1_server_kit.app_routes import mount
from eifi1_server_kit.assistant.router import AssistantDeps, assistant_router

#: The document of an app that passes no option, as 0.35.0.dev1 (c784c11) built it: every
#: path in order, and the ``Assistant*`` schemas (FastAPI's own validation errors left out).
DEFAULT_DOCUMENT = json.loads((Path(__file__).parent / "default_document.json").read_text())


def _service() -> None: ...


def _user() -> None: ...


def _pinned_part(document: dict[str, Any]) -> str:
    """The pinned part as text, so the comparison sees the ORDER of paths and properties too."""
    schemas = {
        name: schema for name, schema in document["components"]["schemas"].items() if name.startswith("Assistant")
    }
    return json.dumps({"paths": document["paths"], "schemas": schemas}, indent=2, ensure_ascii=False)


def test_the_default_document_is_unchanged() -> None:
    """The kit's defaults: its operation ids, summaries and descriptions, its five paths in their
    order, ``AssistantStatus`` with ``ai`` and the kit's ``AssistantLink`` — what Kurvenschmiede
    or kastlan would mount sees no change from the options an app may pass."""
    app = FastAPI()
    mount(app, assistant_router(AssistantDeps(service=_service, user=_user)), prefix="/api/v1")
    assert _pinned_part(app.openapi()) == json.dumps(DEFAULT_DOCUMENT, indent=2, ensure_ascii=False)

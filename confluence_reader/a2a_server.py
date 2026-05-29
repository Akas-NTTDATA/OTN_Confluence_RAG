"""A2A server entry point for the Confluence Reader / Indexer Agent.

Creates and starts an A2A-compliant HTTP server using the official A2A Python
SDK (``a2a-sdk``). The server:

- Serves the Agent Card at ``GET /.well-known/agent-card.json`` and
  ``GET /.well-known/agent.json``
- Handles JSON-RPC 2.0 requests at ``POST /``
- Delegates task execution to :class:`ConfluenceIndexerTaskHandler`

Usage
-----
::

    python -m confluence_reader.a2a_server

Environment Variables
~~~~~~~~~~~~~~~~~~~~~
- ``CONFLUENCE_INDEXER_PORT`` -- Port to listen on (default: 8003)
- ``CONFLUENCE_INDEXER_HOST`` -- Host to bind to (default: 0.0.0.0)
- ``CONFLUENCE_INDEXER_REPO`` or ``REPO_PATH`` -- Default repository path
"""

from __future__ import annotations

import logging
import os
from typing import Any

import uvicorn
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCard

from confluence_reader.agent_card import build_confluence_indexer_agent_card
from confluence_reader.task_handler import ConfluenceIndexerTaskHandler

logger = logging.getLogger(__name__)


def _get_int(name: str, default: int) -> int:
    value = os.getenv(name, "").strip()
    return int(value) if value else default


class ConfluenceIndexerA2AApplication:
    """Small Starlette application builder matching the installed A2A SDK."""

    def __init__(self, agent_card: AgentCard, http_handler: Any) -> None:
        self.agent_card = agent_card
        self.http_handler = http_handler

    def build(self) -> Any:
        """Build the ASGI application with Agent Card and JSON-RPC routes."""
        try:
            from starlette.applications import Starlette
            from a2a.server.routes.agent_card_routes import create_agent_card_routes
            from a2a.server.routes.jsonrpc_routes import create_jsonrpc_routes
        except ImportError as exc:
            raise ImportError(
                "`starlette` and `sse-starlette` are required for the A2A HTTP server. "
                "Install the project requirements so `a2a-sdk[http-server]` is available."
            ) from exc

        routes = [
            *create_agent_card_routes(self.agent_card),
            *create_agent_card_routes(self.agent_card, card_url="/.well-known/agent.json"),
            *create_jsonrpc_routes(self.http_handler, rpc_url="/"),
        ]
        return Starlette(routes=routes)


def create_app(
    host: str = "0.0.0.0",
    port: int = 8003,
) -> ConfluenceIndexerA2AApplication:
    """Build the A2A Starlette application for the Confluence indexer."""
    agent_card = build_confluence_indexer_agent_card(host=host, port=port)
    task_handler = ConfluenceIndexerTaskHandler()
    task_store = InMemoryTaskStore()
    request_handler = DefaultRequestHandler(
        agent_executor=task_handler,
        task_store=task_store,
        agent_card=agent_card,
    )
    return ConfluenceIndexerA2AApplication(
        agent_card=agent_card,
        http_handler=request_handler,
    )


def main() -> None:
    """Start the Confluence Reader / Indexer A2A server."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    )

    host = os.getenv("CONFLUENCE_INDEXER_HOST", "0.0.0.0")
    port = _get_int("CONFLUENCE_INDEXER_PORT", 8003)

    logger.info(
        "Starting Confluence Reader / Indexer A2A server on %s:%d",
        host,
        port,
    )

    app = create_app(host=host, port=port)
    uvicorn.run(app.build(), host=host, port=port)


if __name__ == "__main__":
    main()

"""A2A server entry point for the Website Q&A Agent.

Creates and starts an A2A-compliant HTTP server using the official A2A Python
SDK (``a2a-sdk``).  The server:

- Serves the Agent Card at ``GET /.well-known/agent-card.json`` and
  ``GET /.well-known/agent.json``
- Handles JSON-RPC 2.0 requests at ``POST /``
- Delegates task execution to :class:`QATaskHandler`

Usage
-----
::

    python -m qa.a2a_server

Environment Variables
~~~~~~~~~~~~~~~~~~~~~
- ``QA_PORT`` -- Port to listen on (default: 8002)
- ``QA_HOST`` -- Host to bind to (default: 0.0.0.0)
- ``REPO_PATH`` -- Base path for knowledge repositories (default: /data/repos)
"""

from __future__ import annotations

import logging
import os
from typing import Any

import uvicorn
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCard

from qa.agent_card import build_qa_agent_card
from qa.task_handler import QATaskHandler

logger = logging.getLogger(__name__)


class QAA2AApplication:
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
    port: int = 8002,
) -> QAA2AApplication:
    """Build the A2A Starlette application for the Q&A Agent.

    Parameters
    ----------
    host:
        Hostname to include in the Agent Card URL.
    port:
        Port to include in the Agent Card URL.

    Returns
    -------
    A2AStarletteApplication
        A fully configured ASGI application.
    """
    # Build the Agent Card.
    agent_card = build_qa_agent_card(host=host, port=port)

    # Create the task handler that bridges A2A to PocketFlow.
    task_handler = QATaskHandler()

    # Create an in-memory task store for tracking task state.
    task_store = InMemoryTaskStore()

    # Create the request handler with the task handler and store.
    request_handler = DefaultRequestHandler(
        agent_executor=task_handler,
        task_store=task_store,
        agent_card=agent_card,
    )

    # Build the Starlette ASGI application.
    app = QAA2AApplication(
        agent_card=agent_card,
        http_handler=request_handler,
    )

    return app


def main() -> None:
    """Start the Q&A Agent A2A server."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    )

    host = os.getenv("QA_HOST", "0.0.0.0")
    port = int(os.getenv("QA_PORT", "8002"))

    logger.info("Starting Website Q&A Agent A2A server on %s:%d", host, port)

    app = create_app(host=host, port=port)

    uvicorn.run(app.build(), host=host, port=port)


if __name__ == "__main__":
    main()

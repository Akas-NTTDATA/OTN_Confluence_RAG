"""Confluence Reader / Indexer Agent Card definition using a2a-sdk models.

Defines the Agent Card that describes the Confluence Reader / Indexer Agent's
identity, capabilities, and skills for A2A protocol discovery.
"""

from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
)


def build_confluence_indexer_agent_card(
    host: str = "0.0.0.0",
    port: int = 8003,
) -> AgentCard:
    """Construct the Agent Card for the Confluence Reader / Indexer Agent.

    Parameters
    ----------
    host:
        The hostname the server will bind to.
    port:
        The port the server will listen on.

    Returns
    -------
    AgentCard
        A fully populated Agent Card for the Confluence Reader / Indexer Agent.
    """
    return AgentCard(
        name="Confluence Reader / Indexer Agent",
        description=(
            "Indexes Confluence content into a local knowledge repository by "
            "fetching pages, enriching image-heavy content, and writing "
            "metadata for downstream Q&A."
        ),
        version="1.0.0",
        supported_interfaces=[
            AgentInterface(
                url=f"http://confluence-indexer-a2a:{port}",
                protocol_binding="JSONRPC",
                protocol_version="1.0",
            ),
        ],
        default_input_modes=["application/json", "text/plain"],
        default_output_modes=["application/json", "text/plain"],
        capabilities=AgentCapabilities(
            streaming=True,
            push_notifications=False,
        ),
        skills=[
            AgentSkill(
                id="index-confluence-content",
                name="Index Confluence Content",
                description=(
                    "Builds or updates a local repository from a Confluence "
                    "base page subtree. JSON input should include repo_path "
                    "and can include page_links, seed_url, env_file, max_pages, "
                    "max_attachments_per_page, and resume_existing."
                ),
                tags=["confluence", "indexing"],
                input_modes=["application/json", "text/plain"],
                output_modes=["application/json", "text/plain"],
            ),
        ],
    )

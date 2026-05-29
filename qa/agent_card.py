"""Q&A Agent Card definition using a2a-sdk models.

Defines the Agent Card that describes the Q&A Agent's identity,
capabilities, and skills for A2A protocol discovery.
"""

from a2a.types import (
    AgentCard,
    AgentCapabilities,
    AgentInterface,
    AgentSkill,
)


def build_qa_agent_card(host: str = "0.0.0.0", port: int = 8002) -> AgentCard:
    """Construct the Agent Card for the Website Q&A Agent.

    Parameters
    ----------
    host:
        The hostname the server will bind to (used for the card URL).
    port:
        The port the server will listen on.

    Returns
    -------
    AgentCard
        A fully populated Agent Card for the Q&A Agent.
    """
    return AgentCard(
        name="Website Q&A Agent",
        description=(
            "Answers questions about website content by consulting a pre-built "
            "knowledge repository. Supports multi-turn conversation with "
            "context preservation."
        ),
        version="1.0.0",
        supported_interfaces=[
            AgentInterface(
                url=f"http://qa-a2a:{port}",
                protocol_binding="JSONRPC",
                protocol_version="1.0",
            ),
        ],
        default_input_modes=["text/plain", "application/json"],
        default_output_modes=["text/plain"],
        capabilities=AgentCapabilities(
            streaming=True,
            push_notifications=False,
        ),
        skills=[
            AgentSkill(
                id="answer-question",
                name="Answer Question from Repository",
                description=(
                    "Answers a user question by reading the knowledge repository "
                    "index, selecting relevant content files, and generating a "
                    "sourced answer. Supports follow-up questions within the same "
                    "task session."
                ),
                input_modes=["text/plain", "application/json"],
                output_modes=["text/plain"],
            ),
        ],
    )

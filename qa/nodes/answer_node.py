"""AnswerNode -- generates an LLM-powered answer from loaded content.

Builds a prompt containing the conversation history, relevant page
content, and the user's question, then calls the LLM to produce a
grounded answer with source references.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List

from pocketflow import Node

from utils.azure_openai_client import call_azure_openai
from utils.repository import ContentPage

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# System prompt sent to the LLM
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = (
    "You are a helpful Q&A assistant answering questions based on website content."
)



def _strip_frontmatter(markdown_text: str) -> str:
    if markdown_text.startswith("---\n"):
        parts = markdown_text.split("---\n", 2)
        if len(parts) == 3:
            return parts[2]
    return markdown_text


class AnswerNode(Node):
    """PocketFlow node that generates an answer using the LLM.

    Shared state consumed
    ---------------------
    user_question : str
        The question posed by the user.
    conversation_history : list[dict]
        Previous turns as ``{"role": ..., "content": ...}`` dicts.
    loaded_content : dict[str, ContentPage]
        Content pages keyed by their file id (e.g. ``"content/page-001.md"``).
    selected_sections : list[dict]
        Sections selected by the upstream SelectFilesNode.

    Shared state produced
    ---------------------
    final_answer : str
        The generated answer text.
    source_references : list[str]
        URLs referenced in the answer.
    """

    # -- prep ---------------------------------------------------------------

    def prep(self, shared: dict) -> dict:
        """Gather all inputs needed to build the LLM prompt.

        Returns
        -------
        dict
            Keys: ``user_question``, ``conversation_history``,
            ``loaded_content``, ``selected_sections``.
        """
        user_question = shared.get("user_question", "")
        if not user_question:
            raise ValueError("shared['user_question'] is missing or empty")

        conversation_history: List[Dict] = shared.get("conversation_history", [])
        loaded_content: Dict[str, ContentPage] = shared.get("loaded_content", {})
        selected_sections: List[Dict] = shared.get("selected_sections", [])

        logger.debug(
            "AnswerNode.prep: question=%r, history_turns=%d, content_pages=%d, sections=%d",
            user_question,
            len(conversation_history),
            len(loaded_content),
            len(selected_sections),
        )

        return {
            "user_question": user_question,
            "conversation_history": conversation_history,
            "loaded_content": loaded_content,
            "selected_sections": selected_sections,
        }

    # -- exec ---------------------------------------------------------------

    def exec(self, prep_res: dict) -> str:
        """Build the prompt, call the LLM, and return the answer text.

        Parameters
        ----------
        prep_res:
            The dictionary returned by ``prep``.

        Returns
        -------
        str
            The generated answer from the LLM.
        """
        user_question: str = prep_res["user_question"]
        conversation_history: List[Dict] = prep_res["conversation_history"]
        loaded_content: Dict[str, ContentPage] = prep_res["loaded_content"]
        selected_sections: List[Dict] = prep_res["selected_sections"]

        # -- Build conversation history section -----------------------------
        history_lines: List[str] = []
        for turn in conversation_history:
            if "role" in turn or "content" in turn:
                role = str(turn.get("role", "")).strip().lower()
                content = str(turn.get("content", "")).strip()
                display_role = "Assistant" if role == "assistant" else "User"
                if content:
                    history_lines.append(f"{display_role}: {content}")
            else:
                user_text = str(turn.get("user", "")).strip()
                bot_text = str(turn.get("bot", "")).strip()
                if user_text:
                    history_lines.append(f"User: {user_text}")
                if bot_text:
                    history_lines.append(f"Assistant: {bot_text}")
        history_block = "\n".join(history_lines) if history_lines else "(none)"

        page_text_blocks: list[str] = []

        for _, page in loaded_content.items():
            title = getattr(page, "title", "Untitled")
            url = getattr(page, "url", "")
            markdown = _strip_frontmatter(getattr(page, "markdown", ""))
            page_intro = f"Source page: {title}\nURL: {url}"
            if markdown.strip():
                page_intro += f"\nPage text:\n{markdown}"
            page_text_blocks.append(page_intro)


        page_text_block = "\n\n".join(page_text_blocks) if page_text_blocks else "(no content available)"
        prompt_parts: List[Dict[str, Any]] = [
            {
                "type": "text",
                "text": (
                    f"CONVERSATION HISTORY:\n{history_block}\n\n"
                    f"RELEVANT PAGE TEXT:\n{page_text_block}\n\n"
                    f"USER QUESTION: {user_question}\n\n"
                    "Instructions:\n"
                    "- Answer based ONLY on the provided page text\n"
                    "- Use markdown formatting\n"
                    '- Include source references only at the end as "**Sources:**" with links\n'
                    "- If the provided material doesn't contain relevant information, politely say so\n"
                    "- Do NOT make up information not in the provided content"
                ),
            }
        ]

        logger.info(
            "AnswerNode.exec: calling Azure OpenAI once with %d content parts (text-only)",
            len(prompt_parts),
        )

        answer = call_azure_openai(
            [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": prompt_parts},
            ],
            max_tokens=4096,
            temperature=0.2,
        )

        logger.info(
            "AnswerNode.exec: received answer length=%d chars",
            len(answer),
        )
        return answer

    # -- post ---------------------------------------------------------------

    def post(
        self,
        shared: dict,
        prep_res: dict,
        exec_res: str,
    ) -> str | None:
        """Store the answer and extracted source URLs in shared state.

        Returns
        -------
        str | None
            Action string for PocketFlow routing.  Returns ``"default"``
            on success.
        """
        shared["final_answer"] = exec_res

        # Extract source URLs from the answer text.
        # Matches markdown links: [text](url) and bare https:// URLs.
        urls: List[str] = []

        # Markdown-style links
        md_links = re.findall(r"\[.*?\]\((https?://[^\s)]+)\)", exec_res)
        urls.extend(md_links)

        # Bare URLs not already captured inside markdown links
        bare_urls = re.findall(r"(?<!\()(https?://[^\s)\]]+)", exec_res)
        for url in bare_urls:
            if url not in urls:
                urls.append(url)

        shared["source_references"] = urls

        logger.info(
            "AnswerNode.post: stored answer (%d chars) with %d source references",
            len(exec_res),
            len(urls),
        )
        return "default"

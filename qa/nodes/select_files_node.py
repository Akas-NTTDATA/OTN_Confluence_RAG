"""SelectFilesNode -- two-stage LLM routing for hierarchical index.

Stage 1: Show nodes at depth 1-2 of the tree (titles, summaries, keywords).
         LLM returns relevant SectionNode IDs.

Stage 2: For selected sections, gather all PageEntry objects.
         Show page titles/summaries to LLM.  LLM picks individual page IDs.

This replaces the old single-stage, position-based section selection.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import yaml

from pocketflow import Node

from utils.repository import SectionNode, PageEntry, collect_all_pages

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Prompt construction helpers
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT_STAGE1 = (
    "You are an expert librarian. Your job is to select the most relevant "
    "sections from a hierarchical knowledge-base index that will help "
    "answer the user's question. Be precise -- only select sections whose "
    "content is likely to contain the answer."
)

_SYSTEM_PROMPT_STAGE2 = (
    "You are an expert librarian. Your job is to select the most relevant "
    "individual content sections from a knowledge-base that will help answer the "
    "user's question. Be precise -- only select sections whose content is "
    "likely to contain the answer."
)


def _format_conversation_history(history: list[dict]) -> str:
    """Render recent conversation turns as readable text."""
    if not history:
        return "(no prior conversation)"
    lines: list[str] = []
    for turn in history[-6:]:
        role = turn.get("role", "unknown").upper()
        content = turn.get("content", "")
        lines.append(f"{role}: {content}")
    return "\n".join(lines)


def _collect_nodes_at_depth(
    node: SectionNode,
    current_depth: int = 0,
    max_depth: int = 2,
) -> list[SectionNode]:
    """Collect all nodes at depth 1 through max_depth."""
    result: list[SectionNode] = []
    if 1 <= current_depth <= max_depth:
        result.append(node)
    if current_depth < max_depth:
        for child in node.subsections:
            result.extend(
                _collect_nodes_at_depth(child, current_depth + 1, max_depth)
            )
    return result


def _format_section_tree(root: SectionNode) -> str:
    """Render depth-1-2 nodes as metadata blocks for stage 1 prompt."""
    nodes = _collect_nodes_at_depth(root, 0, 2)
    blocks: list[str] = []
    for node in nodes:
        keywords_str = ", ".join(node.keywords) if node.keywords else "(none)"
        child_names = ", ".join(c.title for c in node.subsections) if node.subsections else "(none)"
        page_count = len(collect_all_pages(node))
        headings = node.headings[:8] if node.headings else []
        highlighted_sections = node.highlighted_sections[:3] if node.highlighted_sections else []
        indexed_sections = node.indexed_sections[:3] if node.indexed_sections else []
        headings_str = ", ".join(headings) if headings else "(none)"
        highlight_lines = [
            f"- {str(item.get('heading', '')).strip() or '(untitled)'}: {str(item.get('preview', '')).strip() or '(no preview)'}"
            for item in highlighted_sections
            if isinstance(item, dict)
        ]
        indexed_lines = []
        for item in indexed_sections:
            if not isinstance(item, dict):
                continue
            heading = str(item.get("heading", "")).strip() or "(untitled)"
            preview = str(item.get("preview", "")).strip() or "(no preview)"
            section_ref = str(item.get("section_ref", "")).strip()
            prefix = f"{section_ref} | " if section_ref else ""
            indexed_lines.append(f"- {prefix}{heading}: {preview}")
        blocks.append(
            f"Section: {node.id}\n"
            f"Title: {node.title}\n"
            f"Summary: {node.summary}\n"
            f"Keywords: {keywords_str}\n"
            f"Headings: {headings_str}\n"
            f"Highlighted Sections:\n{chr(10).join(highlight_lines) if highlight_lines else '(none)'}\n"
            f"Indexed Section Previews:\n{chr(10).join(indexed_lines) if indexed_lines else '(none)'}\n"
            f"Subsections: {child_names}\n"
            f"Total pages: {page_count}"
        )
    return "\n\n".join(blocks)


def _build_stage1_prompt(
    question: str,
    history: list[dict],
    root: SectionNode,
) -> str:
    """Build the stage 1 prompt: select relevant sections."""
    history_text = _format_conversation_history(history)
    index_text = _format_section_tree(root)

    return (
        "Given the user's question, select the most relevant sections "
        "from the hierarchical knowledge base index.\n\n"
        f"USER QUESTION: {question}\n\n"
        f"CONVERSATION HISTORY:\n{history_text}\n\n"
        f"KNOWLEDGE BASE SECTIONS:\n{index_text}\n\n"
        "Respond ONLY with a YAML list of section IDs, most relevant first:\n"
        "```yaml\n"
        "selected_sections:\n"
        "  - trust-center.security\n"
        "  - trust-center.support-model\n"
        "```"
    )


def _build_stage2_prompt(
    question: str,
    section_candidates: list[dict[str, Any]],
    max_pages: int,
) -> str:
    """Build the stage 2 prompt: select relevant section refs."""
    candidate_blocks: list[str] = []
    for candidate in section_candidates:
        keywords_str = ", ".join(candidate.get("keywords", [])) if candidate.get("keywords") else "(none)"
        candidate_blocks.append(
            f"Section Ref: {candidate.get('section_ref', '')}\n"
            f"Page: {candidate.get('page_id', '')}\n"
            f"Title: {candidate.get('page_title', '')}\n"
            f"Heading: {candidate.get('heading', '')}\n"
            f"Preview: {candidate.get('preview', '')}\n"
            f"Keywords: {keywords_str}"
        )
    sections_text = "\n\n".join(candidate_blocks)

    return (
        f"Given the user's question, select up to {max_pages} individual "
        "section refs that are most relevant to answering the question.\n\n"
        f"USER QUESTION: {question}\n\n"
        f"AVAILABLE SECTION REFS:\n{sections_text}\n\n"
        f"Respond ONLY with a YAML list of up to {max_pages} section refs, "
        "most relevant first:\n"
        "```yaml\n"
        "selected_section_refs:\n"
        "  - page-001::section-002\n"
        "  - page-002::section-001\n"
        "```"
    )


# ---------------------------------------------------------------------------
# YAML response parsing
# ---------------------------------------------------------------------------

def _parse_ids_from_response(llm_response: str, key: str) -> list[str]:
    """Extract a list of IDs from the LLM's YAML response.

    Parameters
    ----------
    llm_response:
        Raw LLM output, possibly wrapped in code fences.
    key:
        The YAML key to look for (e.g. "selected_sections" or "selected_pages").
    """
    cleaned = llm_response.strip()
    fence_match = re.search(r"```(?:yaml)?\s*\n(.*?)```", cleaned, re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = yaml.safe_load(cleaned)
    except yaml.YAMLError as exc:
        logger.warning("Failed to parse LLM YAML response: %s", exc)
        return []

    if isinstance(parsed, dict):
        ids = parsed.get(key, [])
        if isinstance(ids, list):
            return [str(sid) for sid in ids]

    if isinstance(parsed, list):
        return [str(sid) for sid in parsed]

    logger.warning(
        "LLM response did not contain a recognisable ID list: %r", parsed
    )
    return []


# ---------------------------------------------------------------------------
# Tree lookup helpers
# ---------------------------------------------------------------------------

def _find_node_by_id(root: SectionNode, node_id: str) -> SectionNode | None:
    """Find a SectionNode by its dot-path ID."""
    if root.id == node_id:
        return root
    for child in root.subsections:
        result = _find_node_by_id(child, node_id)
        if result is not None:
            return result
    return None


def _build_section_ref_candidates(node: SectionNode) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    page_title = node.title

    if node.indexed_sections:
        for item in node.indexed_sections:
            if not isinstance(item, dict):
                continue
            section_ref = str(item.get("section_ref", "")).strip()
            content_file = str(item.get("content_file", "")).strip()
            page_id = str(item.get("page_id", "")).strip()
            if not section_ref or not content_file or not page_id:
                continue
            candidates.append(
                {
                    "section_ref": section_ref,
                    "page_id": page_id,
                    "content_file": content_file,
                    "page_title": page_title,
                    "heading": str(item.get("heading", "")).strip(),
                    "preview": str(item.get("preview", "")).strip(),
                    "keywords": list(item.get("keywords", [])),
                }
            )
        return candidates

    for page in collect_all_pages(node):
        candidates.append(
            {
                "section_ref": f"{page.page_id}::full-page",
                "page_id": page.page_id,
                "content_file": page.content_file,
                "page_title": page.title or page.page_id,
                "heading": page.title or page.page_id,
                "preview": page.summary,
                "keywords": list(page.keywords),
            }
        )
    return candidates


# ---------------------------------------------------------------------------
# Node implementation
# ---------------------------------------------------------------------------

class SelectFilesNode(Node):
    """Two-stage LLM routing: section selection then page selection.

    Shared state consumed
    ---------------------
    user_question : str
    conversation_history : list[dict]
    index : dict
        Must contain ``"sections"`` key (SectionNode) populated by ReadIndexNode.
    max_pages : int
        Maximum number of pages to select.

    Shared state produced
    ---------------------
    selected_sections : list[dict]
        Each entry has ``"page_id"`` and ``"content_file"`` keys.
    """

    def prep(self, shared: dict) -> dict:
        """Gather inputs needed to build the LLM prompts."""
        question = shared.get("user_question", "")
        if not question:
            raise ValueError("shared['user_question'] is missing or empty")

        index = shared.get("index", {})
        root: SectionNode | None = index.get("sections")
        if root is None:
            raise ValueError(
                "shared['index']['sections'] is empty -- "
                "has ReadIndexNode run successfully?"
            )

        history = shared.get("conversation_history", [])
        max_pages = shared.get("qa_max_pages", 8)

        return {
            "question": question,
            "history": history,
            "root": root,
            "max_pages": max_pages,
        }

    def exec(self, prep_res: dict) -> list[dict]:
        """Run two-stage routing: section selection, then page selection.

        Returns
        -------
        list[dict]
            Selected page entries, each with ``page_id`` and ``content_file``.
        """
        from utils.call_llm import call_llm

        question = prep_res["question"]
        history = prep_res["history"]
        root: SectionNode = prep_res["root"]
        max_pages: int = prep_res["max_pages"]

        # -- Stage 1: Section selection -------------------------------------
        stage1_prompt = _build_stage1_prompt(question, history, root)
        logger.debug("SelectFilesNode stage 1: prompt (%d chars)", len(stage1_prompt))

        stage1_response = call_llm(
            prompt=stage1_prompt,
            system_prompt=_SYSTEM_PROMPT_STAGE1,
            max_tokens=1024,
            temperature=0.2,
        )

        selected_section_ids = _parse_ids_from_response(
            stage1_response, "selected_sections"
        )

        if not selected_section_ids:
            logger.warning(
                "Stage 1 returned no section IDs; falling back to all depth-1 sections"
            )
            selected_section_ids = [c.id for c in root.subsections]

        logger.info(
            "SelectFilesNode stage 1: selected %d section(s): %s",
            len(selected_section_ids),
            selected_section_ids,
        )

        # -- Gather candidate section refs from selected sections -----------
        section_ref_candidates: list[dict[str, Any]] = []
        seen_section_refs: set[str] = set()
        for sid in selected_section_ids:
            node = _find_node_by_id(root, sid)
            if node is None:
                logger.warning("Unknown section ID %r from stage 1 -- skipping", sid)
                continue
            for candidate in _build_section_ref_candidates(node):
                section_ref = candidate["section_ref"]
                if section_ref not in seen_section_refs:
                    seen_section_refs.add(section_ref)
                    section_ref_candidates.append(candidate)

        if not section_ref_candidates:
            logger.warning("No candidate section refs found; falling back to all pages")
            for page in collect_all_pages(root):
                fallback_ref = f"{page.page_id}::full-page"
                if fallback_ref in seen_section_refs:
                    continue
                seen_section_refs.add(fallback_ref)
                section_ref_candidates.append(
                    {
                        "section_ref": fallback_ref,
                        "page_id": page.page_id,
                        "content_file": page.content_file,
                        "page_title": page.title or page.page_id,
                        "heading": page.title or page.page_id,
                        "preview": page.summary,
                        "keywords": list(page.keywords),
                    }
                )

        logger.info(
            "SelectFilesNode: %d candidate section ref(s) from selected sections",
            len(section_ref_candidates),
        )

        # -- Stage 2: Section-ref selection ---------------------------------
        if len(section_ref_candidates) <= max_pages:
            selected_candidates = section_ref_candidates
            logger.info(
                "SelectFilesNode: skipping stage 2 (%d pages <= max %d)",
                len(section_ref_candidates),
                max_pages,
            )
        else:
            stage2_prompt = _build_stage2_prompt(
                question, section_ref_candidates, max_pages
            )
            logger.debug(
                "SelectFilesNode stage 2: prompt (%d chars)", len(stage2_prompt)
            )

            stage2_response = call_llm(
                prompt=stage2_prompt,
                system_prompt=_SYSTEM_PROMPT_STAGE2,
                max_tokens=1024,
                temperature=0.2,
            )

            selected_section_refs = _parse_ids_from_response(
                stage2_response, "selected_section_refs"
            )

            if not selected_section_refs:
                logger.warning(
                    "Stage 2 returned no section refs; using first %d candidates",
                    max_pages,
                )
                selected_candidates = section_ref_candidates[:max_pages]
            else:
                candidate_map = {c["section_ref"]: c for c in section_ref_candidates}
                selected_candidates = []
                for section_ref in selected_section_refs[:max_pages]:
                    if section_ref in candidate_map:
                        selected_candidates.append(candidate_map[section_ref])
                    else:
                        logger.warning(
                            "Stage 2 selected unknown section ref %r -- skipping",
                            section_ref,
                        )

                if not selected_candidates:
                    selected_candidates = section_ref_candidates[:max_pages]

            logger.info(
                "SelectFilesNode stage 2: selected %d section ref(s)",
                len(selected_candidates),
            )

        # -- Build result ---------------------------------------------------
        result = [
            {
                "page_id": candidate["page_id"],
                "content_file": candidate["content_file"],
                "section_ref": candidate["section_ref"],
                "heading": candidate["heading"],
                "preview": candidate["preview"],
            }
            for candidate in selected_candidates
        ]

        return result

    def post(
        self,
        shared: dict,
        prep_res: dict,
        exec_res: list[dict],
    ) -> str | None:
        """Store selected page entries in shared state.

        Returns
        -------
        str | None
            ``"default"`` on success.
        """
        shared["selected_sections"] = exec_res

        logger.info(
            "SelectFilesNode.post: %d page(s) selected for content loading",
            len(exec_res),
        )
        return "default"

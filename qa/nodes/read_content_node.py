"""ReadContentNode -- loads selected content files from the repository.

Collects all content-file paths from the selected page entries and reads
them in a single batch call via ``FileBasedRepository.read_content()``.
The loaded pages are stored in ``shared["loaded_content"]`` as a dict
mapping file ID to ``ContentPage``.
"""

from __future__ import annotations

import logging
from typing import Any

from utils.confluence_section_context import filter_markdown_to_section_refs
from pocketflow import Node

from pathlib import Path

from utils.repository import FileBasedRepository, ContentPage

logger = logging.getLogger(__name__)


class ReadContentNode(Node):
    """PocketFlow node that reads content files for the selected pages.

    Shared state consumed
    ---------------------
    repo_path : str
        Filesystem path to the repository root directory.
    selected_sections : list[dict]
        Each entry has ``"page_id"`` and ``"content_file"`` keys,
        as produced by ``SelectFilesNode``.

    Shared state produced
    ---------------------
    loaded_content : dict[str, ContentPage]
        Mapping from content-file ID to its loaded ``ContentPage``.
    """

    def prep(self, shared: dict) -> dict:
        """Collect all content-file paths from the selected pages.

        Returns
        -------
        dict
            ``{"repo_path": str, "file_ids": list[str], "selected_by_file": dict}``
        """
        repo_path = shared.get("repo_path")
        if not repo_path:
            raise ValueError("shared['repo_path'] is missing or empty")

        selected_sections = shared.get("selected_sections", [])
        if not selected_sections:
            raise ValueError(
                "shared['selected_sections'] is empty -- "
                "has SelectFilesNode run successfully?"
            )

        # Extract content_file paths from page entries, removing duplicates
        seen: set[str] = set()
        file_ids: list[str] = []
        selected_by_file: dict[str, list[dict]] = {}
        for entry in selected_sections:
            content_file = entry.get("content_file")
            if content_file:
                if content_file not in seen:
                    seen.add(content_file)
                    file_ids.append(content_file)
                selected_by_file.setdefault(content_file, []).append(entry)
            else:
                for fid in entry.get("content_file_ids", []):
                    if fid not in seen:
                        seen.add(fid)
                        file_ids.append(fid)
                    selected_by_file.setdefault(fid, []).append(entry)

        if not file_ids:
            raise ValueError(
                "No content files found in selected_sections"
            )

        # Cap the number of content files to load (token-budget guard).
        max_content_files = shared.get("qa_max_content_files", 10)
        if len(file_ids) > max_content_files:
            logger.warning(
                "ReadContentNode.prep: capping content files from %d to %d",
                len(file_ids),
                max_content_files,
            )
            file_ids = file_ids[:max_content_files]

        logger.debug(
            "ReadContentNode.prep: %d unique content file(s) to load",
            len(file_ids),
        )
        return {
            "repo_path": repo_path,
            "file_ids": file_ids,
            "selected_by_file": selected_by_file,
        }

    def exec(self, prep_res: dict) -> list[ContentPage]:
        """Read all selected content files from the repository in one call.

        Parameters
        ----------
        prep_res:
            Dict with ``repo_path`` and ``file_ids``.

        Returns
        -------
        list[ContentPage]
            Successfully loaded pages.  Missing or malformed files are
            skipped by the repository layer (logged as warnings).
        """
        repo_path = prep_res["repo_path"]
        repo = FileBasedRepository(repo_path)
        file_ids = prep_res["file_ids"]

        # Prefer enriched markdown when available (Confluence pipeline writes it to <repo>/enriched_content/<page-id>.md)
        enriched_root = Path(repo_path) / "enriched_content"

        logger.info(
            "ReadContentNode.exec: reading %d content file(s) from %s",
            len(file_ids),
            prep_res["repo_path"],
        )

        pages = repo.read_content(file_ids)

        # Prefer enriched markdown for section slicing when available.
        # Since we now (re)build index.yaml section refs from enriched_content (see confluence_reader/main.py),
        # we should slice enriched markdown using those section refs so the LLM sees ONLY relevant enriched sections.
        enriched_pages_by_id: dict[str, ContentPage] = {}

        for page in pages:
            enriched_path = enriched_root / f"{page.id}.md"
            if not enriched_path.is_file():
                continue

            try:
                enriched_text = enriched_path.read_text(encoding="utf-8")
            except OSError as exc:
                logger.warning("Failed to read enriched content file %s: %s", enriched_path, exc)
                continue

            # Enriched pages also use YAML frontmatter; strip it off if present.
            if enriched_text.startswith("---\n"):
                parts = enriched_text.split("---\n", 2)
                if len(parts) == 3:
                    enriched_text = parts[2]

            enriched_pages_by_id[page.id] = ContentPage(
                id=page.id,
                url=page.url,
                title=page.title,
                crawled_at=page.crawled_at,
                section_id=page.section_id,
                markdown=enriched_text,
            )

        selected_by_file = prep_res.get("selected_by_file", {})
        final_pages: list[ContentPage] = []

        for page in pages:
            file_id = f"content/{page.id}.md"
            selected_entries = selected_by_file.get(file_id, [])
            section_refs = [
                str(entry.get("section_ref", "")).strip()
                for entry in selected_entries
                if str(entry.get("section_ref", "")).strip()
                and not str(entry.get("section_ref", "")).strip().endswith("::full-page")
            ]

            # Use enriched markdown when present, else canonical markdown.
            source_page = enriched_pages_by_id.get(page.id, page)

            if section_refs:
                filtered_markdown = filter_markdown_to_section_refs(
                    source_page.markdown,
                    content_file=file_id,
                    page_title=source_page.title,
                    selected_section_refs=section_refs,
                )
                if filtered_markdown.strip():
                    source_page = ContentPage(
                        id=source_page.id,
                        url=source_page.url,
                        title=source_page.title,
                        crawled_at=source_page.crawled_at,
                        section_id=source_page.section_id,
                        markdown=filtered_markdown,
                    )

            final_pages.append(source_page)

        logger.info(
            "ReadContentNode.exec: successfully loaded %d / %d file(s)",
            len(final_pages),
            len(file_ids),
        )
        return final_pages

    def post(
        self,
        shared: dict,
        prep_res: dict,
        exec_res: list[ContentPage],
    ) -> str | None:
        """Store loaded pages in ``shared["loaded_content"]``.

        The content is stored as a dict keyed by the content-file ID
        (e.g. ``"content/page-001.md"``) for fast lookup by downstream
        nodes.

        Returns
        -------
        str | None
            ``"default"`` on success.
        """
        loaded: dict[str, ContentPage] = {}
        for page in exec_res:
            file_id = f"content/{page.id}.md"
            loaded[file_id] = page

        shared["loaded_content"] = loaded

        logger.info(
            "ReadContentNode.post: stored %d page(s) in shared['loaded_content']",
            len(loaded),
        )
        return "default"

"""Enrich written pages and rebuild section metadata from enriched content."""

from __future__ import annotations

import logging
from pathlib import Path

from pocketflow import Node

from utils.confluence_enrich_page_images import enrich_page
from utils.confluence_section_context import build_markdown_section_index

logger = logging.getLogger(__name__)


class EnrichPagesNode(Node):
    """Generate enriched markdown and align section refs with enriched content."""

    def prep(self, shared: dict) -> dict:
        return {
            "repo_root": shared["repo_root"],
            "manifest_pages": shared["manifest_pages"],
            "content_file_map": shared["content_file_map"],
            "stats": shared["stats"],
            "enrich_content_max_tokens": shared.get("enrich_content_max_tokens", 1500),
        }

    def exec(self, prep_res: dict) -> dict:
        repo_root: Path = prep_res["repo_root"]
        manifest_pages: list[dict] = prep_res["manifest_pages"]
        content_file_map: dict[str, dict] = prep_res["content_file_map"]
        stats: dict = prep_res["stats"]

        for page_entry in manifest_pages:
            page_slug = page_entry["repo_page_id"]
            content_file = page_entry["content_file"]
            try:
                enriched_path = enrich_page(
                    repo_path=str(repo_root),
                    page_id=page_slug,
                    overwrite=True,
                    max_tokens=prep_res["enrich_content_max_tokens"],
                )
                if not enriched_path:
                    continue

                enriched_relative = str(Path(enriched_path).resolve().relative_to(repo_root).as_posix())
                page_entry["enriched_content_file"] = enriched_relative
                stats["enriched_pages_written"] += 1

                try:
                    enriched_text = Path(enriched_path).read_text(encoding="utf-8")
                    if enriched_text.startswith("---\n"):
                        parts = enriched_text.split("---\n", 2)
                        if len(parts) == 3:
                            enriched_text = parts[2]
                    if enriched_text.strip():
                        content_file_map[content_file] = build_markdown_section_index(
                            enriched_text,
                            content_file=content_file,
                            page_id=page_slug,
                            page_title=page_entry["title"],
                            preview_markdown=enriched_text,
                            use_llm_metadata=True,
                        )
                except OSError:
                    logger.warning(
                        "Failed to rebuild section index from enriched_content for %s",
                        page_slug,
                        exc_info=True,
                    )
            except Exception:
                stats["enriched_pages_failed"] += 1
                logger.warning("Failed to update enriched_content for %s", page_slug, exc_info=True)

        return {
            "manifest_pages": manifest_pages,
            "content_file_map": content_file_map,
            "stats": stats,
        }

    def post(self, shared: dict, prep_res: dict, exec_res: dict) -> str:
        shared.update(exec_res)
        return "default"

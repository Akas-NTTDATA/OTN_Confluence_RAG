"""Write Confluence pages, assets, and raw repository content."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from pocketflow import Node

from utils.confluence_section_context import build_markdown_section_index
from utils.confluence_workflow import (
    ConfluencePageNode,
    _build_image_master_text,
    _build_image_placeholder_text,
    _download_page_images,
    _extract_keywords,
    _html_to_markdownish,
    _load_resume_state,
    _log_timing,
    _make_summary,
    _parse_repo_page_number,
    _write_master_content,
    _write_page_artifacts_manifest,
)
from utils.repository import ContentPage, Section

logger = logging.getLogger(__name__)


class WritePagesNode(Node):
    """Traverse page trees and write canonical content plus page artifacts."""

    def prep(self, shared: dict) -> dict:
        return {
            "roots": shared["page_tree_roots"],
            "repo": shared["repo"],
            "repo_root": shared["repo_root"],
            "client": shared["client"],
            "resume_existing": shared["resume_existing"],
            "max_attachments_per_page": shared["max_attachments_per_page"],
        }

    def exec(self, prep_res: dict) -> dict:
        roots: list[ConfluencePageNode] = prep_res["roots"]
        repo = prep_res["repo"]
        repo_root = prep_res["repo_root"]
        client = prep_res["client"]
        max_attachments_per_page = prep_res["max_attachments_per_page"]
        resume_state = _load_resume_state(repo_root) if prep_res["resume_existing"] else {}

        manifest_pages: list[dict] = []
        sections: list[Section] = []
        content_file_map: dict[str, dict] = {}
        stats = {
            "pages_written": 0,
            "new_pages_written": 0,
            "pages_reused": 0,
            "images_processed": 0,
            "enriched_pages_written": 0,
            "enriched_pages_failed": 0,
        }
        page_counter = max(
            (_parse_repo_page_number(item.repo_page_id) for item in resume_state.values()),
            default=0,
        )
        section_counter = 0

        def add_page_node(
            tree_node: ConfluencePageNode,
            *,
            parent_page_id: str = "",
            parent_repo_page_id: str = "",
        ) -> None:
            nonlocal page_counter, section_counter
            page_started_at = time.perf_counter()
            resume_artifacts = resume_state.get(tree_node.page.page_id)
            if resume_artifacts is not None:
                page_slug = resume_artifacts.repo_page_id
                images = resume_artifacts.images
                stats["pages_reused"] += 1
                logger.info(
                    "Resuming previously completed Confluence page %s as %s",
                    tree_node.page.page_id,
                    page_slug,
                )
            else:
                page_counter += 1
                page_slug = f"page-{page_counter:03d}"
                images = _download_page_images(
                    client=client,
                    page=tree_node.page,
                    page_slug=page_slug,
                    repo_root=repo_root,
                    max_attachments_per_page=max_attachments_per_page,
                )
                stats["new_pages_written"] += 1

            artifacts_manifest = _write_page_artifacts_manifest(
                repo_root=repo_root,
                page_slug=page_slug,
                page=tree_node.page,
                images=images,
            )
            markdown = _html_to_markdownish(
                tree_node.page.storage_html,
                image_placeholders=[_build_image_placeholder_text(image) for image in images],
            )
            master_markdown = _html_to_markdownish(
                tree_node.page.storage_html,
                image_placeholders=[_build_image_master_text(image) for image in images],
            )
            summary = _make_summary(markdown)
            keywords = _extract_keywords(tree_node.page.title, markdown)
            crawled_at = tree_node.page.updated_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            section_counter += 1
            section_id = f"section-{section_counter:03d}"
            content_file = f"content/{page_slug}.md"

            sections.append(
                Section(
                    id=section_id,
                    title=tree_node.page.title,
                    summary=summary,
                    keywords=keywords,
                    source_urls=[tree_node.page.url],
                    content_file_ids=[content_file],
                )
            )
            content_file_map[content_file] = build_markdown_section_index(
                markdown,
                content_file=content_file,
                page_id=page_slug,
                page_title=tree_node.page.title,
                preview_markdown=markdown,
                use_llm_metadata=True,
            )
            repo.write_content(
                ContentPage(
                    id=page_slug,
                    url=tree_node.page.url,
                    title=tree_node.page.title,
                    crawled_at=crawled_at,
                    section_id=section_id,
                    markdown=markdown,
                )
            )
            master_content_file = _write_master_content(
                repo_root=repo_root,
                page=ContentPage(
                    id=page_slug,
                    url=tree_node.page.url,
                    title=tree_node.page.title,
                    crawled_at=crawled_at,
                    section_id=section_id,
                    markdown=master_markdown,
                ),
            )
            stats["pages_written"] += 1
            stats["images_processed"] += len(images)
            manifest_pages.append(
                {
                    "page_id": tree_node.page.page_id,
                    "repo_page_id": page_slug,
                    "title": tree_node.page.title,
                    "url": tree_node.page.url,
                    "parent_page_id": parent_page_id,
                    "parent_repo_page_id": parent_repo_page_id,
                    "section_id": section_id,
                    "content_file": content_file,
                    "master_content_file": master_content_file,
                    "enriched_content_file": "",
                    "image_count": len(images),
                    "assets_dir": f"assets/{page_slug}",
                    "artifacts_manifest": artifacts_manifest,
                }
            )
            for child in tree_node.children:
                add_page_node(
                    child,
                    parent_page_id=tree_node.page.page_id,
                    parent_repo_page_id=page_slug,
                )
            _log_timing(
                "process_page",
                page_started_at,
                page_id=tree_node.page.page_id,
                repo_page_id=page_slug,
                images=len(images),
            )

        for root in roots:
            add_page_node(root)

        return {
            "manifest_pages": manifest_pages,
            "sections": sections,
            "content_file_map": content_file_map,
            "stats": stats,
        }

    def post(self, shared: dict, prep_res: dict, exec_res: dict) -> str:
        shared.update(exec_res)
        return "default"

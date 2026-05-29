"""Build repository index metadata and final manifest output."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from pocketflow import Node

from utils.confluence_index_enricher import enrich_session_index
from utils.confluence_workflow import _log_timing
from utils.repository import RepoMetadata


class BuildIndexNode(Node):
    """Write index.yaml/metadata.yaml and enrich section metadata."""

    def prep(self, shared: dict) -> dict:
        return {
            "repo": shared["repo"],
            "repo_root": shared["repo_root"],
            "sections": shared["sections"],
            "content_file_map": shared["content_file_map"],
            "space_key": shared["space_key"],
            "base_url": shared["auth"].base_url,
            "scope": shared["scope"],
            "parsed_page_links": shared["parsed_page_links"],
            "resume_existing": shared["resume_existing"],
            "max_attachments_per_page": shared["max_attachments_per_page"],
            "stats": shared["stats"],
        }

    def exec(self, prep_res: dict) -> RepoMetadata:
        stats = prep_res["stats"]
        metadata = RepoMetadata(
            site_name=f"Confluence {prep_res['space_key']}",
            base_url=prep_res["base_url"],
            generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            total_pages=stats["pages_written"],
            crawl_config={
                "source": "confluence-rest-api",
                "space_key": prep_res["space_key"],
                "full_space_ingest": False,
                "scope": prep_res["scope"],
                "root_page_links": prep_res["parsed_page_links"],
                "resume_existing": prep_res["resume_existing"],
                "max_attachments_per_page": prep_res["max_attachments_per_page"],
            },
            crawl_stats={
                "pages_crawled": stats["pages_written"],
                "new_pages_written": stats["new_pages_written"],
                "pages_reused": stats["pages_reused"],
                "images_processed": stats["images_processed"],
                "enriched_pages_written": stats["enriched_pages_written"],
                "enriched_pages_failed": stats["enriched_pages_failed"],
            },
        )
        prep_res["repo"].write_index(prep_res["sections"], metadata)
        enrich_session_index(prep_res["repo_root"], prep_res["content_file_map"])
        return metadata

    def post(self, shared: dict, prep_res: dict, exec_res: RepoMetadata) -> str:
        shared["metadata"] = exec_res
        return "default"


class WriteManifestNode(Node):
    """Finalize manifest JSON and expose the build result in shared state."""

    def prep(self, shared: dict) -> dict:
        return {
            "repo_path": shared["repo_path"],
            "repo_root": shared["repo_root"],
            "space_key": shared["space_key"],
            "parsed_page_links": shared["parsed_page_links"],
            "metadata": shared["metadata"],
            "manifest_pages": shared["manifest_pages"],
            "stats": shared["stats"],
            "started_at": shared["started_at"],
        }

    def exec(self, prep_res: dict) -> dict:
        metadata = prep_res["metadata"]
        stats = prep_res["stats"]
        repo_root = prep_res["repo_root"]
        (repo_root / "confluence_manifest.json").write_text(
            json.dumps(
                {
                    "generated_at": metadata.generated_at,
                    "space_key": prep_res["space_key"],
                    "pages": prep_res["manifest_pages"],
                    "stats": stats,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        _log_timing(
            "build_repository_total",
            prep_res["started_at"],
            pages_written=stats["pages_written"],
            images_processed=stats["images_processed"],
        )
        return {
            "repo_path": prep_res["repo_path"],
            "space_key": prep_res["space_key"],
            "root_page_links": prep_res["parsed_page_links"],
            **stats,
        }

    def post(self, shared: dict, prep_res: dict, exec_res: dict) -> str:
        shared["result"] = exec_res
        return "default"

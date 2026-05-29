from __future__ import annotations

import logging
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)


class _NoAliasDumper(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True


def enrich_session_index(repo_path: str | Path, content_file_map: dict[str, dict]) -> None:
    repo_root = Path(repo_path)
    index_path = repo_root / "index.yaml"
    if not index_path.is_file():
        raise FileNotFoundError(f"Index file not found: {index_path}")

    raw = yaml.safe_load(index_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Index file did not parse to a mapping: {index_path}")

    sections = raw.get("sections", [])
    if not isinstance(sections, list):
        raise ValueError(f"Index sections are not a list in: {index_path}")

    changed = 0
    for section in sections:
        if not isinstance(section, dict):
            continue
        content_files = section.get("content_files", [])
        if not content_files:
            continue
        enrichment = content_file_map.get(content_files[0], {})
        if not enrichment:
            continue
        section["headings"] = list(enrichment.get("headings", []))
        section["highlighted_sections"] = list(enrichment.get("highlighted_sections", []))
        section["indexed_sections"] = list(enrichment.get("indexed_sections", []))
        changed += 1

    index_path.write_text(
        yaml.dump(
            raw,
            Dumper=_NoAliasDumper,
            default_flow_style=False,
            sort_keys=False,
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    logger.info("Enriched index.yaml at %s for %d section(s)", index_path, changed)

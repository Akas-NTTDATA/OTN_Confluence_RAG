"""
Repository abstraction layer for the Website Knowledge Base System.

Provides an abstract interface for knowledge repository operations and a
file-based implementation that persists sections, metadata, and crawled
page content to disk using YAML indexes and Markdown content files with
YAML frontmatter.

Directory layout produced by FileBasedRepository:

    <repo_path>/
    +-- index.yaml          # Section index with summaries + file refs
    +-- metadata.yaml       # Crawl metadata
    +-- content/            # Individual page content files
        +-- page-001.md
        +-- page-002.md
        +-- ...
"""

from __future__ import annotations

import logging
import os
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, asdict, field
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlparse

import yaml

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class Section:
    """A logical section grouping one or more crawled pages (v1 flat format)."""

    id: str
    title: str
    summary: str
    keywords: List[str]
    source_urls: List[str]
    content_file_ids: List[str]


@dataclass
class PageEntry:
    """A single page with metadata for the hierarchical index (v2 format)."""

    page_id: str          # e.g. "page-008"
    url: str              # full source URL
    title: str            # LLM-generated or extracted from content
    summary: str          # 1-2 sentence page summary
    keywords: List[str]   # page-level keywords
    content_file: str     # e.g. "content/page-008.md"


@dataclass
class SectionNode:
    """A node in the hierarchical section tree (v2 format)."""

    id: str                                        # dot-path: "trust-center.security"
    path_segment: str                              # URL segment: "security"
    title: str                                     # "Security"
    summary: str                                   # covers node + children
    keywords: List[str] = field(default_factory=list)
    pages: List[PageEntry] = field(default_factory=list)
    headings: List[str] = field(default_factory=list)
    highlighted_sections: List[dict] = field(default_factory=list)
    indexed_sections: List[dict] = field(default_factory=list)
    subsections: List['SectionNode'] = field(default_factory=list)


@dataclass
class ContentPage:
    """A single crawled page with its markdown body."""

    id: str
    url: str
    title: str
    crawled_at: str
    section_id: str
    markdown: str


@dataclass
class RepoMetadata:
    """Top-level metadata about the repository / crawl run."""

    site_name: str
    base_url: str
    generated_at: str
    total_pages: int
    crawl_config: dict
    crawl_stats: dict


# ---------------------------------------------------------------------------
# Hierarchical tree serialization helpers
# ---------------------------------------------------------------------------

def _page_entry_to_dict(page: PageEntry) -> dict:
    """Serialize a PageEntry to a plain dict for YAML output."""
    return {
        "page_id": page.page_id,
        "url": page.url,
        "title": page.title,
        "summary": page.summary,
        "keywords": list(page.keywords),
        "content_file": page.content_file,
    }


def _dict_to_page_entry(d: dict) -> PageEntry:
    """Deserialize a dict into a PageEntry."""
    return PageEntry(
        page_id=d["page_id"],
        url=d.get("url", ""),
        title=d.get("title", ""),
        summary=d.get("summary", ""),
        keywords=d.get("keywords", []),
        content_file=d.get("content_file", ""),
    )


def _section_node_to_dict(node: SectionNode) -> dict:
    """Recursively serialize a SectionNode tree to a plain dict."""
    return {
        "id": node.id,
        "path_segment": node.path_segment,
        "title": node.title,
        "summary": node.summary,
        "keywords": list(node.keywords),
        "pages": [_page_entry_to_dict(p) for p in node.pages],
        "headings": list(node.headings),
        "highlighted_sections": list(node.highlighted_sections),
        "indexed_sections": list(node.indexed_sections),
        "subsections": [_section_node_to_dict(s) for s in node.subsections],
    }


def _dict_to_section_node(d: dict) -> SectionNode:
    """Recursively deserialize a dict into a SectionNode tree."""
    return SectionNode(
        id=d.get("id", ""),
        path_segment=d.get("path_segment", ""),
        title=d.get("title", ""),
        summary=d.get("summary", ""),
        keywords=d.get("keywords", []),
        pages=[_dict_to_page_entry(p) for p in d.get("pages", [])],
        headings=d.get("headings", []),
        highlighted_sections=d.get("highlighted_sections", []),
        indexed_sections=d.get("indexed_sections", []),
        subsections=[_dict_to_section_node(s) for s in d.get("subsections", [])],
    )


def _flat_sections_to_tree(sections: List[Section], base_url: str) -> SectionNode:
    """Convert a flat list of v1 Sections into a v2 SectionNode tree.

    Used as a backward-compatibility adapter when reading old index.yaml files.
    Each flat section becomes a child SectionNode under a synthetic root.
    """
    root = SectionNode(
        id="",
        path_segment="",
        title="Root",
        summary="",
        keywords=[],
        pages=[],
        headings=[],
        highlighted_sections=[],
        indexed_sections=[],
        subsections=[],
    )

    for sec in sections:
        pages: List[PageEntry] = []
        for url, file_id in zip(sec.source_urls, sec.content_file_ids):
            pages.append(PageEntry(
                page_id=file_id.replace("content/", "").replace(".md", ""),
                url=url,
                title="",
                summary="",
                keywords=[],
                content_file=file_id,
            ))

        child = SectionNode(
            id=sec.id,
            path_segment=sec.id,
            title=sec.title,
            summary=sec.summary,
            keywords=list(sec.keywords),
            pages=pages,
            headings=[],
            highlighted_sections=[],
            indexed_sections=[],
            subsections=[],
        )
        root.subsections.append(child)

    return root


def collect_all_pages(node: SectionNode) -> List[PageEntry]:
    """Recursively collect all PageEntry objects from a SectionNode tree."""
    pages = list(node.pages)
    for child in node.subsections:
        pages.extend(collect_all_pages(child))
    return pages


# ---------------------------------------------------------------------------
# Abstract interface
# ---------------------------------------------------------------------------

class RepositoryInterface(ABC):
    """Abstract interface that every repository backend must implement."""

    @abstractmethod
    def write_index(
        self,
        sections_or_root: List[Section] | SectionNode,
        metadata: RepoMetadata,
    ) -> None:
        ...

    @abstractmethod
    def write_content(self, page: ContentPage) -> None:
        ...

    @abstractmethod
    def read_index(self) -> tuple[SectionNode, RepoMetadata]:
        ...

    @abstractmethod
    def read_content(self, content_file_ids: List[str]) -> List[ContentPage]:
        ...

    @abstractmethod
    def exists(self) -> bool:
        ...


# ---------------------------------------------------------------------------
# YAML frontmatter helpers
# ---------------------------------------------------------------------------

_FRONTMATTER_RE = re.compile(
    r"\A---\s*\n(.*?\n)---\s*\n(.*)",
    re.DOTALL,
)


def _serialize_frontmatter(meta: dict, body: str) -> str:
    """Return a Markdown string with YAML frontmatter prepended."""
    fm = yaml.dump(meta, default_flow_style=False, sort_keys=False).rstrip("\n")
    return f"---\n{fm}\n---\n{body}"


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    """Split a Markdown file into its YAML frontmatter dict and body text.

    Raises ``ValueError`` when the text does not contain valid frontmatter.
    """
    match = _FRONTMATTER_RE.match(text)
    if match is None:
        raise ValueError("Content file does not contain valid YAML frontmatter")
    fm_raw, body = match.group(1), match.group(2)
    meta = yaml.safe_load(fm_raw)
    if not isinstance(meta, dict):
        raise ValueError("YAML frontmatter did not parse to a mapping")
    return meta, body


# ---------------------------------------------------------------------------
# File-based implementation
# ---------------------------------------------------------------------------

class FileBasedRepository(RepositoryInterface):
    """Repository backed by a local directory of YAML + Markdown files.

    Parameters
    ----------
    repo_path:
        Root directory for the repository.  Created on first write if it
        does not already exist.
    """

    INDEX_FILENAME = "index.yaml"
    METADATA_FILENAME = "metadata.yaml"
    CONTENT_DIR = "content"

    def __init__(self, repo_path: str | Path) -> None:
        self._root = Path(repo_path)

    # -- properties ---------------------------------------------------------

    @property
    def root(self) -> Path:
        return self._root

    @property
    def _index_path(self) -> Path:
        return self._root / self.INDEX_FILENAME

    @property
    def _metadata_path(self) -> Path:
        return self._root / self.METADATA_FILENAME

    @property
    def _content_dir(self) -> Path:
        return self._root / self.CONTENT_DIR

    # -- write operations ---------------------------------------------------

    def write_index(
        self,
        sections_or_root: List[Section] | SectionNode,
        metadata: RepoMetadata,
    ) -> None:
        """Persist the section index and repository metadata to disk.

        Accepts either a flat list of v1 ``Section`` objects (backward compat)
        or a v2 ``SectionNode`` tree.  Creates the repository directory tree
        if it does not exist.
        """
        logger.info("Writing index to %s", self._root)

        # Ensure directory structure
        self._root.mkdir(parents=True, exist_ok=True)
        self._content_dir.mkdir(parents=True, exist_ok=True)

        # -- Determine format and build index_data --------------------------
        if isinstance(sections_or_root, SectionNode):
            # v2: hierarchical tree
            index_data: Dict = {
                "format_version": 2,
                "site_name": metadata.site_name,
                "base_url": metadata.base_url,
                "generated_at": metadata.generated_at,
                "total_pages": metadata.total_pages,
                "sections": _section_node_to_dict(sections_or_root),
            }
            logger.debug("Writing v2 hierarchical index to %s", self._index_path)
        else:
            # v1: flat list (backward compat)
            index_data = {
                "site_name": metadata.site_name,
                "base_url": metadata.base_url,
                "generated_at": metadata.generated_at,
                "total_pages": metadata.total_pages,
                "sections": [],
            }
            for sec in sections_or_root:
                index_data["sections"].append(
                    {
                        "id": sec.id,
                        "title": sec.title,
                        "summary": sec.summary,
                        "keywords": list(sec.keywords),
                        "source_urls": list(sec.source_urls),
                        "content_files": list(sec.content_file_ids),
                    }
                )
            logger.debug(
                "Writing v1 flat index to %s (%d sections)",
                self._index_path,
                len(sections_or_root),
            )

        with open(self._index_path, "w", encoding="utf-8") as fh:
            yaml.dump(index_data, fh, default_flow_style=False, sort_keys=False)

        # -- metadata.yaml --------------------------------------------------
        meta_data: Dict = {
            "site_name": metadata.site_name,
            "base_url": metadata.base_url,
            "generated_at": metadata.generated_at,
            "total_pages": metadata.total_pages,
            "crawl_config": metadata.crawl_config,
            "crawl_stats": metadata.crawl_stats,
        }

        with open(self._metadata_path, "w", encoding="utf-8") as fh:
            yaml.dump(meta_data, fh, default_flow_style=False, sort_keys=False)
        logger.debug("Wrote %s", self._metadata_path)

    def write_content(self, page: ContentPage) -> None:
        """Write a single content page as a Markdown file with YAML frontmatter.

        The file is placed at ``<repo>/content/<page.id>.md``.
        """
        self._content_dir.mkdir(parents=True, exist_ok=True)

        frontmatter = {
            "url": page.url,
            "title": page.title,
            "crawled_at": page.crawled_at,
            "section_id": page.section_id,
        }

        file_path = self._content_dir / f"{page.id}.md"
        content = _serialize_frontmatter(frontmatter, page.markdown)

        with open(file_path, "w", encoding="utf-8") as fh:
            fh.write(content)
        logger.debug("Wrote content file %s", file_path)

    # -- read operations ----------------------------------------------------

    def read_index(self) -> tuple[SectionNode, RepoMetadata]:
        """Read the section index and metadata from disk.

        Detects the format version automatically:
        - **v1** (no ``format_version`` key): flat list of sections, converted
          to a ``SectionNode`` tree via ``_flat_sections_to_tree``.
        - **v2** (``format_version: 2``): native hierarchical tree.

        Returns
        -------
        tuple[SectionNode, RepoMetadata]

        Raises
        ------
        FileNotFoundError
            If index.yaml or metadata.yaml is missing.
        ValueError
            If the YAML content is malformed.
        """
        # -- index.yaml -----------------------------------------------------
        if not self._index_path.is_file():
            raise FileNotFoundError(f"Index file not found: {self._index_path}")

        logger.info("Reading index from %s", self._index_path)

        with open(self._index_path, "r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh)

        if not isinstance(raw, dict):
            raise ValueError(f"index.yaml did not parse to a mapping: {self._index_path}")

        # -- metadata.yaml --------------------------------------------------
        if not self._metadata_path.is_file():
            raise FileNotFoundError(f"Metadata file not found: {self._metadata_path}")

        with open(self._metadata_path, "r", encoding="utf-8") as fh:
            meta_raw = yaml.safe_load(fh)

        if not isinstance(meta_raw, dict):
            raise ValueError(
                f"metadata.yaml did not parse to a mapping: {self._metadata_path}"
            )

        metadata = RepoMetadata(
            site_name=meta_raw.get("site_name", ""),
            base_url=meta_raw.get("base_url", ""),
            generated_at=meta_raw.get("generated_at", ""),
            total_pages=meta_raw.get("total_pages", 0),
            crawl_config=meta_raw.get("crawl_config", {}),
            crawl_stats=meta_raw.get("crawl_stats", {}),
        )

        # -- Detect format version ------------------------------------------
        format_version = raw.get("format_version", 1)

        if format_version >= 2:
            # v2: native hierarchical tree
            root = _dict_to_section_node(raw["sections"])
            all_pages = collect_all_pages(root)
            logger.debug(
                "Read v2 index: %d total pages across tree",
                len(all_pages),
            )
        else:
            # v1: flat list -- convert to tree
            sections_raw = raw.get("sections", [])
            root = SectionNode(
                id="",
                path_segment="",
                title="Root",
                summary="",
                keywords=[],
                pages=[],
                headings=[],
                highlighted_sections=[],
                indexed_sections=[],
                subsections=[],
            )
            for entry in sections_raw:
                pages: List[PageEntry] = []
                source_urls = entry.get("source_urls", [])
                content_files = entry.get("content_files", [])
                for url, file_id in zip(source_urls, content_files):
                    pages.append(
                        PageEntry(
                            page_id=file_id.replace("content/", "").replace(".md", ""),
                            url=url,
                            title=entry.get("title", ""),
                            summary=entry.get("summary", ""),
                            keywords=entry.get("keywords", []),
                            content_file=file_id,
                        )
                    )

                root.subsections.append(
                    SectionNode(
                        id=entry["id"],
                        path_segment=entry["id"],
                        title=entry["title"],
                        summary=entry["summary"],
                        keywords=entry.get("keywords", []),
                        pages=pages,
                        headings=entry.get("headings", []),
                        highlighted_sections=entry.get("highlighted_sections", []),
                        indexed_sections=entry.get("indexed_sections", []),
                        subsections=[],
                    )
                )
            logger.debug(
                "Read v1 index: %d flat sections converted to tree",
                len(root.subsections),
            )

        return root, metadata

    def read_content(self, content_file_ids: List[str]) -> List[ContentPage]:
        """Read one or more content pages from disk.

        Parameters
        ----------
        content_file_ids:
            File identifiers as stored in ``Section.content_file_ids``.
            Each value is a path relative to the repo root, e.g.
            ``"content/page-001.md"``.

        Returns
        -------
        list[ContentPage]
            Successfully loaded pages.  Files that are missing or
            unparseable are logged as warnings and skipped.
        """
        pages: List[ContentPage] = []
        for file_id in content_file_ids:
            file_path = self._root / file_id
            if not file_path.is_file():
                logger.warning("Content file not found, skipping: %s", file_path)
                continue

            try:
                with open(file_path, "r", encoding="utf-8") as fh:
                    text = fh.read()

                meta, body = _parse_frontmatter(text)

                # Derive the page id from the filename (strip .md extension)
                page_id = file_path.stem

                pages.append(
                    ContentPage(
                        id=page_id,
                        url=meta.get("url", ""),
                        title=meta.get("title", ""),
                        crawled_at=str(meta.get("crawled_at", "")),
                        section_id=meta.get("section_id", ""),
                        markdown=body,
                    )
                )
            except (ValueError, yaml.YAMLError) as exc:
                logger.warning(
                    "Failed to parse content file %s: %s", file_path, exc
                )
                continue

        logger.debug("Read %d / %d content files", len(pages), len(content_file_ids))
        return pages

    # -- query --------------------------------------------------------------

    def exists(self) -> bool:
        """Return ``True`` if the repository has been initialised (index.yaml exists)."""
        return self._index_path.is_file()

    # -- dunder -------------------------------------------------------------

    def __repr__(self) -> str:
        return f"FileBasedRepository(repo_path={str(self._root)!r})"


# ---------------------------------------------------------------------------
# Demo / round-trip smoke test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import tempfile
    import shutil

    logging.basicConfig(level=logging.DEBUG, format="%(levelname)s  %(message)s")

    # Create a temporary directory to act as the repo root
    tmp_dir = tempfile.mkdtemp(prefix="ludwig_repo_demo_")
    print(f"Demo repository root: {tmp_dir}\n")

    try:
        repo = FileBasedRepository(tmp_dir)

        # -- Check existence before writing ---------------------------------
        print(f"Repository exists before write: {repo.exists()}")

        # -- Build sample data ----------------------------------------------
        metadata = RepoMetadata(
            site_name="Example Docs",
            base_url="https://docs.example.com",
            generated_at="2026-02-11T10:30:00Z",
            total_pages=3,
            crawl_config={
                "max_depth": 3,
                "delay_seconds": 1.0,
                "include_patterns": ["https://docs.example.com/*"],
            },
            crawl_stats={
                "pages_crawled": 3,
                "pages_skipped": 0,
                "duration_seconds": 12.4,
            },
        )

        sections = [
            Section(
                id="section-001",
                title="Getting Started",
                summary="Installation instructions and initial setup guide.",
                keywords=["install", "setup", "quickstart"],
                source_urls=[
                    "https://docs.example.com/install",
                    "https://docs.example.com/quickstart",
                ],
                content_file_ids=["content/page-001.md", "content/page-002.md"],
            ),
            Section(
                id="section-002",
                title="API Reference",
                summary="Complete API reference for the Example SDK.",
                keywords=["api", "reference", "sdk"],
                source_urls=["https://docs.example.com/api"],
                content_file_ids=["content/page-003.md"],
            ),
        ]

        pages = [
            ContentPage(
                id="page-001",
                url="https://docs.example.com/install",
                title="Installation",
                crawled_at="2026-02-11T10:25:00Z",
                section_id="section-001",
                markdown="# Installation\n\nRun `pip install example-sdk` to get started.\n",
            ),
            ContentPage(
                id="page-002",
                url="https://docs.example.com/quickstart",
                title="Quickstart",
                crawled_at="2026-02-11T10:25:05Z",
                section_id="section-001",
                markdown="# Quickstart\n\n```python\nimport example\nexample.init()\n```\n",
            ),
            ContentPage(
                id="page-003",
                url="https://docs.example.com/api",
                title="API Reference",
                crawled_at="2026-02-11T10:25:10Z",
                section_id="section-002",
                markdown="# API Reference\n\n## example.init()\n\nInitialise the SDK.\n",
            ),
        ]

        # -- Write ----------------------------------------------------------
        print("\n--- Writing repository ---")
        repo.write_index(sections, metadata)
        for page in pages:
            repo.write_content(page)

        print(f"Repository exists after write: {repo.exists()}")

        # -- Show what was written ------------------------------------------
        print("\n--- Files on disk ---")
        for dirpath, dirnames, filenames in os.walk(tmp_dir):
            level = dirpath.replace(tmp_dir, "").count(os.sep)
            indent = "  " * level
            print(f"{indent}{os.path.basename(dirpath)}/")
            sub_indent = "  " * (level + 1)
            for fname in filenames:
                fpath = os.path.join(dirpath, fname)
                size = os.path.getsize(fpath)
                print(f"{sub_indent}{fname}  ({size} bytes)")

        # -- Read back ------------------------------------------------------
        print("\n--- Reading repository ---")
        loaded_root, loaded_meta = repo.read_index()

        print(f"\nMetadata: site_name={loaded_meta.site_name!r}, "
              f"base_url={loaded_meta.base_url!r}, "
              f"total_pages={loaded_meta.total_pages}")

        # v1 flat index is automatically converted to a tree
        print(f"\nTree root: {loaded_root.title}")
        print(f"  Subsections: {len(loaded_root.subsections)}")
        all_loaded_pages = collect_all_pages(loaded_root)
        print(f"  Total pages in tree: {len(all_loaded_pages)}")

        for child in loaded_root.subsections:
            print(f"\n  Section: {child.id} - {child.title}")
            print(f"    Summary:  {child.summary}")
            print(f"    Keywords: {child.keywords}")
            print(f"    Pages:    {len(child.pages)}")
            for p in child.pages:
                file_ids = [p.content_file]
                loaded_pages_list = repo.read_content(file_ids)
                for lp in loaded_pages_list:
                    print(f"      Page {lp.id}: {lp.title!r} (url={lp.url})")
                    preview = lp.markdown.strip().split("\n")[0]
                    print(f"        Body preview: {preview}")

        # -- Verify round-trip fidelity -------------------------------------
        print("\n--- Round-trip verification ---")
        assert loaded_meta.site_name == metadata.site_name
        assert loaded_meta.base_url == metadata.base_url
        assert loaded_meta.generated_at == metadata.generated_at
        assert loaded_meta.total_pages == metadata.total_pages
        assert loaded_meta.crawl_config == metadata.crawl_config
        assert loaded_meta.crawl_stats == metadata.crawl_stats
        # The tree should have the same number of child sections
        assert len(loaded_root.subsections) == len(sections)
        # And total pages should match
        assert len(all_loaded_pages) == len(pages)

        all_file_ids = [p.content_file for p in all_loaded_pages]
        all_loaded = repo.read_content(all_file_ids)
        assert len(all_loaded) == len(pages)
        for orig, loaded in zip(pages, all_loaded):
            assert orig.id == loaded.id
            assert orig.url == loaded.url
            assert orig.title == loaded.title
            assert orig.crawled_at == loaded.crawled_at
            assert orig.markdown == loaded.markdown

        print("All round-trip assertions passed.")

        # -- Edge case: missing content file --------------------------------
        print("\n--- Edge case: missing file ---")
        missing = repo.read_content(["content/nonexistent.md"])
        assert missing == [], f"Expected empty list, got {missing}"
        print("Missing file handled gracefully (returned empty list).")

    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        print(f"\nCleaned up {tmp_dir}")

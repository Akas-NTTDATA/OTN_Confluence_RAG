"""PocketFlow pipeline for the Confluence Reader / Indexer."""

from __future__ import annotations

from pocketflow import Flow

from confluence_reader.nodes.build_index_node import BuildIndexNode, WriteManifestNode
from confluence_reader.nodes.enrich_pages_node import EnrichPagesNode
from confluence_reader.nodes.read_page_tree_node import ReadPageTreeNode
from confluence_reader.nodes.resolve_config_node import ResolveConfigNode
from confluence_reader.nodes.write_pages_node import WritePagesNode


def create_confluence_reader_flow() -> Flow:
    """Build the Confluence Reader indexing flow."""
    resolve_config = ResolveConfigNode(max_retries=1)
    read_page_tree = ReadPageTreeNode(max_retries=3, wait=10)
    write_pages = WritePagesNode(max_retries=1)
    enrich_pages = EnrichPagesNode(max_retries=1)
    build_index = BuildIndexNode(max_retries=1)
    write_manifest = WriteManifestNode(max_retries=1)

    resolve_config >> read_page_tree >> write_pages >> enrich_pages >> build_index >> write_manifest

    return Flow(start=resolve_config)

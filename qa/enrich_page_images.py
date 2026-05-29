"""Compatibility shim for Confluence image enrichment helpers.

The implementation now lives in :mod:`utils.confluence_enrich_page_images`
with the rest of the Confluence Reader / Indexer capability.
"""

from __future__ import annotations

from utils.confluence_enrich_page_images import *  # noqa: F401,F403
from utils.confluence_enrich_page_images import main


if __name__ == "__main__":
    main()

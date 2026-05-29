"""ReadIndexNode -- loads the repository index into shared state.

Reads the YAML index and metadata from the FileBasedRepository,
making the hierarchical section tree available for downstream nodes
(e.g. file selection and content loading).
"""

from __future__ import annotations

import logging
from typing import Any

from pocketflow import Node

from utils.repository import FileBasedRepository, SectionNode, RepoMetadata

logger = logging.getLogger(__name__)


class ReadIndexNode(Node):
    """PocketFlow node that reads the knowledge-base index from disk.

    Shared state consumed
    ---------------------
    repo_path : str
        Filesystem path to the repository root directory.

    Shared state produced
    ---------------------
    index : dict
        ``{"sections": SectionNode, "metadata": RepoMetadata}``
    """

    def prep(self, shared: dict) -> str:
        """Return the repository path from shared state."""
        repo_path = shared.get("repo_path")
        if not repo_path:
            raise ValueError("shared['repo_path'] is missing or empty")
        logger.debug("ReadIndexNode.prep: repo_path=%s", repo_path)
        return repo_path

    def exec(self, prep_res: str) -> tuple[SectionNode, RepoMetadata]:
        """Open the repository, validate it exists, and read the index.

        Parameters
        ----------
        prep_res:
            The repository path returned by ``prep``.

        Returns
        -------
        tuple[SectionNode, RepoMetadata]

        Raises
        ------
        FileNotFoundError
            If the repository directory or index file does not exist.
        ValueError
            If the index YAML is malformed.
        """
        repo = FileBasedRepository(prep_res)

        if not repo.exists():
            raise FileNotFoundError(
                f"Repository does not exist or has no index at: {prep_res}"
            )

        root, metadata = repo.read_index()

        # Validate the tree has content
        from utils.repository import collect_all_pages

        all_pages = collect_all_pages(root)
        if not all_pages and not root.subsections:
            raise ValueError(
                f"Repository index at {prep_res} contains no sections or pages. "
                "Has the indexer been run?"
            )

        logger.info(
            "ReadIndexNode.exec: loaded tree with %d subsections, %d total pages",
            len(root.subsections),
            len(all_pages),
        )
        return root, metadata

    def post(
        self,
        shared: dict,
        prep_res: str,
        exec_res: tuple[SectionNode, RepoMetadata],
    ) -> str | None:
        """Store section tree and metadata in ``shared["index"]``.

        Returns
        -------
        str | None
            Action string for PocketFlow routing.  Returns ``"default"``
            on success so the flow continues to the next node.
        """
        root, metadata = exec_res

        shared["index"] = {
            "sections": root,
            "metadata": metadata,
        }

        logger.info(
            "ReadIndexNode.post: stored section tree in shared['index']",
        )
        return "default"

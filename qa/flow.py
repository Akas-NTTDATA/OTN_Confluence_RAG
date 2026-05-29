"""Complete Q&A flow: read_index -> select_files -> read_content -> answer.

Creates a linear PocketFlow pipeline that loads the knowledge-base index,
selects the most relevant content files for the user's question, reads
their full content, and generates an LLM-powered answer.
"""

from __future__ import annotations

from pocketflow import Flow

from qa.nodes.read_index_node import ReadIndexNode
from qa.nodes.select_files_node import SelectFilesNode
from qa.nodes.read_content_node import ReadContentNode
from qa.nodes.answer_node import AnswerNode


def create_qa_flow() -> Flow:
    """Build and return the Q&A flow.

    Each node is configured with up to 3 retries and a 10-second wait
    between attempts to handle transient failures (e.g. network issues
    when calling the LLM).

    Returns
    -------
    Flow
        A ready-to-run PocketFlow ``Flow`` starting at ``ReadIndexNode``.
    """
    read_index = ReadIndexNode(max_retries=3, wait=10)
    select_files = SelectFilesNode(max_retries=3, wait=10)
    read_content = ReadContentNode(max_retries=3, wait=10)
    answer = AnswerNode(max_retries=3, wait=10)

    read_index >> select_files >> read_content >> answer

    return Flow(start=read_index)

"""CLI entry point for the Ludwig Q&A system.

Supports two modes:

1. **Single question** -- provide ``--question`` to get one answer and exit::

       python -m qa.main --repo /data/repos/example-docs --question "How do I install?"

2. **Interactive multi-turn** -- omit ``--question`` to enter a chat loop::

       python -m qa.main --repo /data/repos/example-docs

Run ``python -m qa.main --help`` for full usage information.
"""

from __future__ import annotations

import argparse
import logging
import sys
import uuid

from qa.flow import create_qa_flow
from utils.call_llm import clear_llm_recording, configure_llm_recording, load_llm_env

logger = logging.getLogger(__name__)


def _build_shared(repo_path: str) -> dict:
    """Return a fresh shared-state dictionary for the Q&A flow.

    Parameters
    ----------
    repo_path:
        Filesystem path to the knowledge-base repository.

    Returns
    -------
    dict
        The initial shared state consumed and populated by flow nodes.
    """
    return {
        "repo_path": repo_path,
        "qa_trace_session_id": f"cli-{uuid.uuid4().hex[:12]}",
        "qa_run_counter": 0,
        "qa_max_content_files": 10,
        "qa_max_pages": 8,
        "index": {},
        "selected_sections": [],
        "loaded_content": {},
        "user_question": "",
        "conversation_history": [],
        "final_answer": "",
        "source_references": [],
    }


def _reset_per_run_state(shared: dict) -> None:
    """Reset transient per-question fields while preserving conversation history.

    Parameters
    ----------
    shared:
        The shared-state dictionary to reset in place.
    """
    shared["index"] = {}
    shared["selected_sections"] = []
    shared["loaded_content"] = {}
    shared["final_answer"] = ""
    shared["source_references"] = []


def _run_question(shared: dict, question: str) -> str:
    """Execute the Q&A flow for a single question.

    Parameters
    ----------
    shared:
        The shared-state dictionary.  Modified in place.
    question:
        The user's question text.

    Returns
    -------
    str
        The generated answer.
    """
    _reset_per_run_state(shared)
    shared["user_question"] = question
    shared["qa_run_counter"] = int(shared.get("qa_run_counter", 0)) + 1
    run_id = f"run-{shared['qa_run_counter']:04d}"

    configure_llm_recording(
        repo_path=shared["repo_path"],
        session_id=shared["qa_trace_session_id"],
        run_id=run_id,
    )

    try:
        flow = create_qa_flow()
        flow.run(shared)
    finally:
        clear_llm_recording()

    return shared.get("final_answer", "")


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments.

    Parameters
    ----------
    argv:
        Argument list (defaults to ``sys.argv[1:]``).

    Returns
    -------
    argparse.Namespace
    """
    parser = argparse.ArgumentParser(
        prog="qa",
        description="Ludwig Q&A -- ask questions about indexed website content.",
    )
    parser.add_argument(
        "--repo",
        required=True,
        help="Path to the knowledge-base repository directory.",
    )
    parser.add_argument(
        "--question",
        default=None,
        help="Ask a single question and exit.  Omit for interactive mode.",
    )
    parser.add_argument(
        "--env-file",
        default=".env",
        help="Env file containing Azure OpenAI credentials.",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Enable verbose (DEBUG) logging.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    """Entry point for the Q&A CLI."""
    args = _parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s  %(name)s  %(message)s",
    )

    load_llm_env(args.env_file)
    shared = _build_shared(args.repo)

    # -- Single-question mode -----------------------------------------------
    if args.question:
        answer = _run_question(shared, args.question)
        print(answer)
        return

    # -- Interactive multi-turn mode ----------------------------------------
    print("Ludwig Q&A -- Interactive Mode")
    print(f"Repository: {args.repo}")
    print("Type your question and press Enter. Empty input or Ctrl+C to quit.\n")

    try:
        while True:
            try:
                question = input("You: ").strip()
            except EOFError:
                # Handle piped input ending
                break

            if not question:
                print("Goodbye!")
                break

            answer = _run_question(shared, question)
            print(f"\nBot: {answer}\n")

            # Preserve conversation history across turns
            shared["conversation_history"].append({
                "role": "user",
                "content": question,
            })
            shared["conversation_history"].append({
                "role": "assistant",
                "content": answer,
            })

    except KeyboardInterrupt:
        print("\n\nGoodbye!")


if __name__ == "__main__":
    main()

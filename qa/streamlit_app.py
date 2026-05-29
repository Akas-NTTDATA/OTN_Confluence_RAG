"""Streamlit chat UI for the QA agent."""

from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path
from typing import Any

import httpx
import streamlit as st

DEFAULT_REPO_PATH = os.getenv("STREAMLIT_REPO_PATH", "data/repo")
DEFAULT_A2A_URL = os.getenv("STREAMLIT_QA_A2A_URL", "http://127.0.0.1:8002/")
REQUEST_TIMEOUT_SECONDS = 180

logger = logging.getLogger(__name__)


def _init_state(repo_path: str, a2a_url: str) -> None:
    """Initialize or refresh session state for the selected A2A endpoint."""
    state_repo = st.session_state.get("repo_path")
    state_url = st.session_state.get("a2a_url")
    if "messages" not in st.session_state or state_repo != repo_path or state_url != a2a_url:
        st.session_state.repo_path = repo_path
        st.session_state.a2a_url = a2a_url
        st.session_state.context_id = ""
        st.session_state.task_id = ""
        st.session_state.messages = []


def _append_turn(question: str, answer: str) -> None:
    """Store UI chat messages."""
    st.session_state.messages.append({"role": "user", "content": question})
    st.session_state.messages.append({"role": "assistant", "content": answer})


def _extract_answer(response_payload: dict[str, Any]) -> str:
    """Extract the assistant answer from an A2A JSON-RPC response."""
    if "error" in response_payload:
        error = response_payload["error"]
        raise RuntimeError(error.get("message", str(error)))

    task = response_payload.get("result", {}).get("task", {})
    if task:
        st.session_state.task_id = task.get("id", st.session_state.get("task_id", ""))
        st.session_state.context_id = task.get(
            "contextId",
            st.session_state.get("context_id", ""),
        )

    artifacts = task.get("artifacts", [])
    for artifact in artifacts:
        if artifact.get("name") == "answer":
            for part in artifact.get("parts", []):
                if part.get("text"):
                    return part["text"]

    status_parts = task.get("status", {}).get("message", {}).get("parts", [])
    for part in status_parts:
        if part.get("text"):
            return part["text"]

    message = response_payload.get("result", {}).get("message", {})
    for part in message.get("parts", []):
        if part.get("text"):
            return part["text"]

    return "The QA agent returned no answer text."


def _ask_qa_agent(*, a2a_url: str, repo_path: str, question: str) -> str:
    """Call the QA A2A agent with JSON-RPC and return the answer."""
    request_id = f"streamlit-{uuid.uuid4().hex[:12]}"
    message: dict[str, Any] = {
        "messageId": f"msg-{uuid.uuid4().hex}",
        "role": "ROLE_USER",
        "parts": [
            {
                "data": {
                    "question": question,
                    "repo_path": repo_path,
                }
            }
        ],
    }
    if st.session_state.get("context_id"):
        message["contextId"] = st.session_state.context_id

    payload = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "SendMessage",
        "params": {
            "message": message,
            "configuration": {
                "acceptedOutputModes": ["text/plain"],
                "returnImmediately": False,
            },
        },
    }

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "A2A-Version": "1.0",
    }
    with httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS) as client:
        response = client.post(a2a_url, headers=headers, json=payload)
        response.raise_for_status()
        return _extract_answer(response.json())


def main() -> None:
    st.set_page_config(page_title="Confluence QA Agent", page_icon="QA", layout="wide")
    st.title("Confluence QA Agent")

    with st.sidebar:
        st.subheader("QA Agent")
        a2a_url = st.text_input("A2A endpoint", value=DEFAULT_A2A_URL)

        st.subheader("Repository")
        repo_path = st.text_input("Path", value=DEFAULT_REPO_PATH)
        repo_index = Path(repo_path) / "index.yaml"
        if repo_index.is_file():
            st.success("Repository index found")
        else:
            st.warning("Repository index not found")

        if st.button("Reset chat", use_container_width=True):
            st.session_state.repo_path = repo_path
            st.session_state.a2a_url = a2a_url
            st.session_state.context_id = ""
            st.session_state.task_id = ""
            st.session_state.messages = []
            st.rerun()

    _init_state(repo_path, a2a_url)

    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])

    question = st.chat_input("Ask a question about the indexed Confluence repository")
    if not question:
        return

    with st.chat_message("user"):
        st.markdown(question)

    with st.chat_message("assistant"):
        with st.spinner("Calling the QA A2A agent..."):
            try:
                answer = _ask_qa_agent(
                    a2a_url=a2a_url,
                    repo_path=repo_path,
                    question=question,
                )
            except Exception as exc:
                logger.exception("QA Streamlit request failed")
                answer = f"Failed to answer the question: {exc}"
            st.markdown(answer)

    _append_turn(question, answer)


if __name__ == "__main__":
    main()

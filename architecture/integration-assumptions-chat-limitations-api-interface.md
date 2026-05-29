# Integration Assumptions, Provisional Chat Limitations, and API Interface Expectations

Date: 2026-05-08

## Purpose

This document defines the current integration assumptions, known limitations of the provisional chat experience, and expected API/interface contracts for the Confluence Knowledge QA solution.

The solution currently exposes two A2A-compatible JSON-RPC services:

- Confluence Reader / Indexer Agent: builds or updates a local knowledge repository from Confluence content.
- Website Q&A Agent: answers user questions against a pre-built repository.

The Streamlit UI is a provisional chat client for the Website Q&A Agent.

## Integration Assumptions

### Runtime and Deployment

- The Confluence Reader / Indexer, QA Agent, and Streamlit UI can run as separate services.
- Docker Compose uses a shared named volume mounted at `/data/repos`.
- Kubernetes uses a shared PersistentVolumeClaim named `confluence-qa-repos-pvc`.
- The Confluence Reader / Indexer requires write access to the repository volume.
- The QA Agent and Streamlit UI require read access to the same repository volume.
- The QA Agent currently assumes the repository has already been generated and contains an `index.yaml`.
- The Streamlit UI assumes the QA A2A endpoint is reachable from the UI container or pod.
- Internal service discovery names are assumed to match deployment configuration:
  - Confluence Reader / Indexer: `confluence-indexer-a2a`
  - QA Agent: `qa-a2a`
  - Streamlit UI: `streamlit-ui`

### Configuration and Secrets

- Secrets are injected at runtime through `.env`, Docker `env_file`, or Kubernetes Secret.
- Secrets must not be baked into Docker images.
- Required external credentials include Confluence credentials and Azure OpenAI credentials.
- Runtime defaults can be supplied through environment variables or Kubernetes ConfigMap.
- The Confluence Reader / Indexer accepts either direct request fields or defaults from environment variables.
- The QA Agent can receive either an explicit `repo_path`, a `repo_name`, or use the `REPO_PATH` default.

### Repository Contract

- The generated repository is filesystem-based.
- The expected repository structure includes:
  - `index.yaml`
  - `metadata.yaml`
  - `content/`
  - `master/content/`
  - `enriched_content/`
  - `assets/`
  - `page_artifacts/`
  - `confluence_manifest.json`
  - `query_logs/`
- The QA Agent reads from `index.yaml` and related content files during answer generation.
- Repository paths passed through APIs must be valid from the perspective of the receiving service container or pod, not only from the caller machine.

### Protocol Assumptions

- Both services expose A2A-compatible HTTP endpoints.
- Agent discovery is available at:
  - `GET /.well-known/agent-card.json`
  - `GET /.well-known/agent.json`
- JSON-RPC requests are sent to:
  - `POST /`
- JSON-RPC version is `2.0`.
- The current callable method is `SendMessage`.
- Input messages use A2A message parts.
- Structured JSON input is sent in a `data` part.
- Plain text input is also supported for selected use cases.
- Default accepted output is `text/plain`; the Confluence Reader / Indexer also emits structured JSON in an artifact data part.

## Known Limitations of Provisional Chat

- Chat state is in memory only.
- Chat context is keyed by A2A `contextId` and is lost when the QA Agent process restarts.
- Horizontal scaling of the QA Agent is limited because conversation history is process-local.
- The Kubernetes QA deployment is intentionally set to one replica while chat memory remains in process.
- Chat history is not persisted to a database or external session store.
- There is no cross-device or cross-browser session recovery.
- The Streamlit reset button clears only the current UI session state.
- The Streamlit UI currently surfaces the final answer text, but not a structured list of source references as separate UI metadata.
- The QA Agent stores `source_references` internally, but the A2A response currently returns the answer as text rather than a separate structured sources artifact.
- Long-running requests are synchronous from the Streamlit client's perspective, with a current client timeout of 180 seconds.
- Cancellation support exists at the A2A task handler level, but the Streamlit UI does not expose an explicit cancel control.
- Authentication and authorization are not handled by the Streamlit UI or A2A services directly in the current provisional setup.
- Error display is basic: the Streamlit UI renders the exception message as chat output.
- The QA retrieval flow limits selected content through configured caps, currently `qa_max_content_files` of 10 and `qa_max_pages` of 8 in the task handler shared state.
- Answers are generated from selected repository content only. If the relevant content is not indexed or selected, the answer may be incomplete.

## API and Interface Expectations

### Common A2A JSON-RPC Envelope

All service requests use the following high-level JSON-RPC envelope:

```json
{
  "jsonrpc": "2.0",
  "id": "client-generated-request-id",
  "method": "SendMessage",
  "params": {
    "message": {
      "messageId": "client-generated-message-id",
      "role": "ROLE_USER",
      "parts": []
    },
    "configuration": {
      "acceptedOutputModes": ["text/plain"],
      "returnImmediately": false
    }
  }
}
```

Key items:

- `jsonrpc`: Must be `2.0`.
- `id`: Client-generated request correlation ID.
- `method`: Must be `SendMessage` for the current implementation.
- `params.message.messageId`: Client-generated message ID.
- `params.message.role`: User messages should use `ROLE_USER`.
- `params.message.contextId`: Optional. Use it for follow-up QA messages that should preserve chat context.
- `params.message.parts`: A2A content parts. Use `data` for structured JSON input or `text` for plain text.
- `params.configuration.acceptedOutputModes`: Should include `text/plain`.
- `params.configuration.returnImmediately`: Use `false` when the client expects the task result in the response.

### Website Q&A Agent Interface

Default local endpoint:

```text
POST http://127.0.0.1:8002/
```

Docker/Kubernetes internal endpoint:

```text
POST http://qa-a2a:8002/
```

Discovery:

```text
GET http://127.0.0.1:8002/.well-known/agent.json
GET http://127.0.0.1:8002/.well-known/agent-card.json
```

Supported input modes:

- `text/plain`
- `application/json`

Supported output mode:

- `text/plain`

#### Structured QA Request

```json
{
  "jsonrpc": "2.0",
  "id": "qa-request-001",
  "method": "SendMessage",
  "params": {
    "message": {
      "messageId": "msg-qa-001",
      "role": "ROLE_USER",
      "parts": [
        {
          "data": {
            "question": "How do I create a report?",
            "repo_path": "/data/repos/repo"
          }
        }
      ]
    },
    "configuration": {
      "acceptedOutputModes": ["text/plain"],
      "returnImmediately": false
    }
  }
}
```

#### Follow-Up QA Request

Use the previous response `contextId` when sending a follow-up question.

```json
{
  "jsonrpc": "2.0",
  "id": "qa-request-002",
  "method": "SendMessage",
  "params": {
    "message": {
      "messageId": "msg-qa-002",
      "contextId": "context-from-previous-response",
      "role": "ROLE_USER",
      "parts": [
        {
          "data": {
            "question": "Can you summarize the previous answer?",
            "repo_path": "/data/repos/repo"
          }
        }
      ]
    },
    "configuration": {
      "acceptedOutputModes": ["text/plain"],
      "returnImmediately": false
    }
  }
}
```

#### QA Request Fields

| Field | Required | Description |
| --- | --- | --- |
| `question` | Yes, for structured input | User question to answer. |
| `repo_path` | Optional | Absolute or container-visible path to the repository. Takes precedence over `repo_name`. |
| `repo_name` | Optional | Repository folder name under the service `REPO_PATH`. |
| text part | Optional alternative | If a text part is supplied, the full text is treated as the question. |

Repository path resolution order:

1. `repo_path`, when supplied.
2. `REPO_PATH/repo_name`, when `repo_name` is supplied.
3. `REPO_PATH`, when neither is supplied.

#### Expected QA Response Shape

The A2A SDK returns a JSON-RPC response containing a task. The final answer is expected in the `answer` artifact and usually also in the completed task status message.

```json
{
  "jsonrpc": "2.0",
  "id": "qa-request-001",
  "result": {
    "task": {
      "id": "task-id",
      "contextId": "context-id",
      "status": {
        "state": "TASK_STATE_COMPLETED",
        "message": {
          "role": "ROLE_AGENT",
          "parts": [
            {
              "text": "Generated answer text."
            }
          ]
        }
      },
      "artifacts": [
        {
          "name": "answer",
          "parts": [
            {
              "text": "Generated answer text."
            }
          ]
        }
      ]
    }
  }
}
```

Key response items:

- `result.task.id`: Server/task identifier for the request.
- `result.task.contextId`: Context identifier to reuse for follow-up chat.
- `result.task.status.state`: Task lifecycle state.
- `result.task.status.message.parts[].text`: Status or final answer text.
- `result.task.artifacts[name=answer].parts[].text`: Primary answer text.

#### QA Error Response Expectations

Input validation errors are returned through failed task status messages.

Examples:

- Missing message: `Input error: No A2A message was provided.`
- Missing structured question: `Input error: 'question' is required in structured input.`
- Missing task or context ID: `Input error: A2A task_id and context_id are required.`

### Confluence Reader / Indexer Agent Interface

Default local endpoint:

```text
POST http://127.0.0.1:8001/
```

Docker/Kubernetes internal endpoint:

```text
POST http://confluence-indexer-a2a:8001/
```

Discovery:

```text
GET http://127.0.0.1:8001/.well-known/agent.json
GET http://127.0.0.1:8001/.well-known/agent-card.json
```

Supported input modes:

- `application/json`
- `text/plain`

Supported output modes:

- `application/json`
- `text/plain`

#### Structured Indexing Request

```json
{
  "jsonrpc": "2.0",
  "id": "index-request-001",
  "method": "SendMessage",
  "params": {
    "message": {
      "messageId": "msg-index-001",
      "role": "ROLE_USER",
      "parts": [
        {
          "data": {
            "repo_path": "/data/repos/repo",
            "page_links": "https://company.atlassian.net/wiki/spaces/ABC/pages/123456/Page+One;https://company.atlassian.net/wiki/spaces/ABC/pages/789012/Page+Two",
            "env_file": ".env",
            "max_pages": 0,
            "max_attachments_per_page": 25,
            "resume_existing": true
          }
        }
      ]
    },
    "configuration": {
      "acceptedOutputModes": ["text/plain", "application/json"],
      "returnImmediately": false
    }
  }
}
```

#### Plain Text Indexing Request

Plain text input is treated as a single Confluence seed URL. In this mode, `CONFLUENCE_INDEXER_REPO` or `REPO_PATH` must provide the repository path.

```json
{
  "jsonrpc": "2.0",
  "id": "index-request-002",
  "method": "SendMessage",
  "params": {
    "message": {
      "messageId": "msg-index-002",
      "role": "ROLE_USER",
      "parts": [
        {
          "text": "https://company.atlassian.net/wiki/spaces/ABC/pages/123456/Page+One"
        }
      ]
    },
    "configuration": {
      "acceptedOutputModes": ["text/plain", "application/json"],
      "returnImmediately": false
    }
  }
}
```

#### Indexing Request Fields

| Field | Required | Description |
| --- | --- | --- |
| `repo_path` | Yes, unless supplied by environment | Output repository path. Aliases accepted: `repo`, `output_path`, `target_storage_path`. |
| `seed_url` | Optional | Single Confluence seed page URL. |
| `page_links` | Optional | Semicolon-separated Confluence page URLs. Aliases accepted: `root_page_links`, `page_urls`, `links`. |
| `env_file` | Optional | Environment file used for Confluence and Azure OpenAI configuration. Defaults to `.env`. |
| `indexing_mode` | Optional | Must be `base_page_subtree`. |
| `max_pages` | Optional | Maximum pages to index. `0` means no explicit cap. |
| `max_attachments_per_page` | Optional | Maximum attachments processed per page. Defaults to `25`. |
| `resume_existing` | Optional | Continue from existing repository state. Defaults to `true`. |
| `fresh` | Optional alias | When `true`, maps to `resume_existing: false`. |

Default values may also come from:

- `CONFLUENCE_INDEXER_REPO`
- `REPO_PATH`
- `APP_CONFLUENCE_BASE_PAGE`
- `APP_CONFLUENCE_PAGE`
- `CONFLUENCE_INDEXER_PAGE_LINKS`
- `CONFLUENCE_ENV_FILE`
- `CONFLUENCE_INDEXER_MAX_PAGES`
- `CONFLUENCE_INDEXER_MAX_ATTACHMENTS_PER_PAGE`
- `CONFLUENCE_INDEXER_RESUME_EXISTING`

#### Expected Indexing Response Shape

The Confluence Reader / Indexer response returns a text summary and a structured data part under the `confluence-indexer-result` artifact.

```json
{
  "jsonrpc": "2.0",
  "id": "index-request-001",
  "result": {
    "task": {
      "id": "task-id",
      "contextId": "context-id",
      "status": {
        "state": "TASK_STATE_COMPLETED",
        "message": {
          "role": "ROLE_AGENT",
          "parts": [
            {
              "text": "Indexed 2 Confluence page(s) from space ABC into /data/repos/repo."
            }
          ]
        }
      },
      "artifacts": [
        {
          "name": "confluence-indexer-result",
          "parts": [
            {
              "text": "Indexed 2 Confluence page(s) from space ABC into /data/repos/repo."
            },
            {
              "data": {
                "status": "success",
                "summary": "Indexed 2 Confluence page(s) from space ABC into /data/repos/repo.",
                "indexed_page_count": 2,
                "output_location": "/data/repos/repo",
                "space_key": "ABC",
                "log_path": "",
                "warnings": [],
                "errors": [],
                "stats": {
                  "repo_path": "/data/repos/repo",
                  "pages_written": 2,
                  "space_key": "ABC"
                }
              }
            }
          ]
        }
      ]
    }
  }
}
```

Key response items:

- `result.task.id`: Server/task identifier.
- `result.task.contextId`: A2A context identifier.
- `result.task.status.state`: `TASK_STATE_COMPLETED` for success or failed state for unsuccessful indexing.
- `result.task.artifacts[name=confluence-indexer-result].parts[].text`: Human-readable indexing summary.
- `result.task.artifacts[name=confluence-indexer-result].parts[].data.status`: `success` or `failed`.
- `indexed_page_count`: Number of pages written.
- `output_location`: Repository location created or updated.
- `space_key`: Confluence space key, when available.
- `warnings`: Non-fatal issues.
- `errors`: Fatal issues when indexing fails.
- `stats`: Raw workflow result details.

#### Indexing Error Response Expectations

Input validation errors are returned through failed task status messages.

Examples:

- Missing repository path: `Input error: 'repo_path' is required.`
- Invalid page link list: `Input error: ...`
- Unsupported mode: `Input error: 'indexing_mode' must be one of: base_page_subtree.`
- Negative limits: `Input error: 'max_pages' must be greater than or equal to 0.`

## Key Interface Items to Preserve

- Keep `SendMessage` as the JSON-RPC method unless the A2A SDK integration is explicitly upgraded.
- Preserve `contextId` for multi-turn QA.
- Keep `repo_path` container-visible and consistent across Indexer, QA, and Streamlit.
- Return final QA answers in an artifact named `answer`.
- Return Confluence indexing results in an artifact named `confluence-indexer-result`.
- Keep secrets out of request payload examples and deployment images.
- Prefer structured `data` parts for integrations; reserve plain text for simple manual testing.

## Recommended Follow-Up Hardening

- Persist QA chat state outside process memory.
- Add authentication and authorization at the API boundary.
- Return QA source references as a structured artifact.
- Add a formal OpenAPI-style facade if non-A2A clients need a simpler contract.
- Add explicit request/response schema validation tests for both A2A services.
- Add client-facing error codes in addition to human-readable error messages.

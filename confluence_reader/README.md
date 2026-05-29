# Confluence Reader / Indexer Agent

This folder owns the Confluence Reader / Indexer capability. It builds a local
QA-ready repository from Confluence pages, enriches image-heavy content with
LLM-generated summaries, and writes metadata used later by the QA workflow.

## How It Works

- `main.py` is the public entry point. It validates an indexing request, calls
  the Confluence Reader flow through `build_repository`, and returns a
  structured response.
- `flow.py` builds the PocketFlow pipeline.
- `nodes/` contains the Confluence Reader subprocesses:
  `resolve_config_node.py`, `read_page_tree_node.py`, `write_pages_node.py`,
  `enrich_pages_node.py`, and `build_index_node.py`.
- `agent_card.py`, `task_handler.py`, and `a2a_server.py` expose the agent over
  A2A in the same shape as the Ludwig indexer and QA modules.
- Confluence helper modules live under `utils/confluence_*.py`, including
  request models, page-tree parsing, lower-level workflow helpers, image
  enrichment, index enrichment, and section-context utilities.

The workflow writes repository content, enriched content, image artifacts,
`index.yaml`, metadata, `confluence_manifest.json`, and query logs.

## Required Configuration

At minimum, provide:

- `repo_path`: output repository folder.
- Confluence scope from either `seed_url`, `APP_CONFLUENCE_BASE_PAGE`, or
  `APP_CONFLUENCE_BASE_URL` plus `APP_CONFLUENCE_SPACE_KEY`.
- To index multiple page trees, provide `page_links` as one or more page URLs
  separated by semicolons.
- Confluence credentials from either `APP_CONFLUENCE_PAT` or
  `APP_CONFLUENCE_USERNAME` plus `APP_CONFLUENCE_API_TOKEN`.
- Azure OpenAI settings in the same env file for image summaries:
  `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`,
  `AZURE_OPENAI_API_VERSION`, and `AZURE_OPENAI_MODEL`.

Common optional settings:

- `env_file`: defaults to `.env`.
- `max_pages`: `0` means the full configured subtree.
- `max_attachments_per_page`: maximum attachments to inspect per page.
- `resume_existing`: reuse existing page artifacts when possible.

## Run It

Direct agent CLI:

```powershell
python -m confluence_reader.main --repo local_confluence_repo_2 --env-file .env --page-links "https://company.atlassian.net/wiki/spaces/ABC/pages/123456/Page+One;https://company.atlassian.net/wiki/spaces/ABC/pages/789012/Page+Two"
```

Utility workflow CLI:

```powershell
python -m utils.confluence_workflow --repo local_confluence_repo_2 --env-file .env --page-links "https://company.atlassian.net/wiki/spaces/ABC/pages/123456/Page+One"
```

A2A server:

```powershell
python -m confluence_reader.a2a_server
```

For A2A, send JSON such as:

```json
{
  "repo_path": "local_confluence_repo_2",
  "page_links": "https://company.atlassian.net/wiki/spaces/ABC/pages/123456/Page+One;https://company.atlassian.net/wiki/spaces/ABC/pages/789012/Page+Two",
  "env_file": ".env",
  "max_pages": 1,
  "resume_existing": true
}
```

## Outputs

The output repository is written to `repo_path` and typically contains:

- `index.yaml`
- `metadata.yaml`
- `content/`
- `master/content/`
- `enriched_content/`
- `assets/`
- `page_artifacts/`
- `confluence_manifest.json`
- `query_logs/`

`confluence_manifest.json` includes each indexed page and, when available,
`parent_page_id` / `parent_repo_page_id` so the original tree can be rebuilt.

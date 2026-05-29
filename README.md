# Confluence Knowledge QA

Build a local knowledge repository from Confluence pages, enrich image-heavy content with vision summaries, then ask questions over the generated repository.

## What Is Kept

- `confluence_reader/`: builds repositories from Confluence REST API pages.
  Includes the Confluence Reader / Indexer Agent, PocketFlow pipeline nodes,
  A2A server, focused utilities, and tests for indexing.
- `qa/`: reads generated repositories and answers questions.
- `utils/`: shared repository and LLM client helpers.
- `local_confluence_repo*/`: sample/generated repositories that can be queried by QA.

## Local Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-confluence.txt
pip install -r requirements-qa.txt
```

Keep your private credentials in `.env`. Do not commit `.env`.

## Generate A Confluence Repo

```powershell
python -m confluence_reader.main `
  --repo local_confluence_repo_2 `
  --env-file .env `
  --page-links "https://company.atlassian.net/wiki/spaces/ABC/pages/123456/Page+One;https://company.atlassian.net/wiki/spaces/ABC/pages/789012/Page+Two"
```

You can also run the indexer through the agent facade:

```powershell
python -m confluence_reader.main `
  --repo local_confluence_repo_2 `
  --env-file .env `
  --page-links "https://company.atlassian.net/wiki/spaces/ABC/pages/123456/Page+One"
```

The builder writes:

- `index.yaml`
- `metadata.yaml`
- `content/`
- `master/content/`
- `enriched_content/`
- `assets/`
- `page_artifacts/`
- `confluence_manifest.json`
- `query_logs/`

## Query A Repo

Single question:

```powershell
python -m qa.main --repo local_confluence_repo_2 --question "How do I create a report?"
```

Interactive mode:

```powershell
python -m qa.main --repo local_confluence_repo_2
```

Streamlit QA UI:

```powershell
streamlit run qa/streamlit_app.py
```

Optional A2A QA server:

```powershell
python -m qa.a2a_server
```

Optional A2A Confluence Reader / Indexer server:

```powershell
python -m confluence_reader.a2a_server
```

## Docker

The Docker setup builds one shared image from the root `Dockerfile` and runs
three services with one shared repository volume:

- `confluence-reader`: A2A Confluence Reader / Indexer on port `8001`.
- `qa`: A2A QA agent on port `8002`.
- `streamlit`: browser UI on port `8501`.

Start everything locally:

```powershell
docker compose up --build
```

Open the UI:

```text
http://127.0.0.1:8501
```

The services read credentials from your local `.env` at runtime. The `.env`
file is excluded from Docker images.

## Kubernetes

Kubernetes manifests are under `k8s/`:

- `pvc.yaml`: shared repository storage.
- `configmap.yaml`: non-secret runtime defaults.
- `secrets.yaml`: placeholder credentials.
- `confluence-reader-deployment.yaml`: Confluence Reader A2A service.
- `qa-deployment.yaml`: QA A2A service.
- `streamlit-deployment.yaml`: Streamlit UI service.

Apply them after replacing placeholder secrets and image names:

```powershell
kubectl apply -f k8s/pvc.yaml
kubectl apply -f k8s/configmap.yaml
kubectl apply -f k8s/secrets.yaml
kubectl apply -f k8s/confluence-reader-deployment.yaml
kubectl apply -f k8s/qa-deployment.yaml
kubectl apply -f k8s/streamlit-deployment.yaml
```

The QA deployment uses one replica because chat session memory is currently
stored inside the running QA process.

## Notes

- `qa` uses AI Factory for section selection and Azure OpenAI for final answer generation.
- `confluence_reader` uses Azure OpenAI to enrich image placeholders when generating `enriched_content/`.
- Generated folders such as `local_confluence_repo*/` are ignored by `.gitignore`; keep them locally as working data or sample repos.

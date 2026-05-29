FROM python:3.11-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1
ENV CONFLUENCE_INDEXER_HOST=0.0.0.0
ENV CONFLUENCE_INDEXER_PORT=8001
ENV QA_HOST=0.0.0.0
ENV QA_PORT=8002
ENV REPO_PATH=/data/repo
ENV STREAMLIT_QA_A2A_URL=http://qa:8002/
ENV STREAMLIT_REPO_PATH=/data/repo

RUN find /etc/apt -type f -name "*.list" -exec sed -i 's|http://|https://|g' {} \; \
    && apt-get update 

COPY requirements-common.txt requirements-confluence.txt requirements-qa.txt ./
RUN pip install --no-cache-dir -r requirements-confluence.txt -r requirements-qa.txt

COPY utils/ ./utils/
COPY confluence_reader/ ./confluence_reader/
COPY qa/ ./qa/

RUN mkdir -p /data/repo

EXPOSE 8001 8002 8501

CMD ["streamlit", "run", "qa/streamlit_app.py", "--server.address=0.0.0.0", "--server.port=8501"]

# Build-Kontext: Repo-Root (drk-shared muss mit ins Image). Nur auf dem GX10
# (aarch64, CUDA 13) bauen — torch kommt aus dem CUDA-13-Index.
FROM python:3.12-slim
WORKDIR /app
ENV HF_HOME=/app/hf PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1
RUN pip install torch==2.14.1 --index-url https://download.pytorch.org/whl/cu130
COPY packages/shared /packages/shared
RUN pip install /packages/shared
COPY services/privacy-service/pyproject.toml .
COPY services/privacy-service/src ./src
RUN pip install ".[ml]"
# Modell beim Build laden — zur Laufzeit kein Internetzugriff
RUN python -c "from gliner import GLiNER; GLiNER.from_pretrained('urchade/gliner_multi_pii-v1')"
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
COPY services/privacy-service/eval ./eval
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8010"]

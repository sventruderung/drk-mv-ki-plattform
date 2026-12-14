# Build-Kontext: Repo-Root (drk-shared muss mit ins Image). Nur auf dem GX10
# (aarch64, CUDA 13) bauen — torch kommt aus dem CUDA-13-Index.
FROM python:3.12-slim
WORKDIR /app
ENV HF_HOME=/app/hf PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1
RUN useradd --system --uid 10001 --home-dir /app app
RUN pip install torch==2.14.1 --index-url https://download.pytorch.org/whl/cu130
COPY packages/shared /packages/shared
RUN pip install /packages/shared
# Abhängigkeiten aus pyproject (ml-Extra) ohne Quellcode installieren → Layer bleibt bei Codeänderungen
COPY services/privacy-service/pyproject.toml .
RUN python -c "import tomllib; p = tomllib.load(open('pyproject.toml', 'rb'))['project']; print('\\n'.join(p['dependencies'] + p['optional-dependencies']['ml']))" > /tmp/req.txt \
 && pip install -r /tmp/req.txt
# Modell auf festen Commit beim Build laden — zur Laufzeit kein Internetzugriff
RUN python -c "from gliner import GLiNER; GLiNER.from_pretrained('urchade/gliner_multi_pii-v1', revision='1fcf13e85f4eef5394e1fcd406cf2ca9ea82351d')" \
 && chown -R app:app /app/hf
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
COPY services/privacy-service/src ./src
COPY services/privacy-service/eval ./eval
USER app
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8010"]

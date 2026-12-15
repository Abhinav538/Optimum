# Optimum API: FastAPI + Pyomo/HiGHS + OR-Tools, served by uvicorn on port 8000.
# Settings come from the environment (docker-compose passes backend/.env); no secret is
# baked into the image.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv

# Dependencies first (read from pyproject.toml), so code changes reuse this layer.
COPY pyproject.toml ./
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']))" > requirements.txt \
    && pip install -r requirements.txt

COPY app ./app

RUN useradd --create-home --uid 10001 optimum
USER optimum

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"]

# One worker: the rate limiter and HiGHS's thread pool live in the process. Behind a proxy,
# set TRUST_PROXY_HEADERS=true so rate limits apply to the address the proxy appended.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

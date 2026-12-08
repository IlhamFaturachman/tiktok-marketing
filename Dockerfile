FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Install the package first (its dependency layer changes rarely).
COPY pyproject.toml README.md ./
COPY tiktok_marketing/ tiktok_marketing/
RUN pip install --no-cache-dir .

# Schema and operational scripts.
COPY db/ db/
COPY scripts/ scripts/

RUN useradd --create-home --uid 1000 app \
    && chown -R app:app /app
USER app

EXPOSE 8000

CMD ["python", "-m", "uvicorn", "tiktok_marketing.api:app", "--host", "0.0.0.0", "--port", "8000"]

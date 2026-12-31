FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml ./
COPY seed_agent ./seed_agent

RUN pip install --no-cache-dir .

CMD ["python", "-m", "seed_agent.onboarding_worker"]

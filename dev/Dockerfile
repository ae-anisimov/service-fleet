FROM python:3.13-slim

WORKDIR /workspace
RUN apt-get update \
    && apt-get install -y --no-install-recommends git curl cron procps \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt requirements-dev.txt ./
# The development image also has the test tools.
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY . .

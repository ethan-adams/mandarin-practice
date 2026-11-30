# mandarin-api: runs on a small Lightsail box as a docker-compose service.
# faster-whisper (the `transcribe` extra) is installed here for the live service;
# the model is downloaded lazily at runtime and cached in a mounted volume.
FROM python:3.11-slim

WORKDIR /app

# ffmpeg is needed by faster-whisper to decode uploaded clips.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
RUN pip install --no-cache-dir ".[transcribe]"

COPY app ./app
COPY scripts ./scripts

ENV WHISPER_MODEL=base
ENV MANDARIN_ENV=production
# Trust X-Forwarded-For so rate limits see the real client IP, not the proxy.
# Safe only because the container publishes no host port: the reverse proxy on
# the private docker network is the only thing that can reach it.
ENV FORWARDED_ALLOW_IPS=*
EXPOSE 8000

# One worker on purpose: the rate limits and the whisper gate live in memory.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--workers", "1"]

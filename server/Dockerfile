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
# Only private addresses are trusted as proxies (the reverse proxy sits on the
# private docker network). uvicorn then takes the last address in the header
# that is not a proxy, so a value the caller sent itself is never used, even
# if the proxy appends to the header.
ENV FORWARDED_ALLOW_IPS=10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,127.0.0.1
EXPOSE 8000

# One worker on purpose: the rate limits and the whisper gate live in memory.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--workers", "1"]

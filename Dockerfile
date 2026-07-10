FROM python:3.11-slim

WORKDIR /app

# Install GLib system dependencies often required by OpenCV wrappers, and ffmpeg for audio extraction
RUN apt-get update && apt-get install -y --no-install-recommends \
    libglib2.0-0 \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py .

# Define directories as required by the hackathon spec
RUN mkdir -p /input /output

# Inject API key during build
ARG FIREWORKS_API_KEY
ENV FIREWORKS_API_KEY=${FIREWORKS_API_KEY}

ENTRYPOINT ["python", "main.py"]

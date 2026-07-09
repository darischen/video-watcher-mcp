FROM python:3.12-slim

WORKDIR /app

# ffmpeg/ffprobe are shelled out to by the watch scripts for frame + audio extraction.
RUN apt-get update && apt-get install -y \
    ffmpeg \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Install Python deps (mcp SDK + yt-dlp binary on PATH).
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# App + bundled claude-video scripts.
COPY server.py .
COPY scripts/ ./scripts/

# FastMCP binds $PORT (Render injects it) and serves the MCP endpoint at /mcp.
EXPOSE 8000

CMD ["python", "server.py"]

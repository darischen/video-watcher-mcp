#!/usr/bin/env python3
"""
MCP server wrapping claude-video for the claude.ai web UI.

Serves a single `watch_video` tool over streamable-HTTP (the transport
claude.ai remote connectors use). The tool runs the bundled watch.py,
reads the extracted JPEG frames off local disk, and returns them inline as
base64 image content plus the markdown report (metadata + transcript).

Why inline images: the frames live on THIS server's disk. claude.ai cannot
Read a server-local file path, so the bytes have to travel in the tool result.
"""

import base64
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ImageContent, TextContent

SCRIPTS_DIR = Path(__file__).parent / "scripts"
WATCH_SCRIPT = SCRIPTS_DIR / "watch.py"

PORT = int(os.environ.get("PORT", "8000"))

# stateless_http: Render's free tier scales to zero, so don't rely on
# session state surviving between requests.
mcp = FastMCP(
    "video-watcher",
    host="0.0.0.0",
    port=PORT,
    stateless_http=True,
)


def _encode_frame(path: Path) -> ImageContent:
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return ImageContent(type="image", data=b64, mimeType="image/jpeg")


@mcp.tool()
def watch_video(url: str, max_frames: int = 30) -> list:
    """Watch a video from a URL and return its frames plus transcript.

    Downloads the video (yt-dlp), extracts evenly-spaced frames (ffmpeg), and
    transcribes it (native captions, else Groq/OpenAI Whisper). Returns the
    frames as inline images and a markdown report with metadata + a
    timestamped transcript.

    Args:
        url: Video URL (YouTube, TikTok, Vimeo, X, etc.). yt-dlp-supported hosts.
        max_frames: Frame cap. Default 30 to keep the response small for the web
            UI. Hard max 100. Higher = more visual detail but a much larger
            (slower, pricier) response.
    """
    url = (url or "").strip()
    if not url:
        return [TextContent(type="text", text="Error: a video URL is required.")]

    max_frames = max(1, min(int(max_frames), 100))

    # Control the working dir so we know exactly where frames land, instead of
    # scraping watch.py's stderr for the tmp path it picked.
    work = Path(tempfile.mkdtemp(prefix="watch-mcp-"))
    try:
        result = subprocess.run(
            [
                "python3", str(WATCH_SCRIPT), url,
                "--max-frames", str(max_frames),
                "--out-dir", str(work),
            ],
            capture_output=True,
            text=True,
            timeout=600,
        )

        if result.returncode != 0:
            err = (result.stderr or "unknown error").strip()[-1500:]
            return [TextContent(type="text", text=f"watch.py failed:\n{err}")]

        # stdout is the markdown report (metadata + frame list + transcript).
        report = result.stdout.strip()

        frames_dir = work / "frames"
        frame_files = sorted(frames_dir.glob("frame_*.jpg")) if frames_dir.exists() else []

        content: list = [TextContent(type="text", text=report or "(no report)")]
        content.extend(_encode_frame(f) for f in frame_files)

        if not frame_files:
            content.append(TextContent(
                type="text",
                text="Warning: no frames were extracted. See the report above.",
            ))
        return content

    except subprocess.TimeoutExpired:
        return [TextContent(
            type="text",
            text="Video processing timed out (>10 min). Try a shorter video or lower max_frames.",
        )]
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    # streamable-http is the transport claude.ai remote connectors speak.
    # Endpoint defaults to /mcp on the configured host:port.
    mcp.run(transport="streamable-http")

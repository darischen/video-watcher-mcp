#!/usr/bin/env python3
"""
MCP server wrapping claude-video for claude.ai web UI.
Exposes video watching as an HTTP+SSE MCP server.
"""

import json
import subprocess
import tempfile
import os
import sys
from pathlib import Path
from typing import Any

from mcp.server.sse import SseServerTransport
from mcp.server import Server
from mcp.types import Tool, TextContent, ToolResult

# Initialize MCP server
server = Server("video-watcher")

# Path to claude-video scripts (will be baked into container)
WATCH_SCRIPT = Path(__file__).parent / "scripts" / "watch.py"


def run_watch(url: str, max_frames: int = 100) -> dict:
    """Run the watch.py script and parse output."""
    try:
        # Run the watch script
        result = subprocess.run(
            ["python3", str(WATCH_SCRIPT), url, "--max-frames", str(max_frames)],
            capture_output=True,
            text=True,
            timeout=300,  # 5 minute timeout for very long videos
        )

        if result.returncode != 0:
            return {
                "status": "error",
                "error": result.stderr or "Unknown error running watch script",
            }

        # Parse the output to extract working directory and frame paths
        output = result.stdout

        # Extract working directory from output
        work_dir = None
        for line in output.split('\n'):
            if 'working dir:' in line.lower():
                work_dir = line.split('working dir:')[-1].strip()
                break

        if not work_dir:
            return {
                "status": "error",
                "error": "Could not determine working directory from watch script",
                "debug": output[:500],
            }

        work_path = Path(work_dir)
        frames_dir = work_path / "frames"

        # Extract frame file paths
        frame_files = sorted(frames_dir.glob("frame_*.jpg")) if frames_dir.exists() else []

        # Read transcript if it exists
        transcript_file = work_path / "transcript.txt"
        transcript = ""
        if transcript_file.exists():
            transcript = transcript_file.read_text()

        return {
            "status": "success",
            "working_dir": work_dir,
            "frame_count": len(frame_files),
            "frames": [str(f) for f in frame_files],
            "transcript": transcript,
            "output": output,
        }

    except subprocess.TimeoutExpired:
        return {
            "status": "error",
            "error": "Video processing timed out (>5 minutes). Try a shorter video.",
        }
    except Exception as e:
        return {
            "status": "error",
            "error": str(e),
        }


@server.list_tools()
async def list_tools():
    """List available tools."""
    return [
        Tool(
            name="watch_video",
            description="Watch and analyze a video from URL. Returns frames and transcript.",
            inputSchema={
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "Video URL (YouTube, TikTok, Vimeo, etc.) or local file path",
                    },
                    "max_frames": {
                        "type": "integer",
                        "description": "Maximum number of frames to extract (default 100)",
                        "default": 100,
                    },
                },
                "required": ["url"],
            },
        )
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[ToolResult]:
    """Handle tool calls."""
    if name != "watch_video":
        return [ToolResult(content=[TextContent(text=f"Unknown tool: {name}")])]

    url = arguments.get("url", "").strip()
    max_frames = arguments.get("max_frames", 100)

    if not url:
        return [ToolResult(
            content=[TextContent(text="Error: URL is required")],
            isError=True,
        )]

    # Run watch
    result = run_watch(url, max_frames=max_frames)

    if result["status"] == "error":
        return [ToolResult(
            content=[TextContent(text=f"Error: {result['error']}")],
            isError=True,
        )]

    # Format success response
    response = f"""Video processed successfully.
Frames extracted: {result['frame_count']}
Working directory: {result['working_dir']}

Frames:
{json.dumps(result['frames'], indent=2)}

Transcript:
{result['transcript'] if result['transcript'] else '(No transcript available)'}
"""

    return [ToolResult(content=[TextContent(text=response)])]


def run_sse_server(host: str = "0.0.0.0", port: int = 8000):
    """Run the MCP server over HTTP+SSE."""
    import asyncio
    from starlette.applications import Starlette
    from starlette.routing import Route
    from starlette.responses import StreamingResponse
    import uvicorn

    # Create Starlette app
    app = Starlette()

    # SSE transport for MCP
    sse_transport = SseServerTransport("/mcp/messages")

    @app.route("/mcp/messages", methods=["GET"])
    async def mcp_get(request):
        async def generate():
            async for msg in sse_transport.aiter_json():
                yield f"data: {json.dumps(msg)}\n\n"
        return StreamingResponse(generate(), media_type="text/event-stream")

    @app.route("/mcp/messages", methods=["POST"])
    async def mcp_post(request):
        body = await request.json()
        await sse_transport.handle_message(body)
        return {"status": "ok"}

    @app.route("/health", methods=["GET"])
    async def health(request):
        return {"status": "healthy"}

    # Run Uvicorn
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    run_sse_server(port=port)

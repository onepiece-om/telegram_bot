"""Optional cloud delivery of owner MP4 files as independently playable parts."""

import asyncio
import shutil
import tempfile
from pathlib import Path
import imageio_ffmpeg

CLOUD_MAX = 450 * 1048576


class CannotSplit(Exception):
    pass


async def split(path, limit, inspect):
    if path.suffix.lower() != ".mp4":
        raise CannotSplit
    meta = await inspect(path)
    if not meta or not meta.get("duration"):
        raise CannotSplit
    duration = meta["duration"]
    size = path.stat().st_size
    # Use stream copy for small VMs. Long GOPs can prevent sufficiently small parts.
    seconds = min(duration * limit * 0.78 / size, duration * 0.6)
    tool = shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()
    for attempt in range(3):
        root = Path(tempfile.mkdtemp(dir=path.parent, prefix="parts-"))
        proc = await asyncio.create_subprocess_exec(
            tool,
            "-nostdin",
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-f",
            "mov",
            "-i",
            str(path),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-c",
            "copy",
            "-f",
            "segment",
            "-segment_time",
            str(max(0.1, round(seconds, 3))),
            "-reset_timestamps",
            "1",
            "-segment_start_number",
            "1",
            str(root / "part-%03d.mp4"),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(180):
                await proc.wait()
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        parts = sorted(root.glob("part-*.mp4"))
        if proc.returncode or len(parts) > 24:
            raise CannotSplit
        if len(parts) > 1 and all(0 < p.stat().st_size <= limit for p in parts):
            for part in parts:
                if not await inspect(part):
                    raise CannotSplit
            return parts
        shutil.rmtree(root)
        seconds *= 0.65
    raise CannotSplit

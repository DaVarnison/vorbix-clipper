"""Hardware video encoding with a CPU fallback.

Every encode in the app asks this module for its video-codec arguments. The first hardware encoder that works on
this machine is used: NVIDIA NVENC, AMD AMF, Intel Quick Sync (QSV), or Apple VideoToolbox on a Mac; otherwise
libx264 on the CPU. Set VORBIX_GPU_ENCODE=0 to force the CPU, or to nvenc / amf / qsv / vt to pick one.
"""
import functools
import os
import subprocess

# name -> (h264 encoder, hevc encoder, label)
ENCODERS = {
    "nvenc": ("h264_nvenc", "hevc_nvenc", "NVIDIA GPU (NVENC)"),
    "amf": ("h264_amf", "hevc_amf", "AMD GPU (AMF)"),
    "qsv": ("h264_qsv", "hevc_qsv", "Intel GPU (Quick Sync)"),
    "vt": ("h264_videotoolbox", "hevc_videotoolbox", "Mac media engine (VideoToolbox)"),
}


def _works(codec):
    """A real 0.1 s test encode: listing the encoder isn't enough, it needs the driver and the hardware."""
    extra = ["-q:v", "60"] if codec.endswith("videotoolbox") else []  # constant quality: Apple Silicon only
    try:
        r = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=320x240:d=0.1", "-pix_fmt", "yuv420p",
                            "-c:v", codec] + extra + ["-f", "null", "-"], capture_output=True, timeout=30)
        return r.returncode == 0
    except Exception:
        return False


@functools.lru_cache(None)
def encoder():
    """'nvenc', 'amf', 'qsv', or None (CPU)."""
    want = os.environ.get("VORBIX_GPU_ENCODE", "1").lower()
    if want in ("0", "off", "cpu", "false"):
        return None
    order = [want] if want in ENCODERS else list(ENCODERS)
    for name in order:
        if _works(ENCODERS[name][0]):
            return name
    return None


def nvenc():
    return encoder() == "nvenc"


def label():
    e = encoder()
    return ENCODERS[e][2] if e else None


def h264(crf, preset="veryfast"):
    """H.264 encoder args for a libx264-style quality level (lower crf = better)."""
    e = encoder()
    if e == "nvenc":
        # NVENC's cq scale runs a little coarser than x264's crf at the same visual quality
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", str(crf + 2), "-b:v", "0",
                "-spatial-aq", "1", "-profile:v", "high"]
    if e == "amf":
        q = crf + 2
        return ["-c:v", "h264_amf", "-quality", "quality", "-rc", "cqp", "-qp_i", str(q), "-qp_p", str(q + 2),
                "-qp_b", str(q + 4), "-profile:v", "high"]
    if e == "qsv":
        return ["-c:v", "h264_qsv", "-preset", "medium", "-global_quality", str(crf + 1), "-profile:v", "high"]
    if e == "vt":  # VideoToolbox quality runs 1-100, higher = better
        return ["-c:v", "h264_videotoolbox", "-q:v", str(max(40, min(85, 112 - 2 * crf))), "-profile:v", "high"]
    return ["-c:v", "libx264", "-preset", preset, "-crf", str(crf)]


def archive():
    """Encoder args for footage kept for later edits: HEVC on a GPU (about half the size of H.264 at the same
    quality); on the CPU, H.264 (x265 would take far too long on long videos)."""
    e = encoder()
    if e == "nvenc":
        return ["-c:v", "hevc_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", "26", "-b:v", "0",
                "-spatial-aq", "1", "-tag:v", "hvc1"]
    if e == "amf":
        return ["-c:v", "hevc_amf", "-quality", "quality", "-rc", "cqp", "-qp_i", "25", "-qp_p", "27",
                "-tag:v", "hvc1"]
    if e == "qsv":
        return ["-c:v", "hevc_qsv", "-preset", "medium", "-global_quality", "25", "-tag:v", "hvc1"]
    if e == "vt":
        return ["-c:v", "hevc_videotoolbox", "-q:v", "58", "-tag:v", "hvc1"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21"]


def decode_attempts(vf, height=None):
    """[(input args, video filter)] to try in order, ending with a plain CPU decode.
    vf is the CPU filter chain (e.g. "fps='min(30,source_fps)'"); height optionally scales to that height."""
    cpu_vf = ",".join(x for x in [vf, f"scale=-2:'min({height},ih)'" if height else "", "format=yuv420p"] if x)
    out = []
    if nvenc():  # whole chain on the GPU: decode, fps, scale and encode never leave video memory
        sc = f"scale_cuda=-2:'min({height},ih)':format=yuv420p" if height else "scale_cuda=format=yuv420p"
        out.append((["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"], ",".join(x for x in [vf, sc] if x)))
    elif encoder() == "vt":  # Mac: hardware decode, filters on the CPU
        out.append((["-hwaccel", "videotoolbox"], cpu_vf))
    elif encoder():  # AMD / Intel: hardware decode via Direct3D 11, filters on the CPU
        out.append((["-hwaccel", "d3d11va"], cpu_vf))
    out.append(([], cpu_vf))
    return out

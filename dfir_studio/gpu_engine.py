"""Adreno 710 GPU Compute Engine via Headless EGL 1.5 + OpenGL ES 3.2 Compute Shaders.

Uses /system/lib64/libEGL.so and /system/lib64/libGLESv3.so via ctypes so GLSL ES 3.10/3.20
compute shaders compile directly inside the Qualcomm Adreno driver with zero external tools.
"""

from __future__ import annotations

import ctypes
import math
import threading
import time
from typing import Any

import numpy as np


# EGL / GLES constants
EGL_OPENGL_ES_API = 0x30A0
EGL_SURFACE_TYPE = 0x3033
EGL_PBUFFER_BIT = 0x0001
EGL_RENDERABLE_TYPE = 0x3040
EGL_OPENGL_ES3_BIT = 0x0040
EGL_WIDTH = 0x3057
EGL_HEIGHT = 0x3056
EGL_CONTEXT_CLIENT_VERSION = 0x3098
EGL_NONE = 0x3038

GL_COMPUTE_SHADER = 0x91B9
GL_COMPILE_STATUS = 0x8B81
GL_LINK_STATUS = 0x8B82
GL_INFO_LOG_LENGTH = 0x8B84
GL_SHADER_STORAGE_BUFFER = 0x90D2
GL_SHADER_STORAGE_BARRIER_BIT = 0x2000
GL_STATIC_DRAW = 0x88E4
GL_DYNAMIC_READ = 0x88E9
GL_MAP_READ_BIT = 0x0001
GL_RENDERER = 0x1F01
GL_VERSION = 0x1F02
GL_SHADING_LANGUAGE_VERSION = 0x8B8C
GL_MAX_COMPUTE_SHARED_MEMORY_SIZE = 0x8262
GL_MAX_COMPUTE_WORK_GROUP_INVOCATIONS = 0x90EB


# GLSL ES 3.10 Compute Shader: 4 KB Block Shannon Entropy + Chi-Square + Zero/ASCII Stats
ENTROPY_BLOCK_SHADER = b"""#version 310 es
precision highp float;
layout(local_size_x = 256, local_size_y = 1, local_size_z = 1) in;

layout(std430, binding = 0) readonly buffer RawData {
    uint words[];
};

layout(std430, binding = 1) writeonly buffer BlockMetrics {
    vec4 metrics[]; // x=entropy, y=chi2, z=zero_ratio, w=printable_ratio
};

shared uint hist[256];
shared float s_ent[256];
shared float s_chi[256];
shared float s_prt[256];

void main() {
    uint lid = gl_LocalInvocationID.x;
    uint bid = gl_WorkGroupID.x;

    hist[lid] = 0u;
    barrier();

    // 4096 bytes = 1024 uint words per block -> 4 words per thread (256 threads)
    uint base = bid * 1024u + lid;
    for (uint i = 0u; i < 4u; ++i) {
        uint w = words[base + i * 256u];
        atomicAdd(hist[w & 0xFFu], 1u);
        atomicAdd(hist[(w >> 8u) & 0xFFu], 1u);
        atomicAdd(hist[(w >> 16u) & 0xFFu], 1u);
        atomicAdd(hist[(w >> 24u) & 0xFFu], 1u);
    }
    barrier();

    float c = float(hist[lid]);
    float p = c * (1.0 / 4096.0);
    s_ent[lid] = (c > 0.0) ? (-p * log2(p)) : 0.0;
    float diff = c - 16.0; // expected count per byte value in 4096 uniform bytes
    s_chi[lid] = (diff * diff) * (1.0 / 16.0);
    bool is_print = (lid >= 32u && lid <= 126u) || lid == 9u || lid == 10u || lid == 13u;
    s_prt[lid] = is_print ? c : 0.0;
    barrier();

    for (uint stride = 128u; stride > 0u; stride >>= 1u) {
        if (lid < stride) {
            s_ent[lid] += s_ent[lid + stride];
            s_chi[lid] += s_chi[lid + stride];
            s_prt[lid] += s_prt[lid + stride];
        }
        barrier();
    }

    if (lid == 0u) {
        metrics[bid] = vec4(
            s_ent[0],
            s_chi[0],
            float(hist[0]) * (1.0 / 4096.0),
            s_prt[0] * (1.0 / 4096.0)
        );
    }
}
"""


# GLSL ES 3.10 Compute Shader: Image Forensics (LSB Bit-Plane + 3x3 Noise Residual Heatmap)
IMAGE_FORENSICS_SHADER = b"""#version 310 es
precision highp float;
layout(local_size_x = 16, local_size_y = 16, local_size_z = 1) in;

layout(std430, binding = 0) readonly buffer ImgIn {
    uint pixels[]; // packed RGBA8
};

layout(std430, binding = 1) writeonly buffer LsbOut {
    uint lsb_px[]; // amplified LSB bit-plane RGBA8
};

layout(std430, binding = 2) writeonly buffer NoiseOut {
    uint noise_px[]; // false-color noise residual RGBA8
};

layout(std430, binding = 3) writeonly buffer ResidScalar {
    float resid[]; // scalar high-pass noise energy per pixel
};

uniform uint uWidth;
uniform uint uHeight;

vec3 unpack_rgb(uint px) {
    return vec3(
        float(px & 0xFFu),
        float((px >> 8u) & 0xFFu),
        float((px >> 16u) & 0xFFu)
    );
}

uint pack_rgba(uvec4 c) {
    return (c.r & 0xFFu) | ((c.g & 0xFFu) << 8u) | ((c.b & 0xFFu) << 16u) | ((c.a & 0xFFu) << 24u);
}

vec3 fetch_clamped(int x, int y) {
    uint cx = uint(clamp(x, 0, int(uWidth) - 1));
    uint cy = uint(clamp(y, 0, int(uHeight) - 1));
    return unpack_rgb(pixels[cy * uWidth + cx]);
}

vec3 inferno_ramp(float t) {
    t = clamp(t, 0.0, 1.0);
    // Crisp dark-navy -> magenta -> amber -> white forensic heatmap
    vec3 c0 = vec3(10.0, 12.0, 40.0);
    vec3 c1 = vec3(140.0, 25.0, 130.0);
    vec3 c2 = vec3(245.0, 130.0, 32.0);
    vec3 c3 = vec3(255.0, 248.0, 180.0);
    if (t < 0.33) return mix(c0, c1, t / 0.33);
    if (t < 0.66) return mix(c1, c2, (t - 0.33) / 0.33);
    return mix(c2, c3, (t - 0.66) / 0.34);
}

void main() {
    uint x = gl_GlobalInvocationID.x;
    uint y = gl_GlobalInvocationID.y;
    if (x >= uWidth || y >= uHeight) return;

    uint idx = y * uWidth + x;
    uint raw = pixels[idx];

    // 1) LSB bit-plane extraction (amplifies bit-0 of R/G/B to 0 or 255)
    uint lr = (raw & 1u) * 255u;
    uint lg = ((raw >> 8u) & 1u) * 255u;
    uint lb = ((raw >> 16u) & 1u) * 255u;
    lsb_px[idx] = pack_rgba(uvec4(lr, lg, lb, 255u));

    // 2) 3x3 high-pass Laplacian noise residual (reveals spliced regions / different noise floors)
    int ix = int(x);
    int iy = int(y);
    vec3 center = fetch_clamped(ix, iy);
    vec3 avg8 = (
        fetch_clamped(ix - 1, iy - 1) + fetch_clamped(ix, iy - 1) + fetch_clamped(ix + 1, iy - 1) +
        fetch_clamped(ix - 1, iy)                                 + fetch_clamped(ix + 1, iy) +
        fetch_clamped(ix - 1, iy + 1) + fetch_clamped(ix, iy + 1) + fetch_clamped(ix + 1, iy + 1)
    ) * (1.0 / 8.0);

    vec3 diff = abs(center - avg8);
    float energy = (diff.r + diff.g + diff.b) * (1.0 / 3.0);
    resid[idx] = energy;

    vec3 heat = inferno_ramp(energy / 18.0);
    noise_px[idx] = pack_rgba(uvec4(uvec3(heat), 255u));
}
"""


# GLSL ES 3.10 Compute Shader: Forensic Image Editor (Brightness/Contrast/Gamma + Edge Sharpen + Redaction Box)
IMAGE_EDIT_SHADER = b"""#version 310 es
precision highp float;
layout(local_size_x = 16, local_size_y = 16, local_size_z = 1) in;

layout(std430, binding = 0) readonly buffer ImgIn {
    uint pixels[];
};

layout(std430, binding = 1) writeonly buffer ImgOut {
    uint out_px[];
};

uniform uint uWidth;
uniform uint uHeight;
uniform float uBrightness; // -1.0 .. 1.0
uniform float uContrast;   // 0.2 .. 3.0
uniform float uGamma;      // 0.3 .. 3.0
uniform float uSharpen;    // 0.0 .. 2.0
uniform uint uRedactMode;  // 0=none, 1=blackout, 2=pixelate
uniform uvec4 uRedactBox;  // x, y, w, h

vec3 unpack_rgb(uint px) {
    return vec3(
        float(px & 0xFFu),
        float((px >> 8u) & 0xFFu),
        float((px >> 16u) & 0xFFu)
    ) * (1.0 / 255.0);
}

uint pack_rgba(uvec4 c) {
    return (c.r & 0xFFu) | ((c.g & 0xFFu) << 8u) | ((c.b & 0xFFu) << 16u) | ((c.a & 0xFFu) << 24u);
}

vec3 fetch_clamped(int x, int y) {
    uint cx = uint(clamp(x, 0, int(uWidth) - 1));
    uint cy = uint(clamp(y, 0, int(uHeight) - 1));
    return unpack_rgb(pixels[cy * uWidth + cx]);
}

void main() {
    uint x = gl_GlobalInvocationID.x;
    uint y = gl_GlobalInvocationID.y;
    if (x >= uWidth || y >= uHeight) return;

    uint idx = y * uWidth + x;
    bool in_box = (uRedactMode > 0u)
        && (x >= uRedactBox.x) && (x < uRedactBox.x + uRedactBox.z)
        && (y >= uRedactBox.y) && (y < uRedactBox.y + uRedactBox.w);

    if (in_box && uRedactMode == 1u) {
        out_px[idx] = pack_rgba(uvec4(0u, 0u, 0u, 255u));
        return;
    }

    vec3 rgb;
    if (in_box && uRedactMode == 2u) {
        // 12x12 block pixelation for PII redaction
        uint bx = (x / 12u) * 12u + 6u;
        uint by = (y / 12u) * 12u + 6u;
        rgb = fetch_clamped(int(bx), int(by));
    } else {
        int ix = int(x);
        int iy = int(y);
        rgb = fetch_clamped(ix, iy);
        if (uSharpen > 0.001) {
            vec3 lap = (
                fetch_clamped(ix - 1, iy) + fetch_clamped(ix + 1, iy) +
                fetch_clamped(ix, iy - 1) + fetch_clamped(ix, iy + 1)
            ) * 0.25;
            rgb = clamp(rgb + (rgb - lap) * uSharpen * 2.5, 0.0, 1.0);
        }
        rgb = clamp((rgb - 0.5) * uContrast + 0.5 + uBrightness, 0.0, 1.0);
        if (abs(uGamma - 1.0) > 0.001) {
            rgb = pow(max(rgb, vec3(0.0001)), vec3(1.0 / max(uGamma, 0.1)));
        }
    }

    uvec3 c = uvec3(clamp(rgb * 255.0 + 0.5, 0.0, 255.0));
    out_px[idx] = pack_rgba(uvec4(c, 255u));
}
"""


class AdrenoComputeEngine:
    """Thread-safe headless EGL + OpenGL ES 3.2 compute dispatcher for Qualcomm Adreno 710."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.available = False
        self.info: dict[str, Any] = {}
        self._egl: ctypes.CDLL | None = None
        self._gles: ctypes.CDLL | None = None
        self._dpy: ctypes.c_void_p | None = None
        self._surf: ctypes.c_void_p | None = None
        self._ctx: ctypes.c_void_p | None = None
        self._prog_entropy: int = 0
        self._prog_image: int = 0
        self._prog_image_edit: int = 0
        self._init_context()

    def _init_context(self) -> None:
        try:
            egl = ctypes.CDLL("/system/lib64/libEGL.so")
            gles = ctypes.CDLL("/system/lib64/libGLESv3.so")
        except OSError as exc:
            self.info = {"available": False, "error": str(exc)}
            return

        # Bind EGL signatures
        egl.eglGetDisplay.argtypes = [ctypes.c_void_p]
        egl.eglGetDisplay.restype = ctypes.c_void_p
        egl.eglInitialize.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
        egl.eglInitialize.restype = ctypes.c_uint32
        egl.eglBindAPI.argtypes = [ctypes.c_uint32]
        egl.eglBindAPI.restype = ctypes.c_uint32
        egl.eglChooseConfig.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_int, ctypes.POINTER(ctypes.c_int),
        ]
        egl.eglChooseConfig.restype = ctypes.c_uint32
        egl.eglCreatePbufferSurface.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
        egl.eglCreatePbufferSurface.restype = ctypes.c_void_p
        egl.eglCreateContext.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
        egl.eglCreateContext.restype = ctypes.c_void_p
        egl.eglMakeCurrent.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        egl.eglMakeCurrent.restype = ctypes.c_uint32

        # Bind GLES3 signatures
        gles.glGetString.argtypes = [ctypes.c_uint32]
        gles.glGetString.restype = ctypes.c_char_p
        gles.glGetIntegerv.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_int)]
        gles.glCreateShader.argtypes = [ctypes.c_uint32]
        gles.glCreateShader.restype = ctypes.c_uint32
        gles.glShaderSource.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.POINTER(ctypes.c_char_p), ctypes.c_void_p]
        gles.glCompileShader.argtypes = [ctypes.c_uint32]
        gles.glGetShaderiv.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_int)]
        gles.glGetShaderInfoLog.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.POINTER(ctypes.c_int), ctypes.c_char_p]
        gles.glCreateProgram.restype = ctypes.c_uint32
        gles.glAttachShader.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        gles.glLinkProgram.argtypes = [ctypes.c_uint32]
        gles.glGetProgramiv.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_int)]
        gles.glGetProgramInfoLog.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.POINTER(ctypes.c_int), ctypes.c_char_p]
        gles.glDeleteShader.argtypes = [ctypes.c_uint32]
        gles.glUseProgram.argtypes = [ctypes.c_uint32]
        gles.glGetUniformLocation.argtypes = [ctypes.c_uint32, ctypes.c_char_p]
        gles.glGetUniformLocation.restype = ctypes.c_int
        gles.glUniform1ui.argtypes = [ctypes.c_int, ctypes.c_uint32]
        gles.glUniform1f.argtypes = [ctypes.c_int, ctypes.c_float]
        gles.glUniform4ui.argtypes = [ctypes.c_int, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]
        gles.glGenBuffers.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_uint32)]
        gles.glDeleteBuffers.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_uint32)]
        gles.glBindBuffer.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        gles.glBufferData.argtypes = [ctypes.c_uint32, ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint32]
        gles.glBindBufferBase.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]
        gles.glDispatchCompute.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]
        gles.glMemoryBarrier.argtypes = [ctypes.c_uint32]
        gles.glFinish.argtypes = []
        gles.glMapBufferRange.argtypes = [ctypes.c_uint32, ctypes.c_ssize_t, ctypes.c_ssize_t, ctypes.c_uint32]
        gles.glMapBufferRange.restype = ctypes.c_void_p
        gles.glUnmapBuffer.argtypes = [ctypes.c_uint32]

        dpy = egl.eglGetDisplay(None)
        maj, minv = ctypes.c_int(), ctypes.c_int()
        if not egl.eglInitialize(dpy, ctypes.byref(maj), ctypes.byref(minv)):
            self.info = {"available": False, "error": "eglInitialize failed"}
            return

        egl.eglBindAPI(EGL_OPENGL_ES_API)
        cfg_attrs = (ctypes.c_int * 7)(
            EGL_SURFACE_TYPE, EGL_PBUFFER_BIT,
            EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT,
            EGL_NONE, 0, 0,
        )
        cfg = ctypes.c_void_p()
        ncfg = ctypes.c_int()
        egl.eglChooseConfig(dpy, cfg_attrs, ctypes.byref(cfg), 1, ctypes.byref(ncfg))
        pb_attrs = (ctypes.c_int * 5)(EGL_WIDTH, 16, EGL_HEIGHT, 16, EGL_NONE)
        surf = egl.eglCreatePbufferSurface(dpy, cfg, pb_attrs)
        ctx_attrs = (ctypes.c_int * 3)(EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE)
        ctx = egl.eglCreateContext(dpy, cfg, None, ctx_attrs)
        if not egl.eglMakeCurrent(dpy, surf, surf, ctx):
            self.info = {"available": False, "error": "eglMakeCurrent failed"}
            return

        self._egl = egl
        self._gles = gles
        self._dpy = dpy
        self._surf = surf
        self._ctx = ctx

        shmem = ctypes.c_int()
        inv = ctypes.c_int()
        gles.glGetIntegerv(GL_MAX_COMPUTE_SHARED_MEMORY_SIZE, ctypes.byref(shmem))
        gles.glGetIntegerv(GL_MAX_COMPUTE_WORK_GROUP_INVOCATIONS, ctypes.byref(inv))

        self._prog_entropy = self._compile_compute_program(ENTROPY_BLOCK_SHADER)
        self._prog_image = self._compile_compute_program(IMAGE_FORENSICS_SHADER)
        self._prog_image_edit = self._compile_compute_program(IMAGE_EDIT_SHADER)

        self.available = True
        self.info = {
            "available": True,
            "backend": "Headless EGL 1.5 + OpenGL ES 3.2 Compute",
            "renderer": (gles.glGetString(GL_RENDERER) or b"unknown").decode("utf-8", "replace"),
            "gl_version": (gles.glGetString(GL_VERSION) or b"unknown").decode("utf-8", "replace"),
            "glsl_version": (gles.glGetString(GL_SHADING_LANGUAGE_VERSION) or b"unknown").decode("utf-8", "replace"),
            "max_shared_mem_bytes": shmem.value,
            "max_workgroup_invocations": inv.value,
        }
        # Release context from init thread so worker threads can bind it on demand
        egl.eglMakeCurrent(dpy, None, None, None)

    def _compile_compute_program(self, source: bytes) -> int:
        assert self._gles is not None
        gles = self._gles
        sh = gles.glCreateShader(GL_COMPUTE_SHADER)
        c_src = ctypes.c_char_p(source)
        gles.glShaderSource(sh, 1, ctypes.byref(c_src), None)
        gles.glCompileShader(sh)

        status = ctypes.c_int()
        gles.glGetShaderiv(sh, GL_COMPILE_STATUS, ctypes.byref(status))
        if status.value != 1:
            log = ctypes.create_string_buffer(4096)
            gles.glGetShaderInfoLog(sh, 4096, None, log)
            raise RuntimeError(f"GLSL compute compile failed: {log.value.decode('utf-8', 'replace')}")

        prog = gles.glCreateProgram()
        gles.glAttachShader(prog, sh)
        gles.glLinkProgram(prog)
        gles.glGetProgramiv(prog, GL_LINK_STATUS, ctypes.byref(status))
        gles.glDeleteShader(sh)
        if status.value != 1:
            log = ctypes.create_string_buffer(4096)
            gles.glGetProgramInfoLog(prog, 4096, None, log)
            raise RuntimeError(f"GLSL program link failed: {log.value.decode('utf-8', 'replace')}")
        return int(prog)

    def _bind(self) -> None:
        assert self._egl is not None
        if not self._egl.eglMakeCurrent(self._dpy, self._surf, self._surf, self._ctx):
            raise RuntimeError("Failed to bind EGL context on current thread")

    def _unbind(self) -> None:
        assert self._egl is not None
        self._egl.eglMakeCurrent(self._dpy, None, None, None)

    def compute_block_entropy(self, data: bytes | bytearray | memoryview, block_size: int = 4096) -> dict[str, Any]:
        """Compute per-4KB-block Shannon entropy, chi-square, zero & printable ratios on Adreno 710 GPU."""
        if block_size != 4096:
            raise ValueError("Adreno GPU entropy kernel is tuned for 4096-byte blocks.")

        raw_len = len(data)
        if raw_len == 0:
            return {"backend": "empty", "block_size": 4096, "num_blocks": 0, "metrics": np.zeros((0, 4), dtype=np.float32), "elapsed_ms": 0.0, "throughput_mb_s": 0.0}

        n_blocks = math.ceil(raw_len / 4096)
        padded_len = n_blocks * 4096
        arr = np.zeros(padded_len, dtype=np.uint8)
        arr[:raw_len] = np.frombuffer(data, dtype=np.uint8)

        if not self.available:
            return self._compute_block_entropy_cpu(arr, raw_len)

        t0 = time.perf_counter()
        with self._lock:
            self._bind()
            try:
                assert self._gles is not None
                gles = self._gles
                gles.glUseProgram(self._prog_entropy)

                # Dispatch in chunks of up to 32768 blocks (128 MB) to stay well within workgroup count limits
                out_metrics = np.empty((n_blocks, 4), dtype=np.float32)
                bufs = (ctypes.c_uint32 * 2)()
                gles.glGenBuffers(2, bufs)
                try:
                    chunk_blocks = 32768
                    for start_b in range(0, n_blocks, chunk_blocks):
                        cnt = min(chunk_blocks, n_blocks - start_b)
                        sub = np.ascontiguousarray(arr[start_b * 4096 : (start_b + cnt) * 4096])

                        gles.glBindBuffer(GL_SHADER_STORAGE_BUFFER, bufs[0])
                        gles.glBufferData(GL_SHADER_STORAGE_BUFFER, sub.nbytes, sub.ctypes.data, GL_STATIC_DRAW)
                        gles.glBindBufferBase(GL_SHADER_STORAGE_BUFFER, 0, bufs[0])

                        out_bytes = cnt * 16
                        gles.glBindBuffer(GL_SHADER_STORAGE_BUFFER, bufs[1])
                        gles.glBufferData(GL_SHADER_STORAGE_BUFFER, out_bytes, None, GL_DYNAMIC_READ)
                        gles.glBindBufferBase(GL_SHADER_STORAGE_BUFFER, 1, bufs[1])

                        gles.glDispatchCompute(cnt, 1, 1)
                        gles.glMemoryBarrier(GL_SHADER_STORAGE_BARRIER_BIT)
                        gles.glFinish()

                        ptr = gles.glMapBufferRange(GL_SHADER_STORAGE_BUFFER, 0, out_bytes, GL_MAP_READ_BIT)
                        if not ptr:
                            raise RuntimeError("glMapBufferRange returned NULL")
                        chunk_out = np.frombuffer(
                            (ctypes.c_float * (cnt * 4)).from_address(ptr), dtype=np.float32
                        ).reshape(cnt, 4)
                        out_metrics[start_b : start_b + cnt] = chunk_out
                        gles.glUnmapBuffer(GL_SHADER_STORAGE_BUFFER)
                finally:
                    gles.glDeleteBuffers(2, bufs)
            finally:
                self._unbind()

        elapsed = time.perf_counter() - t0
        mb_s = (raw_len / (1024 * 1024)) / max(elapsed, 1e-9)
        return {
            "backend": f"GPU: {self.info.get('renderer', 'Adreno 710')} (GLES 3.2 Compute)",
            "block_size": 4096,
            "raw_bytes": raw_len,
            "num_blocks": n_blocks,
            "metrics": out_metrics,
            "elapsed_ms": round(elapsed * 1000.0, 2),
            "throughput_mb_s": round(mb_s, 1),
        }

    @staticmethod
    def _compute_block_entropy_cpu(arr: np.ndarray, raw_len: int) -> dict[str, Any]:
        """Reference CPU NumPy block entropy (also used for GPU vs CPU verification/benchmarks)."""
        t0 = time.perf_counter()
        n_blocks = len(arr) // 4096
        blocks = arr.reshape(n_blocks, 4096)
        out = np.empty((n_blocks, 4), dtype=np.float32)
        printable_mask = np.zeros(256, dtype=np.bool_)
        printable_mask[32:127] = True
        printable_mask[[9, 10, 13]] = True

        for i in range(n_blocks):
            hist = np.bincount(blocks[i], minlength=256).astype(np.float64)
            nz = hist[hist > 0]
            p = nz / 4096.0
            ent = float(-np.sum(p * np.log2(p)))
            chi2 = float(np.sum(((hist - 16.0) ** 2) / 16.0))
            zratio = float(hist[0] / 4096.0)
            pratio = float(hist[printable_mask].sum() / 4096.0)
            out[i] = (ent, chi2, zratio, pratio)

        elapsed = time.perf_counter() - t0
        mb_s = (raw_len / (1024 * 1024)) / max(elapsed, 1e-9)
        return {
            "backend": "CPU: ARMv8 NumPy",
            "block_size": 4096,
            "raw_bytes": raw_len,
            "num_blocks": n_blocks,
            "metrics": out,
            "elapsed_ms": round(elapsed * 1000.0, 2),
            "throughput_mb_s": round(mb_s, 1),
        }

    def run_image_forensics_kernel(self, rgba: np.ndarray) -> dict[str, Any]:
        """Run LSB bit-plane extraction and 3x3 high-pass noise residual heatmap on Adreno 710 GPU.

        Args:
            rgba: contiguous (H, W, 4) uint8 numpy array.
        """
        if rgba.ndim != 3 or rgba.shape[2] != 4 or rgba.dtype != np.uint8:
            raise ValueError("Expected (H, W, 4) uint8 RGBA array")
        h, w, _ = rgba.shape
        n_px = h * w
        packed_in = np.ascontiguousarray(rgba).view(np.uint32).reshape(n_px)

        if not self.available:
            return self._run_image_forensics_cpu(rgba)

        t0 = time.perf_counter()
        with self._lock:
            self._bind()
            try:
                assert self._gles is not None
                gles = self._gles
                gles.glUseProgram(self._prog_image)
                gles.glUniform1ui(gles.glGetUniformLocation(self._prog_image, b"uWidth"), w)
                gles.glUniform1ui(gles.glGetUniformLocation(self._prog_image, b"uHeight"), h)

                bufs = (ctypes.c_uint32 * 4)()
                gles.glGenBuffers(4, bufs)
                try:
                    # Input RGBA
                    gles.glBindBuffer(GL_SHADER_STORAGE_BUFFER, bufs[0])
                    gles.glBufferData(GL_SHADER_STORAGE_BUFFER, packed_in.nbytes, packed_in.ctypes.data, GL_STATIC_DRAW)
                    gles.glBindBufferBase(GL_SHADER_STORAGE_BUFFER, 0, bufs[0])

                    # Outputs: LSB RGBA, Noise Heatmap RGBA, Scalar Residual float
                    for bi in (1, 2, 3):
                        gles.glBindBuffer(GL_SHADER_STORAGE_BUFFER, bufs[bi])
                        gles.glBufferData(GL_SHADER_STORAGE_BUFFER, n_px * 4, None, GL_DYNAMIC_READ)
                        gles.glBindBufferBase(GL_SHADER_STORAGE_BUFFER, bi, bufs[bi])

                    gx = (w + 15) // 16
                    gy = (h + 15) // 16
                    gles.glDispatchCompute(gx, gy, 1)
                    gles.glMemoryBarrier(GL_SHADER_STORAGE_BARRIER_BIT)
                    gles.glFinish()

                    # Read back LSB image
                    gles.glBindBuffer(GL_SHADER_STORAGE_BUFFER, bufs[1])
                    p1 = gles.glMapBufferRange(GL_SHADER_STORAGE_BUFFER, 0, n_px * 4, GL_MAP_READ_BIT)
                    lsb_rgba = np.frombuffer((ctypes.c_uint8 * (n_px * 4)).from_address(p1), dtype=np.uint8).reshape(h, w, 4).copy()
                    gles.glUnmapBuffer(GL_SHADER_STORAGE_BUFFER)

                    # Read back Noise Heatmap image
                    gles.glBindBuffer(GL_SHADER_STORAGE_BUFFER, bufs[2])
                    p2 = gles.glMapBufferRange(GL_SHADER_STORAGE_BUFFER, 0, n_px * 4, GL_MAP_READ_BIT)
                    noise_rgba = np.frombuffer((ctypes.c_uint8 * (n_px * 4)).from_address(p2), dtype=np.uint8).reshape(h, w, 4).copy()
                    gles.glUnmapBuffer(GL_SHADER_STORAGE_BUFFER)

                    # Read back scalar residual map
                    gles.glBindBuffer(GL_SHADER_STORAGE_BUFFER, bufs[3])
                    p3 = gles.glMapBufferRange(GL_SHADER_STORAGE_BUFFER, 0, n_px * 4, GL_MAP_READ_BIT)
                    resid = np.frombuffer((ctypes.c_float * n_px).from_address(p3), dtype=np.float32).reshape(h, w).copy()
                    gles.glUnmapBuffer(GL_SHADER_STORAGE_BUFFER)
                finally:
                    gles.glDeleteBuffers(4, bufs)
            finally:
                self._unbind()

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "backend": f"GPU: {self.info.get('renderer', 'Adreno 710')} (GLES 3.2 Compute)",
            "elapsed_ms": elapsed_ms,
            "lsb_rgba": lsb_rgba,
            "noise_rgba": noise_rgba,
            "residual_map": resid,
        }

    @staticmethod
    def _run_image_forensics_cpu(rgba: np.ndarray) -> dict[str, Any]:
        t0 = time.perf_counter()
        lsb_rgba = np.empty_like(rgba)
        lsb_rgba[:, :, :3] = (rgba[:, :, :3] & 1) * 255
        lsb_rgba[:, :, 3] = 255

        rgb = rgba[:, :, :3].astype(np.float32)
        padded = np.pad(rgb, ((1, 1), (1, 1), (0, 0)), mode="edge")
        avg8 = (
            padded[:-2, :-2] + padded[:-2, 1:-1] + padded[:-2, 2:]
            + padded[1:-1, :-2] + padded[1:-1, 2:]
            + padded[2:, :-2] + padded[2:, 1:-1] + padded[2:, 2:]
        ) / 8.0
        resid = np.mean(np.abs(rgb - avg8), axis=2).astype(np.float32)
        norm = np.clip(resid / 18.0, 0.0, 1.0)
        noise_rgba = np.zeros_like(rgba)
        noise_rgba[:, :, 0] = (norm * 255).astype(np.uint8)
        noise_rgba[:, :, 1] = (np.clip(norm * 1.5 - 0.3, 0, 1) * 240).astype(np.uint8)
        noise_rgba[:, :, 2] = ((1.0 - norm) * 120).astype(np.uint8)
        noise_rgba[:, :, 3] = 255
        return {
            "backend": "CPU: ARMv8 NumPy",
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "lsb_rgba": lsb_rgba,
            "noise_rgba": noise_rgba,
            "residual_map": resid,
        }

    def run_image_edit_kernel(
        self,
        rgba: np.ndarray,
        brightness: float = 0.0,
        contrast: float = 1.0,
        gamma: float = 1.0,
        sharpen: float = 0.0,
        redact_mode: int = 0,
        redact_box: tuple[int, int, int, int] = (0, 0, 0, 0),
    ) -> dict[str, Any]:
        """Run non-destructive forensic enhancement & region redaction on Adreno 710 GPU."""
        if rgba.ndim != 3 or rgba.shape[2] != 4 or rgba.dtype != np.uint8:
            raise ValueError("Expected (H, W, 4) uint8 RGBA array")
        h, w, _ = rgba.shape
        n_px = h * w
        packed_in = np.ascontiguousarray(rgba).view(np.uint32).reshape(n_px)

        if not self.available:
            return self._run_image_edit_cpu(rgba, brightness, contrast, gamma, sharpen, redact_mode, redact_box)

        t0 = time.perf_counter()
        with self._lock:
            self._bind()
            try:
                assert self._gles is not None
                gles = self._gles
                prog = self._prog_image_edit
                gles.glUseProgram(prog)
                gles.glUniform1ui(gles.glGetUniformLocation(prog, b"uWidth"), w)
                gles.glUniform1ui(gles.glGetUniformLocation(prog, b"uHeight"), h)
                gles.glUniform1f(gles.glGetUniformLocation(prog, b"uBrightness"), float(brightness))
                gles.glUniform1f(gles.glGetUniformLocation(prog, b"uContrast"), float(contrast))
                gles.glUniform1f(gles.glGetUniformLocation(prog, b"uGamma"), float(gamma))
                gles.glUniform1f(gles.glGetUniformLocation(prog, b"uSharpen"), float(sharpen))
                gles.glUniform1ui(gles.glGetUniformLocation(prog, b"uRedactMode"), int(redact_mode))
                rx, ry, rw, rh = [max(0, int(v)) for v in redact_box]
                gles.glUniform4ui(gles.glGetUniformLocation(prog, b"uRedactBox"), rx, ry, rw, rh)

                bufs = (ctypes.c_uint32 * 2)()
                gles.glGenBuffers(2, bufs)
                try:
                    gles.glBindBuffer(GL_SHADER_STORAGE_BUFFER, bufs[0])
                    gles.glBufferData(GL_SHADER_STORAGE_BUFFER, packed_in.nbytes, packed_in.ctypes.data, GL_STATIC_DRAW)
                    gles.glBindBufferBase(GL_SHADER_STORAGE_BUFFER, 0, bufs[0])

                    gles.glBindBuffer(GL_SHADER_STORAGE_BUFFER, bufs[1])
                    gles.glBufferData(GL_SHADER_STORAGE_BUFFER, n_px * 4, None, GL_DYNAMIC_READ)
                    gles.glBindBufferBase(GL_SHADER_STORAGE_BUFFER, 1, bufs[1])

                    gles.glDispatchCompute((w + 15) // 16, (h + 15) // 16, 1)
                    gles.glMemoryBarrier(GL_SHADER_STORAGE_BARRIER_BIT)
                    gles.glFinish()

                    ptr = gles.glMapBufferRange(GL_SHADER_STORAGE_BUFFER, 0, n_px * 4, GL_MAP_READ_BIT)
                    edited = np.frombuffer((ctypes.c_uint8 * (n_px * 4)).from_address(ptr), dtype=np.uint8).reshape(h, w, 4).copy()
                    gles.glUnmapBuffer(GL_SHADER_STORAGE_BUFFER)
                finally:
                    gles.glDeleteBuffers(2, bufs)
            finally:
                self._unbind()

        return {
            "backend": f"GPU: {self.info.get('renderer', 'Adreno 710')} (GLES 3.2 Edit Shader)",
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "edited_rgba": edited,
        }

    @staticmethod
    def _run_image_edit_cpu(
        rgba: np.ndarray,
        brightness: float,
        contrast: float,
        gamma: float,
        sharpen: float,
        redact_mode: int,
        redact_box: tuple[int, int, int, int],
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        rgb = rgba[:, :, :3].astype(np.float32) / 255.0
        rgb = np.clip((rgb - 0.5) * contrast + 0.5 + brightness, 0.0, 1.0)
        if abs(gamma - 1.0) > 1e-3:
            rgb = np.power(np.maximum(rgb, 1e-4), 1.0 / max(gamma, 0.1))
        out = np.empty_like(rgba)
        out[:, :, :3] = np.clip(rgb * 255.0 + 0.5, 0, 255).astype(np.uint8)
        out[:, :, 3] = 255
        rx, ry, rw, rh = [max(0, int(v)) for v in redact_box]
        if redact_mode == 1 and rw > 0 and rh > 0:
            out[ry : ry + rh, rx : rx + rw, :3] = 0
        elif redact_mode == 2 and rw > 0 and rh > 0:
            sub = out[ry : ry + rh, rx : rx + rw, :3]
            for yy in range(0, sub.shape[0], 12):
                for xx in range(0, sub.shape[1], 12):
                    sub[yy : yy + 12, xx : xx + 12] = sub[yy, xx]
        return {
            "backend": "CPU: ARMv8 NumPy",
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "edited_rgba": out,
        }


# Singleton engine instance shared across CLI & FastAPI server
_ENGINE: AdrenoComputeEngine | None = None
_ENGINE_LOCK = threading.Lock()


def get_gpu_engine() -> AdrenoComputeEngine:
    global _ENGINE
    if _ENGINE is None:
        with _ENGINE_LOCK:
            if _ENGINE is None:
                _ENGINE = AdrenoComputeEngine()
    return _ENGINE

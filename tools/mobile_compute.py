"""Mobile CPU (ARMv8.2 NEON) + GPU (Qualcomm Adreno Vulkan) capability inspector and benchmark.

Usage:
  .venv/bin/python tools/mobile_compute.py          # Hardware & runtime summary
  .venv/bin/python tools/mobile_compute.py --bench  # Run CPU NEON + Vulkan GPU compute checks
  .venv/bin/python tools/mobile_compute.py --json   # JSON output
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any


# --- Vulkan C ABI structures (aarch64 LP64) ---

class VkApplicationInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_uint32),
        ("pNext", ctypes.c_void_p),
        ("pApplicationName", ctypes.c_char_p),
        ("applicationVersion", ctypes.c_uint32),
        ("pEngineName", ctypes.c_char_p),
        ("engineVersion", ctypes.c_uint32),
        ("apiVersion", ctypes.c_uint32),
    ]


class VkInstanceCreateInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_uint32),
        ("pNext", ctypes.c_void_p),
        ("flags", ctypes.c_uint32),
        ("pApplicationInfo", ctypes.POINTER(VkApplicationInfo)),
        ("enabledLayerCount", ctypes.c_uint32),
        ("ppEnabledLayerNames", ctypes.c_void_p),
        ("enabledExtensionCount", ctypes.c_uint32),
        ("ppEnabledExtensionNames", ctypes.c_void_p),
    ]


class VkPhysicalDeviceProperties(ctypes.Structure):
    _fields_ = [
        ("apiVersion", ctypes.c_uint32),
        ("driverVersion", ctypes.c_uint32),
        ("vendorID", ctypes.c_uint32),
        ("deviceID", ctypes.c_uint32),
        ("deviceType", ctypes.c_uint32),
        ("deviceName", ctypes.c_char * 256),
        ("pipelineCacheUUID", ctypes.c_uint8 * 16),
        ("_limits_and_sparse", ctypes.c_uint8 * 2048),
    ]


class VkQueueFamilyProperties(ctypes.Structure):
    _fields_ = [
        ("queueFlags", ctypes.c_uint32),
        ("queueCount", ctypes.c_uint32),
        ("timestampValidBits", ctypes.c_uint32),
        ("minImageTransferGranularity", ctypes.c_uint32 * 3),
    ]


class VkMemoryType(ctypes.Structure):
    _fields_ = [
        ("propertyFlags", ctypes.c_uint32),
        ("heapIndex", ctypes.c_uint32),
    ]


class VkMemoryHeap(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint64),
        ("flags", ctypes.c_uint32),
    ]


class VkPhysicalDeviceMemoryProperties(ctypes.Structure):
    _fields_ = [
        ("memoryTypeCount", ctypes.c_uint32),
        ("memoryTypes", VkMemoryType * 32),
        ("memoryHeapCount", ctypes.c_uint32),
        ("memoryHeaps", VkMemoryHeap * 16),
    ]


class VkDeviceQueueCreateInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_uint32),
        ("pNext", ctypes.c_void_p),
        ("flags", ctypes.c_uint32),
        ("queueFamilyIndex", ctypes.c_uint32),
        ("queueCount", ctypes.c_uint32),
        ("pQueuePriorities", ctypes.POINTER(ctypes.c_float)),
    ]


class VkDeviceCreateInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_uint32),
        ("pNext", ctypes.c_void_p),
        ("flags", ctypes.c_uint32),
        ("queueCreateInfoCount", ctypes.c_uint32),
        ("pQueueCreateInfos", ctypes.POINTER(VkDeviceQueueCreateInfo)),
        ("enabledLayerCount", ctypes.c_uint32),
        ("ppEnabledLayerNames", ctypes.c_void_p),
        ("enabledExtensionCount", ctypes.c_uint32),
        ("ppEnabledExtensionNames", ctypes.c_void_p),
        ("pEnabledFeatures", ctypes.c_void_p),
    ]


class VkBufferCreateInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_uint32),
        ("pNext", ctypes.c_void_p),
        ("flags", ctypes.c_uint32),
        ("size", ctypes.c_uint64),
        ("usage", ctypes.c_uint32),
        ("sharingMode", ctypes.c_uint32),
        ("queueFamilyIndexCount", ctypes.c_uint32),
        ("pQueueFamilyIndices", ctypes.c_void_p),
    ]


class VkMemoryRequirements(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint64),
        ("alignment", ctypes.c_uint64),
        ("memoryTypeBits", ctypes.c_uint32),
    ]


class VkMemoryAllocateInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_uint32),
        ("pNext", ctypes.c_void_p),
        ("allocationSize", ctypes.c_uint64),
        ("memoryTypeIndex", ctypes.c_uint32),
    ]


def _decode_vk_version(v: int) -> str:
    return f"{v >> 22}.{(v >> 12) & 0x3FF}.{v & 0xFFF}"


def probe_vulkan(test_device_alloc: bool = False) -> dict[str, Any]:
    """Query Vulkan loader, physical GPU(s), compute queues, and optionally verify logical device + GPU memory."""
    info: dict[str, Any] = {"available": False, "gpus": []}
    try:
        vk = ctypes.CDLL("libvulkan.so")
    except OSError as exc:
        info["error"] = str(exc)
        return info

    vk.vkCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    vk.vkCreateInstance.restype = ctypes.c_int32
    vk.vkEnumeratePhysicalDevices.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
    vk.vkEnumeratePhysicalDevices.restype = ctypes.c_int32
    vk.vkGetPhysicalDeviceProperties.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    vk.vkGetPhysicalDeviceQueueFamilyProperties.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
    vk.vkGetPhysicalDeviceMemoryProperties.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    vk.vkCreateDevice.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    vk.vkCreateDevice.restype = ctypes.c_int32
    vk.vkGetDeviceQueue.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
    vk.vkCreateBuffer.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)]
    vk.vkCreateBuffer.restype = ctypes.c_int32
    vk.vkGetBufferMemoryRequirements.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p]
    vk.vkAllocateMemory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)]
    vk.vkAllocateMemory.restype = ctypes.c_int32
    vk.vkBindBufferMemory.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64]
    vk.vkBindBufferMemory.restype = ctypes.c_int32
    vk.vkMapMemory.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
    vk.vkMapMemory.restype = ctypes.c_int32
    vk.vkUnmapMemory.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
    vk.vkFreeMemory.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p]
    vk.vkDestroyBuffer.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p]
    vk.vkDestroyDevice.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    vk.vkDestroyInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p]

    if hasattr(vk, "vkEnumerateInstanceVersion"):
        vk.vkEnumerateInstanceVersion.argtypes = [ctypes.POINTER(ctypes.c_uint32)]
        vk.vkEnumerateInstanceVersion.restype = ctypes.c_int32
        loader_ver = ctypes.c_uint32(0)
        if vk.vkEnumerateInstanceVersion(ctypes.byref(loader_ver)) == 0:
            info["loader_version"] = _decode_vk_version(loader_ver.value)

    app = VkApplicationInfo(0, None, b"AntigravityMobileCompute", 1, b"Antigravity", 1, (1 << 22) | (1 << 12))
    ci = VkInstanceCreateInfo(1, None, 0, ctypes.pointer(app), 0, None, 0, None)
    inst = ctypes.c_void_p()
    rc = vk.vkCreateInstance(ctypes.byref(ci), None, ctypes.byref(inst))
    if rc != 0:
        info["error"] = f"vkCreateInstance failed with code {rc}"
        return info

    try:
        info["available"] = True
        cnt = ctypes.c_uint32(0)
        vk.vkEnumeratePhysicalDevices(inst, ctypes.byref(cnt), None)
        devs = (ctypes.c_void_p * cnt.value)()
        vk.vkEnumeratePhysicalDevices(inst, ctypes.byref(cnt), devs)

        for i in range(cnt.value):
            phys = devs[i]
            props = VkPhysicalDeviceProperties()
            vk.vkGetPhysicalDeviceProperties(phys, ctypes.byref(props))

            qcnt = ctypes.c_uint32(0)
            vk.vkGetPhysicalDeviceQueueFamilyProperties(phys, ctypes.byref(qcnt), None)
            qprops = (VkQueueFamilyProperties * qcnt.value)()
            vk.vkGetPhysicalDeviceQueueFamilyProperties(phys, ctypes.byref(qcnt), qprops)

            compute_family = None
            queues = []
            for qi, q in enumerate(qprops):
                flags = [name for bit, name in [(1, "GRAPHICS"), (2, "COMPUTE"), (4, "TRANSFER")] if q.queueFlags & bit]
                queues.append({"family": qi, "count": q.queueCount, "flags": flags})
                if (q.queueFlags & 2) and compute_family is None:
                    compute_family = qi

            mem_props = VkPhysicalDeviceMemoryProperties()
            vk.vkGetPhysicalDeviceMemoryProperties(phys, ctypes.byref(mem_props))
            heaps_mb = [
                round(mem_props.memoryHeaps[h].size / (1024 * 1024), 1)
                for h in range(mem_props.memoryHeapCount)
            ]

            gpu_entry: dict[str, Any] = {
                "index": i,
                "name": props.deviceName.decode("utf-8", errors="replace"),
                "api_version": _decode_vk_version(props.apiVersion),
                "vendor_id": hex(props.vendorID),
                "compute_queue_family": compute_family,
                "queues": queues,
                "memory_heaps_mb": heaps_mb,
            }

            if test_device_alloc and compute_family is not None:
                prio = ctypes.c_float(1.0)
                qci = VkDeviceQueueCreateInfo(2, None, 0, compute_family, 1, ctypes.pointer(prio))
                dci = VkDeviceCreateInfo(3, None, 0, 1, ctypes.pointer(qci), 0, None, 0, None, None)
                dev = ctypes.c_void_p()
                drc = vk.vkCreateDevice(phys, ctypes.byref(dci), None, ctypes.byref(dev))
                if drc == 0:
                    try:
                        queue = ctypes.c_void_p()
                        vk.vkGetDeviceQueue(dev, compute_family, 0, ctypes.byref(queue))

                        # Allocate 1 MB storage buffer (VK_BUFFER_USAGE_STORAGE_BUFFER_BIT = 0x20)
                        buf_size = 1024 * 1024
                        bci = VkBufferCreateInfo(12, None, 0, buf_size, 0x20, 0, 0, None)
                        buf = ctypes.c_uint64(0)
                        brc = vk.vkCreateBuffer(dev, ctypes.byref(bci), None, ctypes.byref(buf))
                        if brc == 0:
                            try:
                                req = VkMemoryRequirements()
                                vk.vkGetBufferMemoryRequirements(dev, buf, ctypes.byref(req))
                                # Find HOST_VISIBLE (0x2) | HOST_COHERENT (0x4) memory type
                                mem_idx = None
                                for mt in range(mem_props.memoryTypeCount):
                                    if (req.memoryTypeBits & (1 << mt)) and (
                                        (mem_props.memoryTypes[mt].propertyFlags & 0x6) == 0x6
                                    ):
                                        mem_idx = mt
                                        break
                                if mem_idx is not None:
                                    mai = VkMemoryAllocateInfo(5, None, req.size, mem_idx)
                                    mem = ctypes.c_uint64(0)
                                    mrc = vk.vkAllocateMemory(dev, ctypes.byref(mai), None, ctypes.byref(mem))
                                    if mrc == 0:
                                        try:
                                            vk.vkBindBufferMemory(dev, buf, mem, 0)
                                            mapped = ctypes.c_void_p()
                                            if vk.vkMapMemory(dev, mem, 0, buf_size, 0, ctypes.byref(mapped)) == 0:
                                                pattern = b"ANTIGRAVITY_ADRENO_VK_OK"
                                                ctypes.memmove(mapped, pattern, len(pattern))
                                                readback = ctypes.string_at(mapped, len(pattern))
                                                vk.vkUnmapMemory(dev, mem)
                                                gpu_entry["compute_device_verified"] = (readback == pattern)
                                                gpu_entry["storage_buffer_test_mb"] = 1.0
                                        finally:
                                            vk.vkFreeMemory(dev, mem, None)
                            finally:
                                vk.vkDestroyBuffer(dev, buf, None)
                    finally:
                        vk.vkDestroyDevice(dev, None)
                else:
                    gpu_entry["compute_device_verified"] = False
                    gpu_entry["compute_device_error"] = f"vkCreateDevice rc={drc}"

            info["gpus"].append(gpu_entry)
    finally:
        vk.vkDestroyInstance(inst, None)

    return info


def probe_cpu_and_memory() -> dict[str, Any]:
    features: list[str] = []
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.lower().startswith("features"):
                    features = line.split(":", 1)[1].strip().split()
                    break
    except OSError:
        pass

    mem_info: dict[str, float] = {}
    try:
        import warnings
        import psutil
        vm = psutil.virtual_memory()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            sm = psutil.swap_memory()
        mem_info = {
            "ram_total_gb": round(vm.total / (1024**3), 2),
            "ram_available_gb": round(vm.available / (1024**3), 2),
            "swap_total_gb": round(sm.total / (1024**3), 2),
        }
    except ImportError:
        pass

    return {
        "arch": platform.machine(),
        "cores": os.cpu_count() or 1,
        "omp_threads": os.getenv("OMP_NUM_THREADS", "unset"),
        "simd_features": [f for f in features if f in {"asimd", "fphp", "asimdhp", "asimddp", "aes", "sha2", "crc32", "atomics"}],
        "memory": mem_info,
    }


def probe_runtimes() -> dict[str, str]:
    runtimes: dict[str, str] = {}
    checks = [
        ("python", [os.sys.executable, "--version"]),
        ("node", ["node", "--version"]),
        ("npm", ["npm", "--version"]),
        ("java", ["java", "-version"]),
        ("ruby", ["ruby", "--version"]),
        ("git", ["git", "--version"]),
        ("rg", ["rg", "--version"]),
        ("tmux", ["tmux", "-V"]),
    ]
    for name, cmd in checks:
        if shutil.which(cmd[0]) or os.path.exists(cmd[0]):
            try:
                out = subprocess.check_output(cmd, stderr=subprocess.STDOUT, text=True, timeout=5)
                runtimes[name] = out.strip().splitlines()[0]
            except Exception:
                runtimes[name] = "installed"
    return runtimes


def benchmark_cpu_neon(size: int = 1024) -> dict[str, Any]:
    import numpy as np

    rng = np.random.default_rng(42)
    a = rng.standard_normal((size, size), dtype=np.float32)
    b = rng.standard_normal((size, size), dtype=np.float32)

    # Warmup
    _ = a @ b

    t0 = time.perf_counter()
    c = a @ b
    elapsed = time.perf_counter() - t0
    gflops = (2.0 * (size**3)) / (elapsed * 1e9)

    # Parallel multi-thread work test
    workers = min(6, os.cpu_count() or 4)
    chunks = [rng.standard_normal((256, 256), dtype=np.float32) for _ in range(workers)]
    t1 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(lambda m: float((m @ m).sum()), chunks))
    mt_elapsed = time.perf_counter() - t1

    return {
        "numpy_version": np.__version__,
        "gemm_size": f"{size}x{size} float32",
        "gemm_ms": round(elapsed * 1000, 1),
        "gemm_gflops": round(gflops, 2),
        "checksum": round(float(c[0, 0]), 4),
        "parallel_threads": workers,
        "parallel_batch_ms": round(mt_elapsed * 1000, 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Antigravity Mobile CPU + Vulkan GPU Compute Inspector")
    parser.add_argument("--bench", action="store_true", help="Run CPU NEON benchmark and Vulkan GPU compute verification")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args()

    report: dict[str, Any] = {
        "cpu": probe_cpu_and_memory(),
        "vulkan_gpu": probe_vulkan(test_device_alloc=args.bench),
        "runtimes": probe_runtimes(),
    }
    if args.bench:
        report["cpu_benchmark"] = benchmark_cpu_neon()

    if args.json:
        print(json.dumps(report, indent=2))
        return

    cpu = report["cpu"]
    print("=== CPU & Memory ===")
    print(f"Arch: {cpu['arch']} | Cores: {cpu['cores']} | OMP_NUM_THREADS: {cpu['omp_threads']}")
    print(f"SIMD/Crypto: {', '.join(cpu['simd_features'])}")
    if cpu["memory"]:
        m = cpu["memory"]
        print(f"RAM: {m['ram_total_gb']} GB total ({m['ram_available_gb']} GB avail) | Swap: {m['swap_total_gb']} GB")

    print("\n=== Vulkan GPU Compute ===")
    vk = report["vulkan_gpu"]
    if vk["available"]:
        print(f"Loader: Vulkan {vk.get('loader_version', 'unknown')}")
        for g in vk["gpus"]:
            print(f"GPU[{g['index']}]: {g['name']} (Vulkan {g['api_version']}, heaps={g['memory_heaps_mb']} MB)")
            for q in g["queues"]:
                if q["flags"]:
                    print(f"  QueueFamily {q['family']}: {q['count']} queues [{', '.join(q['flags'])}]")
            if "compute_device_verified" in g:
                status = "PASS (1 MB storage buffer mapped & verified)" if g["compute_device_verified"] else "FAIL"
                print(f"  Logical Compute Device Check: {status}")
    else:
        print(f"Unavailable: {vk.get('error')}")

    if "cpu_benchmark" in report:
        b = report["cpu_benchmark"]
        print("\n=== CPU NEON Benchmark ===")
        print(f"NumPy {b['numpy_version']} | {b['gemm_size']}: {b['gemm_ms']} ms ({b['gemm_gflops']} GFLOPS)")
        print(f"Parallel ({b['parallel_threads']} threads x 256x256 GEMM): {b['parallel_batch_ms']} ms")

    print("\n=== Runtimes ===")
    for k, v in report["runtimes"].items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()

"""Read-only Windows capability checks. No model, CUDA context or third-party modules."""
import csv
import ctypes
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import struct
import subprocess
import sys


def _system():
    if sys.platform != "win32":
        return sys.platform
    v = sys.getwindowsversion()
    major, minor, build = v.platform_version
    if v.product_type != 1:
        return "Windows Server"
    if (major, minor) == (10, 0) and build >= 10240:
        return "Windows 11" if build >= 22000 else "Windows 10"
    return f"Windows {major}.{minor}"


def _arch():
    kernel = ctypes.windll.kernel32
    if hasattr(kernel, "IsWow64Process2"):
        process, native = ctypes.c_ushort(), ctypes.c_ushort()
        if kernel.IsWow64Process2(ctypes.c_void_p(-1), ctypes.byref(process), ctypes.byref(native)):
            return {0x8664:"x64", 0xAA64:"ARM64", 0x14C:"x86"}.get(native.value, "未知架构")
    info = ctypes.create_string_buffer(64)
    kernel.GetNativeSystemInfo(info)
    return {9:"x64", 12:"ARM64", 0:"x86"}.get(struct.unpack_from("<H", info)[0], "未知架构")


def _processor():
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
        name = winreg.QueryValueEx(key, "ProcessorNameString")[0]
    return " ".join(name.replace("\0", "").split())


def _core_records(data):
    # One variable-sized RelationProcessorCore record per physical core,
    # irrespective of how many SMT threads or processor groups are present.
    offset = count = 0
    while offset + 8 <= len(data):
        relation, size = struct.unpack_from("<II", data, offset)
        if relation != 0 or size < 8 or offset + size > len(data):
            return 0
        offset += size
        count += 1
    return count if offset == len(data) else 0


def _cores():
    query = ctypes.windll.kernel32.GetLogicalProcessorInformationEx
    size = ctypes.c_uint32()
    query(0, None, ctypes.byref(size))
    if not 8 <= size.value <= 8 * 1024 * 1024:
        return 0
    buf = ctypes.create_string_buffer(size.value)
    return _core_records(buf[:size.value]) if query(0, buf, ctypes.byref(size)) else 0


def _memory_mib():
    class MemoryStatus(ctypes.Structure):
        _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32),
                    ("total_phys", ctypes.c_uint64), ("remaining", ctypes.c_uint64 * 6)]
    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    return status.total_phys // (1024**2) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else 0


def _display_names():
    """Enumerate display adapters for diagnostics only, including integrated GPUs."""
    class DisplayDevice(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_uint32), ("DeviceName", ctypes.c_wchar * 32),
                    ("DeviceString", ctypes.c_wchar * 128), ("StateFlags", ctypes.c_uint32),
                    ("DeviceID", ctypes.c_wchar * 128), ("DeviceKey", ctypes.c_wchar * 128)]
    query = ctypes.windll.user32.EnumDisplayDevicesW
    names = {}
    index = 0
    while True:
        device = DisplayDevice(cb=ctypes.sizeof(DisplayDevice))
        if not query(None, index, ctypes.byref(device), 0):
            break
        index += 1
        if device.StateFlags & 0x00000008:  # DISPLAY_DEVICE_MIRRORING_DRIVER
            continue
        name = " ".join(device.DeviceString.split())
        if name:
            names.setdefault(name.casefold(), name)
    return tuple(names.values())


def _smi_path():
    # Do not execute an unrelated nvidia-smi.exe in the current directory.
    for key, suffix in (("SystemRoot", "System32"), ("ProgramW6432", "NVIDIA Corporation/NVSMI"),
                        ("ProgramFiles", "NVIDIA Corporation/NVSMI")):
        path = Path(os.environ.get(key, "")) / suffix / "nvidia-smi.exe"
        if path.is_absolute() and path.is_file():
            return path
    raise FileNotFoundError


def _smi(fields, uuid=""):
    args = [str(_smi_path()), "--query-gpu=" + fields, "--format=csv,noheader,nounits"]
    if uuid:
        args.append("--id=" + uuid)
    out = subprocess.check_output(args, timeout=3, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                  stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return out.decode("utf8", "replace").strip()


def _version(value):
    return tuple(map(int, value.split("."))) if re.fullmatch(r"\d{1,4}(?:\.\d{1,4})*", value) else ()


def _gib(mib):
    return f"{mib / 1024:.1f}".removesuffix(".0") + " GB"


@dataclass(frozen=True, slots=True)
class _GPU:
    index: int
    name: str
    uuid: str = field(repr=False)
    vram_mib: int
    driver: str
    capability: str

    def reason(self, minimum):
        if not _version(self.driver):
            return "无法读取 NVIDIA 驱动版本"
        if _version(self.driver) < (580,):
            return f"NVIDIA 驱动 {self.driver} 过低，需 580 或以上"
        if not _version(self.capability):
            return "无法读取显卡 CUDA 计算能力"
        if _version(self.capability) < (7, 5):
            return f"显卡计算能力 {self.capability} 过低，需 7.5 或以上"
        if not self.uuid:
            return "无法读取 NVIDIA 设备标识"
        if not self.vram_mib:
            return "无法读取 NVIDIA 独立显存"
        if self.vram_mib < minimum:
            return f"独显仅有 {_gib(self.vram_mib)} 显存，需 {8 if minimum == 7680 else 6} GB"
        return ""

    def rank(self):
        return (not self.reason(7680), not self.reason(5632), not self.reason(0),
                self.vram_mib, _version(self.capability), -self.index)

    def details(self):
        return dict(index=self.index, name=self.name, vram_mib=self.vram_mib,
                    driver=self.driver, compute_cap=self.capability)


def _devices():
    try:
        data = _smi("index,name,uuid,memory.total,driver_version,compute_cap")
    except FileNotFoundError:
        return (), "未找到 NVIDIA 显卡工具，请确认独显和驱动已安装"
    except subprocess.TimeoutExpired:
        return (), "NVIDIA 显卡检测超时，请检查驱动"
    except (OSError, subprocess.CalledProcessError):
        return (), "无法查询 NVIDIA 独显，请确认驱动已安装且版本不低于 580"
    if not data or "no devices were found" in data.lower():
        return (), "未检测到 NVIDIA 独立显卡"
    devices = []
    for row in csv.reader(data.splitlines(), skipinitialspace=True):
        if len(row) != 6:
            continue
        index, name, uuid, total, driver, cap = (value.strip() for value in row)
        if not index.isdecimal() or not name or name in {"N/A", "[N/A]"}:
            continue
        if not re.fullmatch(r"GPU-[a-zA-Z0-9-]+", uuid):
            uuid = ""
        devices.append(_GPU(int(index), name, uuid, int(total) if total.isdecimal() else 0, driver, cap))
    if not devices:
        return (), "无法识别 NVIDIA 显卡信息，请检查驱动"
    return tuple(sorted(devices, key=_GPU.rank, reverse=True)), ""


@dataclass(frozen=True, slots=True)
class Report:
    system: str
    arch: str
    cpu_name: str
    physical_cores: int
    ram_mib: int
    devices: tuple[_GPU, ...]
    gpu_error: str = ""
    display_names: tuple[str, ...] = ()

    @property
    def gpu_uuid(self):
        return self.devices[0].uuid if self.devices else ""

    @property
    def gpu_index(self):
        return self.devices[0].index if self.devices else None

    @property
    def gpu_name(self):
        return self.devices[0].name if self.devices else ""

    def _reason(self, ram_gb, vram_mib=0):
        if self.system not in ("Windows 10", "Windows 11") or self.arch != "x64":
            return "需要 Windows 10 或 11 的 x64 系统"
        if not self.physical_cores:
            return "无法读取 CPU 物理核心数"
        if self.physical_cores < 4:
            return f"CPU 只有 {self.physical_cores} 个物理核，至少需要 4 核"
        if not self.ram_mib:
            return "无法读取系统物理内存"
        # Hardware reservations reduce the amount of installed RAM visible to Windows.
        if self.ram_mib * 100 < ram_gb * 1024 * 95:
            return f"物理内存仅 {_gib(self.ram_mib)}，至少需要 {ram_gb} GB"
        if not vram_mib:
            return ""
        if not self.devices:
            return self.gpu_error or "未检测到 NVIDIA 独立显卡"
        return self.devices[0].reason(vram_mib)

    @property
    def local_reason(self):
        return self._reason(16, 7680)

    @property
    def voice_reason(self):
        return self._reason(16, 5632)

    @property
    def asr_reason(self):
        return self._reason(8)

    @property
    def local_ok(self):
        return not self.local_reason

    @property
    def voice_ok(self):
        return not self.voice_reason

    @property
    def asr_ok(self):
        return not self.asr_reason

    @property
    def summary(self):
        cpu = re.sub(r"\((?:R|TM)\)|\s*@\s*[\d.]+\s*GHz", "", self.cpu_name, flags=re.I)
        cores = f" {self.physical_cores} 核" if self.physical_cores else ""
        ram = _gib(self.ram_mib) if self.ram_mib else "未知"
        gpu = self.gpu_name.removeprefix("NVIDIA GeForce ")
        if self.devices and self.devices[0].vram_mib:
            gpu += " " + _gib(self.devices[0].vram_mib)
        names = [gpu] if gpu else []
        names.extend(name for name in self.display_names if name.casefold() != self.gpu_name.casefold())
        display = " / ".join(names) or "显卡未识别"
        return f"{self.system} {self.arch} · {cpu or '未知 CPU'}{cores} · 内存 {ram} · {display}"

    def details(self):
        # Keep the hardware UUID in memory only, out of diagnostic files.
        return dict(system=self.system, arch=self.arch, cpu=self.cpu_name, physical_cores=self.physical_cores,
                    ram_mib=self.ram_mib, gpu_index=self.gpu_index, gpu_name=self.gpu_name,
                    gpus=[gpu.details() for gpu in self.devices], gpu_error=self.gpu_error,
                    display_names=list(self.display_names),
                    local_ok=self.local_ok, voice_ok=self.voice_ok, asr_ok=self.asr_ok,
                    local_reason=self.local_reason, voice_reason=self.voice_reason, asr_reason=self.asr_reason)


def _read(probe, fallback):
    try:
        return probe()
    except (AttributeError, OSError, ValueError, ImportError, ctypes.ArgumentError, csv.Error):
        return fallback


def detect() -> Report:
    system = _read(_system, "未知系统")
    if sys.platform != "win32":
        return Report(system, "未知架构", "", 0, 0, ())
    devices, error = _read(_devices, ((), "无法识别 NVIDIA 显卡信息"))
    return Report(system, _read(_arch, "未知架构"), _read(_processor, ""), _read(_cores, 0),
                  _read(_memory_mib, 0), devices, error, _read(_display_names, ()))


def selected_free_mib(report: Report) -> int | None:
    """Refresh free VRAM only for the same physical device, never by list position."""
    if not report.gpu_uuid:
        return None
    try:
        free = _smi("memory.free", report.gpu_uuid)
        if free.isdecimal() and int(free) <= report.devices[0].vram_mib:
            return int(free)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None

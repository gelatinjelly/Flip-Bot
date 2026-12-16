"""플립3(Termux) 기기 상태를 읽는 헬퍼.

termux-battery-status 는 Termux:API 앱 + `pkg install termux-api` 가 있어야 동작한다.
"""
import asyncio
import json
import shutil
from pathlib import Path

PLUGGED_KO = {
    "PLUGGED_AC": "충전기(AC)",
    "PLUGGED_USB": "USB",
    "PLUGGED_WIRELESS": "무선 충전",
    "UNPLUGGED": "연결 안 됨",
}
STATUS_KO = {
    "CHARGING": "충전 중",
    "DISCHARGING": "방전 중",
    "FULL": "완충",
    "NOT_CHARGING": "충전 멈춤(배터리 보호)",
}


async def battery_status(timeout: float = 10.0) -> dict | None:
    """termux-battery-status 결과(dict). 실패하면 None."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "termux-battery-status",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        return None
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        # Termux:API 앱이 없으면 여기서 멈춘다
        proc.kill()
        await proc.wait()
        return None
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return None


def is_plugged(b: dict) -> bool:
    return b.get("plugged", "UNPLUGGED") != "UNPLUGGED"


def memory_mb() -> tuple[int, int] | None:
    """(전체, 사용 가능) MB"""
    try:
        info = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, val = line.split(":", 1)
            info[key] = int(val.split()[0])  # kB
        return info["MemTotal"] // 1024, info["MemAvailable"] // 1024
    except (OSError, KeyError, ValueError):
        return None


def storage_gb(path: str = str(Path.home())) -> tuple[float, float] | None:
    """(전체, 남은) GB"""
    try:
        u = shutil.disk_usage(path)
        return u.total / 1024**3, u.free / 1024**3
    except OSError:
        return None


def system_uptime() -> float | None:
    try:
        return float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def fmt_duration(sec: float) -> str:
    sec = int(sec)
    d, sec = divmod(sec, 86400)
    h, sec = divmod(sec, 3600)
    m, _ = divmod(sec, 60)
    if d:
        return f"{d}일 {h}시간 {m}분"
    if h:
        return f"{h}시간 {m}분"
    return f"{m}분"

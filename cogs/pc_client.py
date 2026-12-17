"""집 PC 워커와 통신하는 클라이언트. 규격은 docs/PC_API.md 참고."""
from __future__ import annotations

import aiohttp


class PCError(Exception):
    """PC에 연결할 수 없거나 PC가 오류를 돌려줬을 때."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class TooLarge(PCError):
    pass


class PCClient:
    def __init__(self, base_url: str, token: str, timeout: float = 15.0):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self.session: aiohttp.ClientSession | None = None

    async def start(self):
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(
                headers={"Authorization": f"Bearer {self.token}"}, timeout=self.timeout
            )

    async def close(self):
        if self.session and not self.session.closed:
            await self.session.close()

    async def _json(self, method: str, path: str, **kw) -> dict:
        await self.start()
        try:
            async with self.session.request(method, self.base_url + path, **kw) as r:
                try:
                    data = await r.json(content_type=None)
                except Exception:
                    data = None
                if r.status >= 400:
                    msg = (data or {}).get("error") if isinstance(data, dict) else None
                    raise PCError(msg or f"HTTP {r.status}", r.status)
                if not isinstance(data, dict):
                    raise PCError("PC 응답이 JSON이 아니에요", r.status)
                return data
        except PCError:
            raise
        except aiohttp.ClientConnectorError:
            raise PCError("PC에 연결할 수 없어요 (꺼져 있거나 Tailscale 연결 확인)")
        except TimeoutError:
            raise PCError("PC 응답 시간 초과")
        except aiohttp.ClientError as e:
            raise PCError(f"통신 오류: {e.__class__.__name__}")

    # ---- API ----
    async def health(self) -> dict:
        return await self._json("GET", "/health")

    async def create_job(self, mode: str, kind: str, prompt: str,
                         model: str = "auto", requested_by: str = "") -> dict:
        body = {"mode": mode, "kind": kind, "prompt": prompt,
                "model": model, "requested_by": requested_by}
        return await self._json("POST", "/jobs", json=body)

    async def get_job(self, job_id: str) -> dict:
        return await self._json("GET", f"/jobs/{job_id}")

    async def active_jobs(self) -> list[dict]:
        return (await self._json("GET", "/jobs", params={"active": "1"})).get("jobs", [])

    async def cancel(self, job_id: str) -> dict:
        return await self._json("POST", f"/jobs/{job_id}/cancel")

    async def approve(self, job_id: str, approval_id: str, approve: bool) -> dict:
        body = {"approval_id": approval_id, "decision": "approve" if approve else "deny"}
        return await self._json("POST", f"/jobs/{job_id}/approve", json=body)

    async def download(self, job_id: str, name: str, max_bytes: int) -> bytes:
        """파일을 받아요. max_bytes를 넘으면 중간에 끊고 TooLarge."""
        await self.start()
        url = f"{self.base_url}/jobs/{job_id}/files/{name}"
        try:
            async with self.session.get(url, timeout=aiohttp.ClientTimeout(total=180)) as r:
                if r.status >= 400:
                    raise PCError(f"파일 다운로드 실패 HTTP {r.status}", r.status)
                buf = bytearray()
                async for chunk in r.content.iter_chunked(64 * 1024):
                    buf.extend(chunk)
                    if len(buf) > max_bytes:
                        raise TooLarge("디코 첨부 한도 초과")
                return bytes(buf)
        except PCError:
            raise
        except (aiohttp.ClientError, TimeoutError) as e:
            raise PCError(f"파일 다운로드 오류: {e.__class__.__name__}")

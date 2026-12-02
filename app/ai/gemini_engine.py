"""
Multi-Key Gemini Acceleration Engine for PromptBeast.
Supports automatic round-robin key rotation, per-key rate-limit cooldowns,
and instant failover across multiple Google Gemini API keys for large-context
requests (Story Bibles & Storyboards).
"""
import os
import time
import threading
from pathlib import Path
from typing import List, Optional, Dict, Any

import httpx


class GeminiKeyPool:
    """Thread-safe multi-key pool with round-robin rotation and cooldown tracking."""

    def __init__(self, keys: Optional[List[str]] = None):
        self._lock = threading.Lock()
        self.keys: List[str] = []
        self._cooldowns: Dict[str, float] = {}
        self._current_index: int = 0

        if keys:
            self.set_keys(keys)
        else:
            self._auto_load_keys()

    def set_keys(self, keys: List[str]):
        with self._lock:
            deduped: List[str] = []
            for k in keys:
                cleaned = (k or "").strip()
                if cleaned and cleaned not in deduped:
                    deduped.append(cleaned)
            self.keys = deduped
            self._current_index = 0
            self._cooldowns.clear()

    def get_key_count(self) -> int:
        with self._lock:
            return len(self.keys)

    def mark_rate_limited(self, key: str, cooldown_seconds: float = 20.0):
        with self._lock:
            self._cooldowns[key] = time.time() + cooldown_seconds

    def mark_dead(self, key: str):
        with self._lock:
            self._cooldowns[key] = time.time() + 3600.0

    def get_next_key(self) -> tuple[Optional[str], float]:
        with self._lock:
            if not self.keys:
                return (None, 0.0)
            now = time.time()
            n = len(self.keys)
            for i in range(n):
                idx = (self._current_index + i) % n
                cand = self.keys[idx]
                if now >= self._cooldowns.get(cand, 0.0):
                    self._current_index = (idx + 1) % n
                    return (cand, 0.0)

            best_idx = self._current_index
            min_ready = float("inf")
            for i, cand in enumerate(self.keys):
                ready_at = self._cooldowns.get(cand, 0.0)
                if ready_at < min_ready:
                    min_ready = ready_at
                    best_idx = i
            self._current_index = (best_idx + 1) % n
            return (self.keys[best_idx], max(0.1, min_ready - now))

    def _auto_load_keys(self):
        env_keys = os.environ.get("GEMINI_API_KEYS") or os.environ.get("GEMINI_API_KEY")
        if env_keys:
            for k in env_keys.split(","):
                k = k.strip()
                if k and k not in self.keys:
                    self.keys.append(k)

        try:
            from app.config.settings import SettingsManager
            cfg = SettingsManager.load_settings()
            if cfg.gemini_api_keys:
                for k in cfg.gemini_api_keys:
                    k = (k or "").strip()
                    if k and k not in self.keys:
                        self.keys.append(k)
            if cfg.gemini_api_key and cfg.gemini_api_key.strip():
                k = cfg.gemini_api_key.strip()
                if k not in self.keys:
                    self.keys.append(k)
        except Exception:
            pass

        base_dir = Path(__file__).resolve().parent.parent.parent
        candidate_files = [
            base_dir / "gemini api.txt",
            Path.cwd() / "gemini api.txt",
            Path("d:/AntiGravity/gemini api.txt"),
        ]
        for fpath in candidate_files:
            if fpath.exists():
                try:
                    for line in fpath.read_text(encoding="utf-8").splitlines():
                        k = line.strip()
                        if k and not k.startswith("#") and k not in self.keys:
                            self.keys.append(k)
                except Exception:
                    pass


class GeminiEngine:
    """High-context Gemini REST client backed by GeminiKeyPool."""

    DEFAULT_MODEL = "gemini-3.5-flash-lite"
    API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
    _LEGACY_MODEL_MAP = {
        "gemini-2.5-flash": "gemini-3.5-flash-lite",
        "gemini-2.0-flash": "gemini-3.5-flash-lite",
        "gemini-2.5-pro": "gemini-3.1-flash-lite",
    }

    def __init__(self, keys: Optional[List[str]] = None, default_model: str = DEFAULT_MODEL):
        self.key_pool = GeminiKeyPool(keys=keys)
        self.default_model = default_model

    @property
    def api_keys(self) -> List[str]:
        return self.key_pool.keys

    @api_keys.setter
    def api_keys(self, value: List[str]):
        self.key_pool.set_keys(value)

    def has_keys(self) -> bool:
        return self.key_pool.get_key_count() > 0

    def generate_text(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        model: Optional[str] = None,
        temperature: float = 0.3,
        max_tokens: int = 8192,
        timeout: float = 120.0,
    ) -> str:
        total_keys = self.key_pool.get_key_count()
        if total_keys == 0:
            raise RuntimeError(
                "No Gemini API keys configured. Open Settings -> AI Engine and add your Gemini API key(s)."
            )

        target_model = model or self.default_model
        try:
            from app.config.settings import SettingsManager
            cfg_model = getattr(SettingsManager.load_settings(), "gemini_model", None)
            if not model and cfg_model:
                target_model = cfg_model
        except Exception:
            pass
        target_model = self._LEGACY_MODEL_MAP.get(target_model, target_model)

        payload: Dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "maxOutputTokens": max_tokens,
            },
        }
        if system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}

        max_attempts = max(total_keys * 2, 3)
        last_error = "Unknown Gemini error"
        candidate_models = [target_model]
        if not model:
            for fb in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-flash-lite-latest", "gemini-3-flash-preview", "gemini-3.8-flash"):
                if fb != target_model and fb not in candidate_models:
                    candidate_models.append(fb)

        for m_idx, active_model in enumerate(candidate_models):
            saw_transient = True
            attempts_for_model = max(1, total_keys) if m_idx > 0 else min(max_attempts, max(2, total_keys))
            for _ in range(attempts_for_model):
                api_key, wait_needed = self.key_pool.get_next_key()
                if not api_key:
                    raise RuntimeError("No Gemini API keys available.")
                if wait_needed > 0:
                    time.sleep(min(wait_needed, 10.0))

                url = f"{self.API_BASE}/{active_model}:generateContent"
                try:
                    with httpx.Client(timeout=timeout) as client:
                        resp = client.post(
                            url,
                            params={"key": api_key},
                            headers={"Content-Type": "application/json"},
                            json=payload,
                        )

                    if resp.status_code == 200:
                        data = resp.json()
                        candidates = data.get("candidates") or []
                        if candidates:
                            parts = candidates[0].get("content", {}).get("parts", [])
                            text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
                            if text.strip():
                                return text
                        last_error = f"Empty Gemini response: {str(data)[:250]}"
                        saw_transient = False
                        continue

                    if resp.status_code == 429:
                        last_error = f"Gemini 429 rate limit: {resp.text[:250]}"
                        self.key_pool.mark_rate_limited(api_key, cooldown_seconds=20.0)
                        continue

                    if resp.status_code in (401, 403):
                        last_error = f"Gemini auth error ({resp.status_code}): {resp.text[:250]}"
                        self.key_pool.mark_dead(api_key)
                        saw_transient = False
                        continue

                    if resp.status_code >= 500:
                        last_error = f"Gemini server error ({resp.status_code}): {resp.text[:250]}"
                        self.key_pool.mark_rate_limited(api_key, cooldown_seconds=2.0)
                        continue

                    last_error = f"Gemini HTTP {resp.status_code}: {resp.text[:300]}"
                    saw_transient = False
                except Exception as exc:
                    last_error = f"Gemini connection error: {exc}"
                    self.key_pool.mark_rate_limited(api_key, cooldown_seconds=3.0)

            if not saw_transient:
                break

        raise RuntimeError(f"All Gemini API keys failed or were rate-limited. Last error: {last_error}")

    def test_connection(self) -> Dict[str, Any]:
        if not self.has_keys():
            return {"status": "error", "message": "No Gemini API keys configured."}
        t0 = time.time()
        try:
            reply = self.generate_text(
                prompt="Reply with the single word OK.",
                temperature=0.0,
                max_tokens=16,
                timeout=20.0,
            )
            ms = (time.time() - t0) * 1000.0
            return {
                "status": "ok",
                "latency_ms": ms,
                "reply": reply.strip(),
                "keys_count": self.key_pool.get_key_count(),
            }
        except Exception as exc:
            return {"status": "error", "message": str(exc)}


_gemini_engine_instance: Optional[GeminiEngine] = None


def get_gemini_engine() -> GeminiEngine:
    global _gemini_engine_instance
    if _gemini_engine_instance is None:
        _gemini_engine_instance = GeminiEngine()
    return _gemini_engine_instance

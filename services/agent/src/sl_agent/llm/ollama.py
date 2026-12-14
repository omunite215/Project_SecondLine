"""Ollama digest capture (KG-10 S3). Ollama tags float (`qwen3:8b` can change under you), so the digest of the
model actually served is what a run records. A profile with a pinned `digest` refuses to run on anything else."""

from __future__ import annotations

from typing import Any

import httpx2


class DigestMismatch(RuntimeError):
    """The served model is not the pinned one. Nothing ran."""


def api_root(base_url: str) -> str:
    """`http://localhost:11434/v1` → `http://localhost:11434` (the native API lives beside /v1)."""
    root = base_url.rstrip("/")
    return root[: -len("/v1")] if root.endswith("/v1") else root


def _with_tag(name: str | None) -> str | None:
    """Ollama treats an untagged name as :latest. Only the last path segment carries a tag (not a registry port)."""
    if not name:
        return None
    return name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"


def served_digest(model: str, base_url: str, *, http_client: httpx2.Client | None = None) -> str:
    client = http_client or httpx2.Client(timeout=10.0)
    resp = client.get(api_root(base_url) + "/api/tags")
    resp.raise_for_status()
    models: list[dict[str, Any]] = resp.json().get("models", [])
    want = _with_tag(model)
    for m in models:
        if want in (_with_tag(m.get("name")), _with_tag(m.get("model"))):
            return str(m["digest"])
    raise DigestMismatch(f"{model!r} is not pulled on {api_root(base_url)} (ollama pull / ollama create first)")


def check_digest(model: str, pinned: str | None, served: str) -> str:
    """Return the digest to record. Pinned and different → refuse; unpinned → record what was served."""
    if pinned and pinned != served:
        raise DigestMismatch(f"{model}: served digest {served[:12]}… ≠ pinned {pinned[:12]}…")
    return served

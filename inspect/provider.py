"""模型通道：OpenAI 兼容 chat/completions，鉴权头可配。

内外双通道只是配置差异（交接文档 67106398-readable.md:262-286 同形）：
公司内网把 header 写成 X-App-Signature、公网写 Authorization: Bearer，代码不变。
凭据只从环境变量读，任何落盘文件都不写真值。
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

HEADER_NAME = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
TRANSPORT_HEADERS = {"host", "content-length", "content-type", "accept", "connection", "authorization"}


class LlmError(RuntimeError):
    def __init__(self, message: str, *, status: int = 0, redacted: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.redacted = redacted


@dataclass
class ModelConfig:
    protocol: str = "chat_completions"
    endpoint: str = ""
    model: str = ""
    auth_header: str = "Authorization"
    auth_env: str = "POINTCHECK_API_KEY"
    auth_prefix: str = "Bearer "
    supports_vision: bool = True
    timeout_sec: float = 60.0
    max_output_tokens: int = 2000
    temperature: float = 0.0
    extra_headers: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ModelConfig":
        auth = payload.get("auth") or {}
        return cls(
            protocol=str(payload.get("protocol", "chat_completions")),
            endpoint=str(payload.get("endpoint", "")),
            model=str(payload.get("model", "")),
            auth_header=str(auth.get("header", "Authorization")),
            auth_env=str(auth.get("value_env", "POINTCHECK_API_KEY")),
            auth_prefix=str(auth.get("prefix", "Bearer ")),
            supports_vision=bool(payload.get("supports_vision", True)),
            timeout_sec=float(payload.get("timeout_sec", 60.0)),
            max_output_tokens=int(payload.get("max_output_tokens", 2000)),
            temperature=float(payload.get("temperature", 0.0)),
            extra_headers={str(k): str(v) for k, v in (payload.get("extra_headers") or {}).items()},
        )

    @classmethod
    def load(cls, path: Path) -> "ModelConfig":
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(payload.get("model", payload))

    def normalized_url(self) -> str:
        url = (self.endpoint or "").strip().rstrip("/")
        if not url:
            raise LlmError("配置里没有 endpoint")
        if not url.startswith(("https://", "http://")):
            raise LlmError("endpoint 必须是 http(s) 地址")
        if "/chat/completions" in url:
            return url
        if url.endswith(("/v1", "/openai")):
            return f"{url}/chat/completions"
        return f"{url}/v1/chat/completions"

    def validate_headers(self) -> None:
        if not HEADER_NAME.match(self.auth_header or ""):
            raise LlmError(f"非法 header 名：{self.auth_header!r}")


class Provider(Protocol):
    def chat(self, *, system: str, user_text: str, image_path: Path | None = None) -> str: ...


class OpenAiCompatProvider:
    def __init__(self, config: ModelConfig, *, diagnostics: list[dict] | None = None) -> None:
        config.validate_headers()
        self.config = config
        self.diagnostics = diagnostics if diagnostics is not None else []
        self.calls = 0

    def _headers(self) -> tuple[dict[str, str], str, str]:
        import os
        credential = os.environ.get(self.config.auth_env, "")
        if not credential:
            raise LlmError(f"环境变量 {self.config.auth_env} 没有设置，无法调用模型")
        headers = {
            self.config.auth_header: f"{self.config.auth_prefix}{credential}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        for key, value in self.config.extra_headers.items():
            if key.lower() in TRANSPORT_HEADERS or not HEADER_NAME.match(key):
                raise LlmError(f"extra_headers 里不允许覆盖 transport header：{key}")
            headers[key] = value
        fingerprint = hashlib.sha256(credential.encode("utf-8")).hexdigest()[:12]
        return headers, f"{self.config.auth_prefix}***{fingerprint}", "present"

    def chat(self, *, system: str, user_text: str, image_path: Path | None = None) -> str:
        self.calls += 1
        content: Any = user_text
        if image_path and self.config.supports_vision and Path(image_path).exists():
            data = base64.b64encode(Path(image_path).read_bytes()).decode("ascii")
            content = [
                {"type": "text", "text": user_text},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}},
            ]
        body = {
            "model": self.config.model,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_output_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
        }
        headers, redacted, cred_state = self._headers()
        url = self.config.normalized_url()
        record = {
            "url": url, "method": "POST", "protocol": self.config.protocol, "model": self.config.model,
            "auth_header": self.config.auth_header, "auth_prefix": self.config.auth_prefix,
            "credential": cred_state, "redacted_header": redacted,
            "has_image": bool(isinstance(content, list)), "message_count": 2, "at": time.time(),
        }
        self.diagnostics.append(record)
        request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
        started = time.time()
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout_sec) as response:
                payload = json.loads(response.read().decode("utf-8"))
                record["status"] = response.status
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:400]
            record.update({"status": exc.code, "elapsed_sec": round(time.time() - started, 2),
                           "response_excerpt": _scrub(detail, credential_free=True)})
            raise LlmError(f"模型返回 HTTP {exc.code}", status=exc.code,
                           redacted=_scrub(detail)) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            record.update({"status": 0, "error": type(exc).__name__, "reason": str(exc)[:200]})
            raise LlmError(f"连不上模型：{exc}") from exc
        record["elapsed_sec"] = round(time.time() - started, 2)
        try:
            return payload["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LlmError(f"模型响应不是 chat/completions 形状：{json.dumps(payload)[:200]}") from exc


def _scrub(text: str, *, credential_free: bool = True) -> str:
    return re.sub(r"(?i)(key|token|signature|bearer)[\"']?\s*[:=]\s*[\"']?[^\"'\s,}]+", r"\1=<redacted>", text or "")


class ScriptedProvider:
    """离线主线用：按 prompt 里的字面特征返回预设响应，规则命中顺序即优先级。"""

    def __init__(self, rules: list[dict[str, str]]) -> None:
        fields = {"match", "system", "response", "note"}
        self.rules = [{key: str(value) for key, value in rule.items() if key in fields and value}
                      for rule in rules]
        self.calls = 0
        self.log: list[str] = []

    def chat(self, *, system: str, user_text: str, image_path: Path | None = None) -> str:
        self.calls += 1
        for rule in self.rules:
            if rule.get("system") and rule["system"] not in system:
                continue
            if rule.get("match") and rule["match"] not in user_text:
                continue
            if not rule.get("system") and not rule.get("match"):
                continue
            self.log.append(rule.get("note") or rule.get("match", ""))
            return rule["response"]
        self.log.append("UNMATCHED")
        raise LlmError(f"脚本里没有规则匹配这条请求，说明 prompt 变了或走了意外分支；请求开头：{user_text[:160]!r}")


class MockProvider:
    """离线用：按脚本顺序返回预设响应，用来验证解析/校验/修复/执行，不代表模型质量。"""

    def __init__(self, responses: list[str]) -> None:
        self.responses = list(responses)
        self.calls = 0
        self.prompts: list[tuple[str, str]] = []

    def chat(self, *, system: str, user_text: str, image_path: Path | None = None) -> str:
        self.calls += 1
        self.prompts.append((system, user_text))
        if not self.responses:
            raise LlmError("MockProvider 脚本已用尽")
        return self.responses.pop(0)

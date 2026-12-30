"""Provider-agnostic LLM client for free / open OpenAI-compatible endpoints.

Every provider below speaks the OpenAI `/chat/completions` protocol, so one
small client covers all of them. Each agent role is configured with an ordered
*fallback chain* of "provider:model" strings; if one hits a rate limit or
errors, the next one is tried.
"""
from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from . import net
from .net import wait_online

PROVIDERS = {
    # name: (base_url, env var holding the key or None)
    "nvidia": ("https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "cerebras": ("https://api.cerebras.ai/v1", "CEREBRAS_API_KEY"),
    "mistral": ("https://api.mistral.ai/v1", "MISTRAL_API_KEY"),
    "ollama": (os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434/v1"), None),
    "lmstudio": ("http://localhost:1234/v1", None),
}


class LLMError(RuntimeError):
    pass


def costs_money(spec: str) -> bool:
    """OpenRouter sells most models and gives some away under names ending in ":free". The project must never spend
    money by accident, so any other OpenRouter name is refused unless ALLOW_PAID_MODELS=1 is set."""
    provider, _, model = spec.partition(":")
    return provider == "openrouter" and not model.endswith(":free") and os.environ.get("ALLOW_PAID_MODELS") != "1"


def pick_key(keys: dict | None, env: str) -> str | None:
    """The key of this run, or the one of the server. An empty key in `keys` means: the server's key must not be used."""
    return keys[env] if keys and env in keys else os.environ.get(env)


def load_dotenv(path: str | Path = ".env") -> None:
    """Minimal .env loader (no external dependency)."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _image_part(path: str | Path) -> dict:
    data = base64.b64encode(Path(path).read_bytes()).decode()
    return {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}}


_THINK_RE = re.compile(r"<think>.*?</think>", re.S)
_MAX_BUDGET = 16_000  # highest output limit we ask for when an answer was cut off

# Models that just failed, shared by every agent: {spec: time when it may be tried again}
_resting: dict[str, float] = {}
_must_think: set[str] = set()
_slow: dict[str, int] = {}  # how often in a row a model was too slow


def _rest(spec: str, seconds: float) -> None:
    _resting[spec] = time.time() + seconds


def _post_json(url: str, headers: dict, body: dict, timeout: float) -> requests.Response:
    """POST with a limit on the whole call. The normal `timeout` only limits the gap between bytes, and some free
    servers send a blank line every few seconds, so a stuck call would never end."""
    end = time.time() + timeout
    r = requests.post(url, headers=headers, json=body, timeout=(15, timeout), stream=True)
    parts = []
    for part in r.iter_content(65536):
        parts.append(part)
        if time.time() > end:
            r.close()
            raise requests.Timeout(f"no full answer after {timeout:.0f}s")
    r._content = b"".join(parts)
    return r


class LLM:
    """Calls a chain of provider:model specs with retry + fallback."""

    def __init__(self, chain: list[str], temperature: float = 0.7,
                 max_tokens: int = 4096, timeout: int = 330, log=None,
                 role: str = "llm", tracker=None, keys: dict | None = None, think: bool = True):
        if isinstance(chain, str):
            chain = [chain]
        self.chain = chain
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.log = log or (lambda *a: None)
        self.role = role
        self.tracker = tracker
        # per-run API keys ("bring your own key" in the web app); never written to disk or logs. See pick_key
        self.keys = dict(keys or {})
        self.think = think  # False: answer at once. Good for sorting and short text, and several times faster
        self.calls = 0
        self.last_spec = ""  # the model that gave the latest answer
        self._lock = threading.Lock()

    def _key(self, env: str) -> str | None:
        return pick_key(self.keys, env)

    def available(self) -> list[str]:
        """Specs in the chain whose provider has a key (or needs none)."""
        out = []
        for spec in self.chain:
            provider = spec.partition(":")[0]
            if provider in PROVIDERS and (PROVIDERS[provider][1] is None or self._key(PROVIDERS[provider][1])):
                out.append(spec)
        return out

    # ------------------------------------------------------------------ core
    def _post(self, spec: str, messages: list[dict], temperature: float,
              max_tokens: int, json_mode: bool, think: bool = True) -> tuple[str, dict]:
        provider, _, model = spec.partition(":")
        if provider not in PROVIDERS:
            raise LLMError(f"unknown provider '{provider}' in '{spec}'")
        if costs_money(spec):
            raise LLMError(f"fatal: {spec} is a paid model; use a name that ends in :free")
        base, key_env = PROVIDERS[provider]
        headers = {"Content-Type": "application/json"}
        if key_env:
            key = self._key(key_env)
            if not key:
                raise LLMError(f"{key_env} not set (needed for {spec})")
            headers["Authorization"] = f"Bearer {key}"
        if provider == "openrouter":
            headers["X-Title"] = "open-paper-orchestra"
        if provider == "ollama":
            return self._post_ollama(base, model, messages, temperature, max_tokens, json_mode)
        body = {"model": model, "messages": messages,
                "temperature": temperature, "max_tokens": max_tokens}
        if json_mode and provider in ("groq", "gemini", "openrouter", "mistral", "cerebras"):
            body["response_format"] = {"type": "json_object"}
        if not think:
            if provider == "nvidia":
                body["chat_template_kwargs"] = {"enable_thinking": False}
            elif provider == "openrouter" and spec not in _must_think:
                body["reasoning"] = {"enabled": False}
            elif provider == "groq" and "gpt-oss" in model:
                body["reasoning_effort"] = "low"
            elif provider == "groq" and "qwen" in model:
                body["reasoning_effort"] = "none"
        elif provider == "nvidia" and "qwen" in model:
            body["nvext"] = {"max_thinking_tokens": min(3000, max_tokens // 3)}  # without this it can think for minutes
        r = _post_json(f"{base}/chat/completions", headers, body, self.timeout)
        if r.status_code == 400 and "reasoning" in body and "mandatory" in r.text:
            _must_think.add(spec)  # this model cannot answer without thinking first
            body.pop("reasoning")
            r = _post_json(f"{base}/chat/completions", headers, body, self.timeout)
        if r.status_code == 429 or r.status_code >= 500:
            raise LLMError(f"retryable {r.status_code}: {r.text[:500]}")
        if r.status_code >= 400:
            raise LLMError(f"fatal {r.status_code}: {r.text[:300]}")
        data = r.json()
        try:
            choice = data["choices"][0]
            content = choice["message"].get("content") or ""
        except (KeyError, IndexError, TypeError):
            raise LLMError(f"bad response: {str(data)[:300]}") from None
        usage = {**(data.get("usage") or {}), "finish_reason": choice.get("finish_reason")}
        return _THINK_RE.sub("", content).strip(), usage

    def _post_ollama(self, base: str, model: str, messages: list[dict], temperature: float,
                     max_tokens: int, json_mode: bool) -> tuple[str, dict]:
        """Ollama's native /api/chat. Its OpenAI-compatible endpoint ignores num_ctx, so long prompts
        would be silently truncated to the default 2-4k token window."""
        native = []
        for m in messages:
            if isinstance(m["content"], list):  # OpenAI image parts -> Ollama "images"
                text = " ".join(p["text"] for p in m["content"] if p.get("type") == "text")
                imgs = [p["image_url"]["url"].split(",", 1)[1] for p in m["content"] if p.get("type") == "image_url"]
                native.append({"role": m["role"], "content": text, "images": imgs})
            else:
                native.append(m)
        body = {"model": model, "messages": native, "stream": False,
                "options": {"num_ctx": int(os.environ.get("OLLAMA_NUM_CTX", "16384")),
                            "temperature": temperature, "num_predict": max_tokens}}
        if json_mode:
            body["format"] = "json"
        root = base.rsplit("/v1", 1)[0]
        r = requests.post(f"{root}/api/chat", json=body, timeout=max(self.timeout, 900))  # local models are slow
        if r.status_code == 429 or r.status_code >= 500:
            raise LLMError(f"retryable {r.status_code}: {r.text[:200]}")
        if r.status_code >= 400:
            raise LLMError(f"fatal {r.status_code}: {r.text[:300]}")
        data = r.json()
        content = (data.get("message") or {}).get("content") or ""
        usage = {"prompt_tokens": data.get("prompt_eval_count") or 0,
                 "completion_tokens": data.get("eval_count") or 0,
                 "finish_reason": data.get("done_reason")}
        return _THINK_RE.sub("", content).strip(), usage

    def chat(self, prompt: str, system: str | None = None, images=None,
             temperature: float | None = None, max_tokens: int | None = None,
             json_mode: bool = False, retries: int = 3, think: bool | None = None) -> str:
        user_content: str | list = prompt
        if images:
            user_content = [{"type": "text", "text": prompt}] + [_image_part(i) for i in images]
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": user_content})
        temp = self.temperature if temperature is None else temperature
        mt = max_tokens or self.max_tokens
        errors = []
        prompt_chars = sum(len(m["content"]) if isinstance(m["content"], str) else len(prompt)
                           for m in messages)
        now = time.time()
        order = [s for s in self.chain if _resting.get(s, 0) <= now] or self.chain
        for spec in order:
            pos = self.chain.index(spec)
            budget, partial = mt, ""
            thinking = self.think if think is None else think
            attempt, outages = -1, 0
            while attempt < retries - 1:
                attempt += 1
                t = time.time()
                try:
                    with self._lock:
                        self.calls += 1
                    out, u = self._post(spec, messages, temp, budget, json_mode, **({} if thinking else {"think": False}))
                    if u.get("finish_reason") == "length" and provider_can_grow(spec):
                        # The answer hit the limit. Models that think first can spend all of it before writing.
                        partial = max(partial, out, key=len)
                        if budget < _MAX_BUDGET and attempt < retries - 1:
                            budget, thinking = min(_MAX_BUDGET, max(budget * 2, 4000)), False
                            raise LLMError("cut off at the output limit")
                        out = partial
                    if not out:
                        raise LLMError("empty response")
                    self.last_spec = spec
                    _slow.pop(spec, None)
                    if self.tracker is not None:
                        est = not u.get("prompt_tokens")
                        self.tracker.llm_call(
                            self.role, spec, time.time() - t, True,
                            prompt_tokens=int(u.get("prompt_tokens") or prompt_chars // 4),
                            completion_tokens=int(u.get("completion_tokens") or len(out) // 4),
                            estimated=est, fallback=pos > 0)
                    return out
                except (LLMError, requests.RequestException) as e:
                    msg = str(e)
                    errors.append(f"{spec}: {msg[:160]}")
                    if self.tracker is not None and "not set" not in msg:
                        self.tracker.llm_call(self.role, spec, time.time() - t, False, error=msg,
                                              fallback=pos > 0)
                    if "cut off" in msg:
                        self.log(f"   [llm] {spec} answer was cut off; asking again for a direct answer")
                        continue
                    if "fatal" in msg or "not set" in msg or "unknown provider" in msg:
                        if "fatal 404" in msg or "fatal 410" in msg:
                            _rest(spec, 3600)  # the model name is retired
                        break  # don't retry this spec, move to next
                    if isinstance(e, requests.ConnectionError) and not provider_can_grow(spec):
                        break  # no local model server is running on this machine
                    if isinstance(e, requests.ConnectionError) and outages < 3 and wait_online(self.log):
                        outages += 1
                        attempt -= 1  # the outage was not the model's fault, so this try does not count
                        continue
                    if isinstance(e, requests.Timeout) or "retryable 504" in msg:  # 504: their own server gave up waiting
                        # overloaded: other calls should not wait for it as well, and each time it rests longer
                        _slow[spec] = _slow.get(spec, 0) + 1
                        _rest(spec, 600 * 2 ** min(_slow[spec], 4) / 2)
                        self.log(f"   [llm] {spec} is too slow right now; using the next model")
                        break
                    if attempt == retries - 1:
                        _rest(spec, 120)
                        break  # last try failed: go to the next model now instead of waiting
                    wait = _wait_for(msg, 2 ** attempt * 4)
                    self.log(f"   [llm] {spec} failed ({msg[:80]}); retry in {wait:.0f}s")
                    time.sleep(wait)
        raise LLMError("all models in chain failed:\n  " + "\n  ".join(errors))

    def chat_json(self, prompt: str, system: str | None = None, **kw):
        """Ask for JSON and parse it robustly (fences, trailing prose...)."""
        sys_msg = (system or "") + "\nRespond with a single valid JSON object only. No prose, no markdown fences."
        last = ""
        for _ in range(3):
            raw = self.chat(prompt if not last else
                            prompt + "\n\nYour previous answer was not valid JSON. Return ONLY valid JSON.",
                            system=sys_msg.strip(), json_mode=True, **kw)
            obj = extract_json(raw)
            if obj is not None:
                return obj
            last = raw
        raise LLMError(f"could not parse JSON from model output: {last[:400]}")


def _wait_for(message: str, default: float) -> float:
    """Busy servers often say when to come back ("try again in 21.3s"). Waiting that long beats guessing."""
    m = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", message)
    if not m:
        return default
    asked = int(m.group(1) or 0) * 60 + float(m.group(2)) + 1
    return asked if asked <= 60 else default


def provider_can_grow(spec: str) -> bool:
    """Local models have a fixed context window, so asking for a longer answer does not help there."""
    return spec.partition(":")[0] not in ("ollama", "lmstudio")


def extract_json(text: str):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    obj = _loads(text)
    if obj is not None:
        return obj
    # find the outermost {...} or [...]
    for open_c, close_c in (("{", "}"), ("[", "]")):
        s = text.find(open_c)
        e = text.rfind(close_c)
        if s != -1 and e > s:
            obj = _loads(text[s:e + 1])
            if obj is not None:
                return obj
    return None


def _loads(text: str):
    """json.loads that also survives LaTeX. Models often write "\\sum" or "\\textbf" with one backslash. The first is
    not valid JSON at all; the second is read as a tab followed by "extbf"."""
    for candidate in (text, re.sub(r'(?<!\\)((?:\\\\)*)\\(?!["\\/bfnrtu])', r"\1\\\\", text)):
        try:
            return _restore_latex(json.loads(candidate, strict=False))
        except json.JSONDecodeError:
            continue
    return None


def _restore_latex(obj):
    if isinstance(obj, str):
        for char, letter in (("\t", "t"), ("\f", "f"), ("\b", "b"), ("\r", "r")):
            obj = re.sub(re.escape(char) + r"(?=[a-z]{2,})", lambda _m, x=letter: "\\" + x, obj)
        return obj
    if isinstance(obj, list):
        return [_restore_latex(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _restore_latex(v) for k, v in obj.items()}
    return obj


def strip_fences(text: str) -> str:
    """Remove ```latex / ```python fences around model output."""
    m = re.search(r"```[a-zA-Z]*\s*\n(.*?)```", text, re.S)
    return (m.group(1) if m else text).strip()


def rest_silent_models(llms: dict[str, LLM], log=lambda s: None, wait: int = 40) -> list[str]:
    """Ask every cloud model for one word, all at the same time. A model that gives no answer is left out for half an
    hour, so a run does not lose five minutes on it again and again. Returns the models left out."""
    owner = {s: llm for llm in llms.values() for s in llm.available() if not s.startswith(("ollama:", "lmstudio:"))}

    def ask(spec):
        llm = LLM([spec], keys=owner[spec].keys, timeout=wait)
        try:
            llm._post(spec, [{"role": "user", "content": "Say OK."}], 0.0, 16, False, think=False)
        except (LLMError, requests.RequestException) as e:
            if "retryable 429" in str(e):  # it is alive, only busy with us
                return None
            _rest(spec, 1800)
            return spec
    if not owner or not net.online():
        return []
    with ThreadPoolExecutor(8) as ex:
        silent = [s for s in ex.map(ask, sorted(owner)) if s]
    if silent:
        log(f"   [llm] no answer right now, left out for 30 minutes: {', '.join(silent)}")
    return silent

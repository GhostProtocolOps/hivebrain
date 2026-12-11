#!/usr/bin/env python3
"""
HIVEBrain Multi-Bridge Unified Runner for Paperclip.ai.
Bridges Paperclip's local agent execution lifecycle to the same multi-model AI fleet
used by Antigravity:
  - Tier 1 (Free First via APInex): free/qwen-3.8-max, free/gpt-6-luna,
    free/gemini-4-hydrogen, free/gemini-3.8-flash, free/kimi-k3,
    free/deepseek-v4-pro-0813, free/deepseek-v4.1-flash, free/claude-sonnet-4.6, etc.
  - Auto-Routing with 429 Circuit Breaker: auto/coding, auto/reasoning,
    auto/schema, auto/long_context, auto/general
  - Tier 2 (Direct Official DeepSeek API): deepseek-chat, deepseek-reasoner
  - Local Full-Access CLIs: codex-cli (codex:<model>), claude-cli (claude:<model>)

Zero external Python dependencies (pure standard library).
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

COOLDOWN_FILE = os.path.join(tempfile.gettempdir(), "hivebrain_multibridge_cooldowns.json")
DEFAULT_APINEX_BASE = "https://api.apinex.bond/v1"
DEFAULT_DEEPSEEK_BASE = "https://api.deepseek.com"
DEFAULT_CODEX_PATH = "/usr/local/bin/codex"
DEFAULT_CLAUDE_PATH = os.path.expanduser("~/.local/bin/claude")

AUTO_ROUTES: Dict[str, Tuple[str, str, Optional[str]]] = {
    "auto/coding": ("free/qwen-3.8-max", "free/deepseek-v4.1-flash", "deepseek-chat"),
    "auto/reasoning": ("free/deepseek-v4-pro-0813", "free/qwen-3.8-max", "deepseek-reasoner"),
    "auto/schema": ("free/gpt-6-luna", "free/qwen-3.8-max", "deepseek-chat"),
    "auto/long_context": ("free/gemini-4-hydrogen", "free/kimi-k3", "deepseek-chat"),
    "auto/general": ("free/gemini-3.8-flash", "free/deepseek-v4.1-flash", "deepseek-chat"),
}

STATIC_MODELS: List[Dict[str, str]] = [
    {"id": "auto/coding", "label": "Auto: Coding (Qwen 3.8 Max -> DeepSeek V4.1 Flash)"},
    {"id": "auto/reasoning", "label": "Auto: Reasoning (DeepSeek V4 Pro -> Qwen 3.8 Max)"},
    {"id": "auto/schema", "label": "Auto: Schema & JSON (GPT-6 Luna -> Qwen 3.8 Max)"},
    {"id": "auto/long_context", "label": "Auto: Long Context (Gemini 4 Hydrogen -> Kimi K3)"},
    {"id": "auto/general", "label": "Auto: General (Gemini 3.8 Flash -> DeepSeek V4.1 Flash)"},
    {"id": "free/qwen-3.8-max", "label": "Qwen 3.8 Max (APInex Free)"},
    {"id": "free/gpt-6-luna", "label": "GPT-6 Luna (APInex Free)"},
    {"id": "free/gemini-4-hydrogen", "label": "Gemini 4 Hydrogen (APInex Free)"},
    {"id": "free/gemini-3.8-flash", "label": "Gemini 3.8 Flash (APInex Free)"},
    {"id": "free/kimi-k3", "label": "Kimi K3 (APInex Free)"},
    {"id": "free/deepseek-v4-pro-0813", "label": "DeepSeek V4 Pro (APInex Free)"},
    {"id": "free/deepseek-v4.1-flash", "label": "DeepSeek V4.1 Flash (APInex Free)"},
    {"id": "free/claude-sonnet-4.6", "label": "Claude Sonnet 4.6 (APInex Free)"},
    {"id": "free/claude-opus-4.6", "label": "Claude Opus 4.6 (APInex Free)"},
    {"id": "deepseek-chat", "label": "DeepSeek V3 Chat (Direct Official API)"},
    {"id": "deepseek-reasoner", "label": "DeepSeek R1 Reasoner (Direct Official API)"},
    {"id": "codex-cli", "label": "Codex Pro CLI (Local ChatGPT Pro Full Access)"},
    {"id": "codex:o3-mini", "label": "Codex Pro CLI (o3-mini Reasoning)"},
    {"id": "claude-cli", "label": "Claude Code CLI (Local Subscription)"},
]


def load_env_value(name: str, default: str = "") -> str:
    val = os.environ.get(name)
    if val:
        return val
    candidates = [
        os.path.join(os.getcwd(), ".env"),
        os.path.expanduser("~/.gemini/config/.env"),
        os.path.expanduser("~/.env"),
        "/Users/nishant/Documents/gravity_work/gravity_1/.env",
    ]
    for env_path in candidates:
        if not os.path.exists(env_path):
            continue
        try:
            with open(env_path, "r", encoding="utf-8") as f:
                for raw_line in f:
                    line = raw_line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    if k.strip() == name:
                        v = v.strip()
                        if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
                            v = v[1:-1]
                        if v:
                            return v
        except Exception:
            pass
    return default


def resolve_binary(env_name: str, default_path: str, fallback_cmd: str) -> Optional[str]:
    explicit = os.environ.get(env_name)
    if explicit and os.path.isfile(explicit) and os.access(explicit, os.X_OK):
        return explicit
    if os.path.isfile(default_path) and os.access(default_path, os.X_OK):
        return default_path
    return shutil.which(fallback_cmd)


def load_cooldowns() -> Dict[str, float]:
    try:
        with open(COOLDOWN_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            now = time.time()
            return {k: v for k, v in data.items() if isinstance(v, (int, float)) and v > now}
    except Exception:
        return {}


def save_cooldown(model: str, seconds: int = 30) -> None:
    data = load_cooldowns()
    data[model] = time.time() + seconds
    try:
        with open(COOLDOWN_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception:
        pass


def fetch_live_models() -> List[Dict[str, str]]:
    seen = {m["id"] for m in STATIC_MODELS}
    merged = list(STATIC_MODELS)
    api_key = load_env_value("APINEX_API_KEY")
    base_url = load_env_value("APINEX_BASE_URL", DEFAULT_APINEX_BASE).rstrip("/")
    if not api_key:
        return merged
    try:
        req = urllib.request.Request(
            f"{base_url}/models",
            headers={"Authorization": f"Bearer {api_key}", "User-Agent": "Paperclip-MultiBridge/1.0"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        for item in payload.get("data", []):
            mid = item.get("id")
            if isinstance(mid, str) and mid and mid not in seen:
                seen.add(mid)
                tier = "APInex Free" if mid.startswith("free/") else "APInex"
                merged.append({"id": mid, "label": f"{mid} ({tier})"})
    except Exception:
        pass
    return merged


def run_check() -> Dict[str, Any]:
    apx_key = load_env_value("APINEX_API_KEY")
    ds_key = load_env_value("DEEPSEEK_API_KEY")
    codex_bin = resolve_binary("CODEX_PATH", DEFAULT_CODEX_PATH, "codex")
    claude_bin = resolve_binary("CLAUDE_PATH", DEFAULT_CLAUDE_PATH, "claude")
    return {
        "python": sys.version.split()[0],
        "apinexConfigured": bool(apx_key),
        "apinexBaseUrl": load_env_value("APINEX_BASE_URL", DEFAULT_APINEX_BASE),
        "deepseekConfigured": bool(ds_key),
        "codexBinary": codex_bin,
        "claudeBinary": claude_bin,
        "ready": bool(apx_key or ds_key or codex_bin or claude_bin),
    }


def make_openai_compat_request(
    url: str,
    api_key: str,
    model: str,
    prompt: str,
    system_prompt: Optional[str],
    max_tokens: int,
    temperature: float,
    timeout: int,
) -> Dict[str, Any]:
    cooldowns = load_cooldowns()
    if model in cooldowns:
        wait_left = max(1, int(cooldowns[model] - time.time()))
        return {
            "content": None,
            "usage": {},
            "error": f"CircuitBreakerActive: {model} on cooldown for {wait_left}s after HTTP 429",
        }

    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "Paperclip-MultiBridge/1.0",
        },
        data=json.dumps(payload).encode("utf-8"),
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        content = (message.get("content") or "").strip()
        usage = data.get("usage") or {}
        return {"content": content, "usage": usage, "error": None}
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        if e.code == 429:
            save_cooldown(model, 30)
        return {"content": None, "usage": {}, "error": f"HTTP {e.code}: {body[:500]}"}
    except Exception as e:
        return {"content": None, "usage": {}, "error": str(e)}


def run_codex(
    prompt: str,
    model: Optional[str],
    reasoning_effort: Optional[str],
    cwd: Optional[str],
    full_access: bool,
    timeout: int,
) -> Dict[str, Any]:
    codex_bin = resolve_binary("CODEX_PATH", DEFAULT_CODEX_PATH, "codex")
    if not codex_bin:
        return {"exitCode": 1, "error": "codex CLI binary not found", "content": "", "provider": "codex-cli", "model": model or "codex-cli"}

    with tempfile.NamedTemporaryFile(mode="r+", delete=False, suffix=".txt") as tf:
        temp_out = tf.name

    try:
        cmd = [codex_bin, "exec", "--color", "never", "--skip-git-repo-check", "--ephemeral"]
        if full_access:
            cmd.append("--dangerously-bypass-approvals-and-sandbox")
        else:
            cmd.extend(["-s", "read-only"])
        cmd.extend(["-o", temp_out])
        if model:
            cmd.extend(["-m", model])
        if reasoning_effort:
            cmd.extend(["-c", f'model_reasoning_effort="{reasoning_effort}"'])
        if cwd and os.path.isdir(cwd):
            cmd.extend(["-C", cwd])
        cmd.append(prompt)

        env = os.environ.copy()
        if "/usr/local/bin" not in env.get("PATH", ""):
            env["PATH"] = f"/usr/local/bin:{env.get('PATH', '')}"

        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, env=env)
        output_text = ""
        if os.path.exists(temp_out):
            with open(temp_out, "r", encoding="utf-8", errors="replace") as f:
                output_text = f.read().strip()
        if not output_text:
            output_text = proc.stdout.strip()
        if proc.returncode != 0 and not output_text:
            return {
                "exitCode": proc.returncode,
                "error": proc.stderr.strip() or f"Codex exited with code {proc.returncode}",
                "content": "",
                "provider": "openai",
                "biller": "chatgpt",
                "billingType": "subscription",
                "model": model or "codex-cli",
            }
        return {
            "exitCode": proc.returncode,
            "error": None if proc.returncode == 0 else proc.stderr.strip(),
            "content": output_text,
            "provider": "openai",
            "biller": "chatgpt",
            "billingType": "subscription",
            "model": model or "codex-cli",
            "usage": {"inputTokens": 0, "outputTokens": 0},
            "costUsd": 0.0,
        }
    except subprocess.TimeoutExpired:
        return {"exitCode": 124, "error": f"Codex timed out after {timeout}s", "content": "", "provider": "openai", "model": model or "codex-cli"}
    finally:
        if os.path.exists(temp_out):
            try:
                os.remove(temp_out)
            except OSError:
                pass


def run_claude(
    prompt: str,
    model: Optional[str],
    cwd: Optional[str],
    full_access: bool,
    timeout: int,
) -> Dict[str, Any]:
    claude_bin = resolve_binary("CLAUDE_PATH", DEFAULT_CLAUDE_PATH, "claude")
    if not claude_bin:
        return {"exitCode": 1, "error": "claude CLI binary not found", "content": "", "provider": "anthropic", "model": model or "claude-cli"}

    cmd = [claude_bin, "-p", "--output-format", "text"]
    if full_access:
        cmd.append("--dangerously-skip-permissions")
    if model:
        cmd.extend(["--model", model])
    cmd.append(prompt)

    proc = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=cwd if cwd and os.path.isdir(cwd) else None,
    )
    output_text = proc.stdout.strip()
    if proc.returncode != 0 and not output_text:
        return {
            "exitCode": proc.returncode,
            "error": proc.stderr.strip() or f"Claude exited with code {proc.returncode}",
            "content": "",
            "provider": "anthropic",
            "biller": "anthropic",
            "billingType": "subscription",
            "model": model or "claude-cli",
        }
    return {
        "exitCode": proc.returncode,
        "error": None if proc.returncode == 0 else proc.stderr.strip(),
        "content": output_text,
        "provider": "anthropic",
        "biller": "anthropic",
        "billingType": "subscription",
        "model": model or "claude-cli",
        "usage": {"inputTokens": 0, "outputTokens": 0},
        "costUsd": 0.0,
    }


def build_paperclip_system_prompt(base_system: str) -> str:
    extras = []
    for key in (
        "PAPERCLIP_AGENT_ID",
        "PAPERCLIP_COMPANY_ID",
        "PAPERCLIP_TASK_ID",
        "PAPERCLIP_RUN_ID",
        "PAPERCLIP_API_URL",
        "PAPERCLIP_WORKSPACE_CWD",
    ):
        val = os.environ.get(key)
        if val:
            extras.append(f"{key}={val}")
    if not extras:
        return base_system
    return f"{base_system}\n\nPaperclip Runtime Context:\n" + "\n".join(extras)


def execute_prompt(
    prompt: str,
    model: str,
    system_prompt: str,
    allow_paid_fallback: bool,
    max_tokens: int,
    temperature: float,
    timeout: int,
    cwd: Optional[str],
    full_access: bool,
    reasoning_effort: Optional[str],
) -> Dict[str, Any]:
    effective_system = build_paperclip_system_prompt(system_prompt)
    selected = (model or "auto/coding").strip()

    # 1. Local Codex CLI
    if selected == "codex-cli" or selected.startswith("codex:"):
        codex_model = None if selected == "codex-cli" else selected.split(":", 1)[1].strip()
        full_prompt = f"{effective_system}\n\n{prompt}" if effective_system else prompt
        return run_codex(full_prompt, codex_model, reasoning_effort, cwd, full_access, timeout)

    # 2. Local Claude CLI
    if selected == "claude-cli" or selected.startswith("claude:"):
        claude_model = None if selected == "claude-cli" else selected.split(":", 1)[1].strip()
        full_prompt = f"{effective_system}\n\n{prompt}" if effective_system else prompt
        return run_claude(full_prompt, claude_model, cwd, full_access, timeout)

    apx_key = load_env_value("APINEX_API_KEY")
    apx_base = load_env_value("APINEX_BASE_URL", DEFAULT_APINEX_BASE).rstrip("/") + "/chat/completions"
    ds_key = load_env_value("DEEPSEEK_API_KEY")
    ds_base = load_env_value("DEEPSEEK_BASE_URL", DEFAULT_DEEPSEEK_BASE).rstrip("/") + "/chat/completions"

    # 3. Direct Official DeepSeek API
    if selected in ("deepseek-chat", "deepseek-reasoner"):
        if not ds_key:
            return {"exitCode": 1, "error": "DEEPSEEK_API_KEY not found", "content": "", "provider": "deepseek", "model": selected}
        res = make_openai_compat_request(ds_base, ds_key, selected, prompt, effective_system, max_tokens, temperature, timeout)
        if res["error"]:
            return {"exitCode": 1, "error": res["error"], "content": "", "provider": "deepseek", "model": selected}
        u = res["usage"]
        return {
            "exitCode": 0,
            "error": None,
            "content": res["content"],
            "provider": "deepseek",
            "biller": "deepseek",
            "billingType": "api",
            "model": selected,
            "usage": {
                "inputTokens": int(u.get("prompt_tokens", 0) or 0),
                "outputTokens": int(u.get("completion_tokens", 0) or 0),
            },
            "costUsd": 0.0,
        }

    # 4. Auto-Routing or Explicit APInex Model
    if selected in AUTO_ROUTES:
        primary, secondary, ds_backup = AUTO_ROUTES[selected]
        candidates = [(apx_base, apx_key, primary, "apinex", "credits"), (apx_base, apx_key, secondary, "apinex", "credits")]
        if allow_paid_fallback and ds_key and ds_backup:
            candidates.append((ds_base, ds_key, ds_backup, "deepseek", "api"))
    else:
        candidates = [(apx_base, apx_key, selected, "apinex", "credits")]
        if allow_paid_fallback and ds_key:
            candidates.append((ds_base, ds_key, "deepseek-chat", "deepseek", "api"))

    errors: List[str] = []
    for idx, (url, key, cand_model, provider, billing_type) in enumerate(candidates):
        if not key:
            errors.append(f"{provider}: API key missing for {cand_model}")
            continue
        sys.stderr.write(f"[multibridge] Attempt {idx + 1}: {cand_model} ({provider})\n")
        sys.stderr.flush()
        res = make_openai_compat_request(url, key, cand_model, prompt, effective_system, max_tokens, temperature, timeout)
        if not res["error"]:
            u = res["usage"]
            return {
                "exitCode": 0,
                "error": None,
                "content": res["content"],
                "provider": provider,
                "biller": provider,
                "billingType": billing_type,
                "model": cand_model,
                "usage": {
                    "inputTokens": int(u.get("prompt_tokens", 0) or 0),
                    "outputTokens": int(u.get("completion_tokens", 0) or 0),
                },
                "costUsd": 0.0,
                "routeTrail": errors + [f"succeeded:{cand_model}"],
            }
        errors.append(f"{cand_model}: {res['error']}")
        if idx + 1 < len(candidates):
            time.sleep(0.5)

    return {
        "exitCode": 1,
        "error": " | ".join(errors) or "All configured routes failed",
        "content": "",
        "provider": "apinex",
        "model": selected,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="HIVEBrain Multi-Bridge Runner for Paperclip")
    parser.add_argument("--check", action="store_true", help="Verify keys and local CLIs")
    parser.add_argument("--list-models", action="store_true", help="List available models as JSON")
    parser.add_argument("--model", default=os.environ.get("MULTIBRIDGE_MODEL", "auto/coding"))
    parser.add_argument("--system-prompt", default=os.environ.get("MULTIBRIDGE_SYSTEM_PROMPT", "You are an elite autonomous engineer executing a Paperclip company task. Respond concisely with concrete actions and verified results."))
    parser.add_argument("--prompt", default=None)
    parser.add_argument("--prompt-file", default=None)
    parser.add_argument("--cwd", default=os.environ.get("PAPERCLIP_WORKSPACE_CWD") or os.getcwd())
    parser.add_argument("--allow-paid-fallback", action="store_true", default=os.environ.get("MULTIBRIDGE_ALLOW_PAID_FALLBACK", "").lower() in ("1", "true", "yes"))
    parser.add_argument("--full-access", action="store_true", default=True)
    parser.add_argument("--read-only", action="store_true")
    parser.add_argument("--reasoning-effort", default=os.environ.get("MULTIBRIDGE_REASONING_EFFORT"))
    parser.add_argument("--max-tokens", type=int, default=int(os.environ.get("MULTIBRIDGE_MAX_TOKENS", "4096")))
    parser.add_argument("--temperature", type=float, default=float(os.environ.get("MULTIBRIDGE_TEMPERATURE", "0.4")))
    parser.add_argument("--timeout", type=int, default=int(os.environ.get("MULTIBRIDGE_TIMEOUT_SEC", "180")))
    parser.add_argument("--json-result-file", default=None)

    args = parser.parse_args()

    if args.check:
        info = run_check()
        print(json.dumps(info, indent=2))
        return 0 if info["ready"] else 1

    if args.list_models:
        print(json.dumps(fetch_live_models()))
        return 0

    prompt_text = args.prompt
    if not prompt_text and args.prompt_file:
        with open(args.prompt_file, "r", encoding="utf-8") as f:
            prompt_text = f.read()
    if not prompt_text and not sys.stdin.isatty():
        prompt_text = sys.stdin.read()
    if not prompt_text or not prompt_text.strip():
        sys.stderr.write("[multibridge] Error: empty prompt\n")
        return 1

    result = execute_prompt(
        prompt=prompt_text.strip(),
        model=args.model,
        system_prompt=args.system_prompt,
        allow_paid_fallback=args.allow_paid_fallback,
        max_tokens=args.max_tokens,
        temperature=args.temperature,
        timeout=args.timeout,
        cwd=args.cwd,
        full_access=not args.read_only,
        reasoning_effort=args.reasoning_effort,
    )

    if args.json_result_file:
        try:
            with open(args.json_result_file, "w", encoding="utf-8") as jf:
                json.dump(result, jf)
        except Exception as exc:
            sys.stderr.write(f"[multibridge] Failed writing result JSON: {exc}\n")

    if result.get("content"):
        sys.stdout.write(result["content"] + "\n")
        sys.stdout.flush()

    if result.get("error"):
        sys.stderr.write(f"[multibridge] {result['error']}\n")
        sys.stderr.flush()

    return int(result.get("exitCode", 0) or 0)


if __name__ == "__main__":
    sys.exit(main())

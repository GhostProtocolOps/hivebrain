# Paperclip Multi-Bridge Adapter (`multibridge_local`)

Native Paperclip.ai External Server Adapter (`createServerAdapter()`) and standalone CLI wrapper (`multibridge-agent`) bridging Paperclip agents to the HIVEBrain multi-model fleet:

- **Tier 1 (APInex Free First + 429 Circuit Breaker)**: `auto/coding`, `auto/reasoning`, `auto/schema`, `auto/long_context`, `auto/general`, `free/qwen-3.8-max`, `free/gpt-6-luna`, `free/gemini-4-hydrogen`, `free/gemini-3.8-flash`, `free/kimi-k3`, `free/deepseek-v4-pro-0813`, `free/deepseek-v4.1-flash`, `free/claude-sonnet-4.6`, `free/claude-opus-4.6`
- **Tier 2 (Direct Official DeepSeek API)**: `deepseek-chat`, `deepseek-reasoner`
- **Local Full-Access CLIs**: `codex-cli` (`/usr/local/bin/codex`), `claude-cli` (`~/.local/bin/claude`)

## Installed Locations
- Canonical source in repo: `HIVEBrain/adapters/paperclip-multibridge/`
- Paperclip plugin runtime copy: `~/.paperclip/adapter-plugins/paperclip-multibridge/` (registered in `~/.paperclip/adapter-plugins.json` to avoid macOS TCC `~/Documents` restrictions for background daemons)
- Standalone CLI symlink: `~/.local/bin/multibridge-agent`

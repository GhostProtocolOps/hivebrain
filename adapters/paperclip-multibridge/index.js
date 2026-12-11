/**
 * Paperclip External Server Adapter: HIVEBrain Multi-Bridge (`multibridge_local`)
 *
 * Integrates Paperclip.ai agents with the same multi-model AI stack used by Antigravity:
 * - Tier 1 (Free First via APInex): Qwen 3.8 Max, GPT-6 Luna, Gemini 4 Hydrogen,
 *   Gemini 3.8 Flash, Kimi K3, DeepSeek V4 Pro, DeepSeek V4.1 Flash, Claude 4.6
 * - Auto-Routing with 429 Circuit Breaker: auto/coding, auto/reasoning, auto/schema, auto/long_context
 * - Tier 2 (Direct Official DeepSeek API): deepseek-chat, deepseek-reasoner
 * - Local Full-Access CLIs: codex-cli, claude-cli
 */

import { execFile, spawn } from "node:child_process";
import fs from "node:fs/promises";
import { existsSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { promisify } from "node:util";

const execFileAsync = promisify(execFile);
const __moduleDir = path.dirname(fileURLToPath(import.meta.url));
const RUNNER_PATH = path.join(__moduleDir, "runner.py");

export const type = "multibridge_local";
export const label = "HIVEBrain Multi-Bridge (Qwen / GPT-6 / Gemini / DeepSeek / Codex)";

export const models = [
  { id: "auto/coding", label: "Auto: Coding (Qwen 3.8 Max -> DeepSeek V4.1 Flash)" },
  { id: "auto/reasoning", label: "Auto: Reasoning (DeepSeek V4 Pro -> Qwen 3.8 Max)" },
  { id: "auto/schema", label: "Auto: Schema & JSON (GPT-6 Luna -> Qwen 3.8 Max)" },
  { id: "auto/long_context", label: "Auto: Long Context (Gemini 4 Hydrogen -> Kimi K3)" },
  { id: "auto/general", label: "Auto: General (Gemini 3.8 Flash -> DeepSeek V4.1 Flash)" },
  { id: "free/qwen-3.8-max", label: "Qwen 3.8 Max (APInex Free)" },
  { id: "free/gpt-6-luna", label: "GPT-6 Luna (APInex Free)" },
  { id: "free/gemini-4-hydrogen", label: "Gemini 4 Hydrogen (APInex Free)" },
  { id: "free/gemini-3.8-flash", label: "Gemini 3.8 Flash (APInex Free)" },
  { id: "free/kimi-k3", label: "Kimi K3 (APInex Free)" },
  { id: "free/deepseek-v4-pro-0813", label: "DeepSeek V4 Pro (APInex Free)" },
  { id: "free/deepseek-v4.1-flash", label: "DeepSeek V4.1 Flash (APInex Free)" },
  { id: "free/claude-sonnet-4.6", label: "Claude Sonnet 4.6 (APInex Free)" },
  { id: "free/claude-opus-4.6", label: "Claude Opus 4.6 (APInex Free)" },
  { id: "deepseek-chat", label: "DeepSeek V3 Chat (Direct Official API)" },
  { id: "deepseek-reasoner", label: "DeepSeek R1 Reasoner (Direct Official API)" },
  { id: "codex-cli", label: "Codex Pro CLI (Local ChatGPT Pro Full Access)" },
  { id: "codex:o3-mini", label: "Codex Pro CLI (o3-mini Reasoning)" },
  { id: "claude-cli", label: "Claude Code CLI (Local Subscription)" },
];

export const agentConfigurationDoc = `# multibridge_local agent configuration

Adapter: multibridge_local (HIVEBrain Multi-Bridge)

Routes Paperclip agent heartbeats across the unified HIVEBrain multi-model fleet:
- **Tier 1 (Free First via APInex)**: \`free/qwen-3.8-max\`, \`free/gpt-6-luna\`, \`free/gemini-4-hydrogen\`, \`free/kimi-k3\`, \`free/deepseek-v4-pro-0813\`, \`free/deepseek-v4.1-flash\`
- **Auto-Routing + 429 Circuit Breaker**: \`auto/coding\`, \`auto/reasoning\`, \`auto/schema\`, \`auto/long_context\`, \`auto/general\`
- **Tier 2 (Direct Official DeepSeek API)**: \`deepseek-chat\`, \`deepseek-reasoner\`
- **Local Full-Access CLIs**: \`codex-cli\` (ChatGPT Pro), \`claude-cli\` (Claude Code)

Core fields:
- model (string, optional): Model or auto-route ID (default: \`auto/coding\`)
- allowPaidFallback (boolean, optional): Allow falling back to paid Direct DeepSeek API if all free models hit 429 (default: \`false\`)
- systemPrompt (string, optional): Persona / system instructions
- cwd (string, optional): Working directory for local CLI runs
- instructionsFilePath (string, optional): Markdown file prepended to agent prompt
- promptTemplate (string, optional): Custom prompt template with \`{{variable}}\` placeholders
- timeoutSec (number, optional): Timeout in seconds (default: \`180\`)
- maxTokens (number, optional): Max output tokens (default: \`4096\`)
- fullAccess (boolean, optional): Enable full workspace access for \`codex-cli\` / \`claude-cli\` (default: \`true\`)
`;

let _serverUtilsPromise = null;
async function getPaperclipServerUtils() {
  if (!_serverUtilsPromise) {
    _serverUtilsPromise = (async () => {
      const candidates = [
        "@paperclipai/adapter-utils/server-utils",
        path.join(os.homedir(), ".local/opt/paperclip/node_modules/@paperclipai/adapter-utils/dist/server-utils.js"),
      ];
      for (const candidate of candidates) {
        try {
          const target = candidate.startsWith("/") ? pathToFileURL(candidate).href : candidate;
          return await import(target);
        } catch {
          // Try next candidate
        }
      }
      return null;
    })();
  }
  return _serverUtilsPromise;
}

function asString(val, fallback = "") {
  return typeof val === "string" && val.trim().length > 0 ? val.trim() : fallback;
}

function asNumber(val, fallback = 0) {
  return typeof val === "number" && Number.isFinite(val) ? val : fallback;
}

function asBoolean(val, fallback = false) {
  return typeof val === "boolean" ? val : fallback;
}

function parseObject(val) {
  return val && typeof val === "object" && !Array.isArray(val) ? val : {};
}

function resolvePythonBin() {
  for (const candidate of [
    "/usr/local/opt/python@3/libexec/bin/python3",
    "/usr/local/bin/python3",
    "/usr/bin/python3",
    "python3",
  ]) {
    if (candidate === "python3" || existsSync(candidate)) {
      return candidate;
    }
  }
  return "python3";
}

function fallbackBuildPaperclipEnv(agent) {
  const host = process.env.PAPERCLIP_LISTEN_HOST ?? process.env.HOST ?? "127.0.0.1";
  const port = process.env.PAPERCLIP_LISTEN_PORT ?? process.env.PORT ?? "3100";
  return {
    PAPERCLIP_AGENT_ID: agent.id,
    PAPERCLIP_COMPANY_ID: agent.companyId,
    PAPERCLIP_API_URL: process.env.PAPERCLIP_API_URL ?? `http://${host === "0.0.0.0" ? "127.0.0.1" : host}:${port}`,
  };
}

function renderSimpleTemplate(template, data) {
  return template.replace(/{{\s*([a-zA-Z0-9_.-]+)\s*}}/g, (_, keyPath) => {
    let cur = data;
    for (const part of keyPath.split(".")) {
      if (!cur || typeof cur !== "object") return "";
      cur = cur[part];
    }
    if (cur === null || cur === undefined) return "";
    return typeof cur === "string" ? cur : JSON.stringify(cur);
  });
}

export const sessionCodec = {
  deserialize(raw) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
    const sessionId = asString(raw.sessionId || raw.session_id, "");
    return sessionId ? { sessionId } : null;
  },
  serialize(params) {
    if (!params) return null;
    const sessionId = asString(params.sessionId || params.session_id, "");
    return sessionId ? { sessionId } : null;
  },
  getDisplayId(params) {
    if (!params) return null;
    return asString(params.sessionId || params.session_id, "") || null;
  },
};

export function getConfigSchema() {
  return {
    fields: [
      {
        key: "model",
        label: "Model / Route",
        type: "select",
        default: "auto/coding",
        options: models.map((m) => ({ value: m.id, label: m.label })),
        hint: "Select an auto-router, APInex free model, Direct DeepSeek API, or local Codex/Claude CLI.",
      },
      {
        key: "allowPaidFallback",
        label: "Allow Paid DeepSeek Fallback",
        type: "toggle",
        default: false,
        hint: "When enabled, auto-routes fall back to official paid DeepSeek API if free tier hits 429.",
      },
      {
        key: "systemPrompt",
        label: "System Prompt",
        type: "textarea",
        hint: "Optional role/persona instructions injected into model calls.",
      },
      {
        key: "cwd",
        label: "Working Directory",
        type: "text",
        hint: "Optional workspace directory for local CLI tools and task context.",
      },
      {
        key: "timeoutSec",
        label: "Timeout (seconds)",
        type: "number",
        default: 180,
      },
      {
        key: "maxTokens",
        label: "Max Output Tokens",
        type: "number",
        default: 4096,
      },
      {
        key: "fullAccess",
        label: "Full Workspace Access (Local CLIs)",
        type: "toggle",
        default: true,
        hint: "Grants local codex-cli / claude-cli full workspace permissions.",
      },
      {
        key: "reasoningEffort",
        label: "Reasoning Effort (Codex CLI)",
        type: "select",
        default: "medium",
        options: [
          { value: "low", label: "Low" },
          { value: "medium", label: "Medium" },
          { value: "high", label: "High" },
        ],
      },
      {
        key: "promptTemplate",
        label: "Prompt Template",
        type: "textarea",
        hint: "Optional custom prompt template using {{variable}} placeholders.",
      },
    ],
  };
}

export async function listModels() {
  try {
    const { stdout } = await execFileAsync(resolvePythonBin(), [RUNNER_PATH, "--list-models"], {
      timeout: 10_000,
    });
    const parsed = JSON.parse(stdout);
    if (Array.isArray(parsed) && parsed.length > 0) return parsed;
  } catch {
    // Fall back to static catalog
  }
  return models;
}

export async function testEnvironment(ctx) {
  const checks = [];
  const config = parseObject(ctx?.config);
  const cwd = asString(config.cwd, process.cwd());
  const pythonBin = resolvePythonBin();

  if (!existsSync(RUNNER_PATH)) {
    checks.push({
      code: "multibridge_runner_missing",
      level: "error",
      message: `Runner script missing at ${RUNNER_PATH}`,
    });
  } else {
    checks.push({
      code: "multibridge_runner_found",
      level: "info",
      message: `Multi-Bridge runner ready: ${RUNNER_PATH}`,
    });
  }

  try {
    await fs.access(cwd);
    checks.push({
      code: "multibridge_cwd_valid",
      level: "info",
      message: `Working directory is accessible: ${cwd}`,
    });
  } catch {
    checks.push({
      code: "multibridge_cwd_invalid",
      level: "error",
      message: `Working directory does not exist: ${cwd}`,
    });
  }

  try {
    const { stdout } = await execFileAsync(pythonBin, [RUNNER_PATH, "--check"], { timeout: 10_000 });
    const info = JSON.parse(stdout);
    checks.push({
      code: info.apinexConfigured ? "apinex_key_ok" : "apinex_key_missing",
      level: info.apinexConfigured ? "info" : "warn",
      message: info.apinexConfigured
        ? `APInex free-tier fleet configured (${info.apinexBaseUrl})`
        : "APINEX_API_KEY not found in ~/.gemini/config/.env",
    });
    checks.push({
      code: info.deepseekConfigured ? "deepseek_key_ok" : "deepseek_key_missing",
      level: info.deepseekConfigured ? "info" : "warn",
      message: info.deepseekConfigured
        ? "Direct Official DeepSeek API key configured"
        : "DEEPSEEK_API_KEY not found",
    });
    checks.push({
      code: info.codexBinary ? "codex_cli_ok" : "codex_cli_missing",
      level: info.codexBinary ? "info" : "warn",
      message: info.codexBinary ? `Codex CLI ready: ${info.codexBinary}` : "Codex CLI not found",
    });
    checks.push({
      code: info.claudeBinary ? "claude_cli_ok" : "claude_cli_missing",
      level: "info",
      message: info.claudeBinary ? `Claude CLI ready: ${info.claudeBinary}` : "Claude CLI not installed (optional)",
    });
  } catch (err) {
    checks.push({
      code: "multibridge_probe_failed",
      level: "error",
      message: err instanceof Error ? err.message : String(err),
    });
  }

  const hasError = checks.some((c) => c.level === "error");
  const hasWarn = checks.some((c) => c.level === "warn");
  return {
    adapterType: ctx?.adapterType || type,
    status: hasError ? "fail" : hasWarn ? "warn" : "pass",
    checks,
    testedAt: new Date().toISOString(),
  };
}

export async function execute(ctx) {
  const { runId, agent, config: rawConfig, context: rawContext, onLog, onMeta, onSpawn, authToken, signal } = ctx;
  const config = parseObject(rawConfig);
  const context = parseObject(rawContext);
  const serverUtils = await getPaperclipServerUtils();

  const model = asString(config.model, "auto/coding");
  const allowPaidFallback = asBoolean(config.allowPaidFallback, false);
  const fullAccess = config.fullAccess !== false;
  const timeoutSec = Math.max(10, asNumber(config.timeoutSec, 180));
  const graceSec = Math.max(1, asNumber(config.graceSec, 10));
  const maxTokens = Math.max(256, asNumber(config.maxTokens, 4096));
  const reasoningEffort = asString(config.reasoningEffort, "");

  const workspaceContext = parseObject(context.paperclipWorkspace);
  const workspaceCwd = asString(workspaceContext.cwd, "");
  const configuredCwd = asString(config.cwd, "");
  const cwd = workspaceCwd || configuredCwd || process.cwd();
  await fs.mkdir(cwd, { recursive: true }).catch(() => {});

  const baseEnv = serverUtils?.buildPaperclipEnv
    ? serverUtils.buildPaperclipEnv(agent, ctx.agentIdentity)
    : fallbackBuildPaperclipEnv(agent);
  const toolsEnv = serverUtils?.buildRuntimeToolsEnv
    ? serverUtils.buildRuntimeToolsEnv(ctx.runtimeTools)
    : {};

  const env = {
    ...process.env,
    ...baseEnv,
    ...toolsEnv,
    PAPERCLIP_RUN_ID: runId,
    PAPERCLIP_WORKSPACE_CWD: cwd,
  };
  if (authToken) {
    env.PAPERCLIP_API_KEY = authToken;
  }
  const wakeTaskId = asString(context.taskId || context.issueId, "");
  if (wakeTaskId) {
    env.PAPERCLIP_TASK_ID = wakeTaskId;
  }

  const envConfig = parseObject(config.env);
  for (const [k, v] of Object.entries(envConfig)) {
    if (typeof v === "string" && !k.startsWith("PAPERCLIP_API_KEY")) {
      env[k] = v;
    }
  }

  // Render instructions + prompt using Paperclip's prompt sections when available
  let instructionsText = "";
  const instructionsPath = asString(config.instructionsFilePath, "");
  if (instructionsPath && existsSync(instructionsPath)) {
    try {
      instructionsText = (await fs.readFile(instructionsPath, "utf-8")).trim();
    } catch {
      // Ignore unreadable instructions file
    }
  }

  const templateData = {
    agentId: agent.id,
    companyId: agent.companyId,
    runId,
    agent,
    context,
  };
  const defaultTemplate = context.conversationMode === true
    ? (serverUtils?.DEFAULT_PAPERCLIP_CONVERSATION_PROMPT_TEMPLATE || "Respond to the conversation message in context.")
    : (serverUtils?.DEFAULT_PAPERCLIP_AGENT_PROMPT_TEMPLATE ||
      "You are agent {{agent.id}} ({{agent.name}}). Continue your Paperclip work for run {{runId}}.");
  const promptTemplate = asString(config.promptTemplate, defaultTemplate);
  const renderedTemplate = serverUtils?.renderTemplate
    ? serverUtils.renderTemplate(promptTemplate, templateData)
    : renderSimpleTemplate(promptTemplate, templateData);

  const sections = serverUtils?.selectPaperclipPromptSections
    ? serverUtils.selectPaperclipPromptSections(context)
    : { taskContextNote: "", wakePrompt: "" };
  const wakeSections = [sections?.taskContextNote, sections?.wakePrompt]
    .map((s) => (typeof s === "string" ? s.trim() : ""))
    .filter(Boolean)
    .join("\n\n");
  const wakeSummary = !wakeSections && Object.keys(context).length > 0
    ? `Paperclip Context:\n${JSON.stringify(context, null, 2)}`
    : "";

  const promptParts = [instructionsText, renderedTemplate, wakeSections || wakeSummary].filter(Boolean);
  const finalPrompt = promptParts.join("\n\n");

  const tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), "paperclip-multibridge-"));
  const promptFile = path.join(tmpDir, "prompt.txt");
  const resultFile = path.join(tmpDir, "result.json");
  await fs.writeFile(promptFile, finalPrompt, "utf-8");

  const pythonBin = resolvePythonBin();
  const args = [
    RUNNER_PATH,
    "--model", model,
    "--prompt-file", promptFile,
    "--json-result-file", resultFile,
    "--cwd", cwd,
    "--max-tokens", String(maxTokens),
    "--timeout", String(timeoutSec),
  ];
  if (allowPaidFallback) args.push("--allow-paid-fallback");
  if (!fullAccess) args.push("--read-only");
  if (reasoningEffort) args.push("--reasoning-effort", reasoningEffort);
  const systemPrompt = asString(config.systemPrompt, "");
  if (systemPrompt) args.push("--system-prompt", systemPrompt);

  if (onMeta) {
    await onMeta({
      adapterType: type,
      command: pythonBin,
      cwd,
      commandArgs: args,
      promptMetrics: { promptChars: finalPrompt.length },
    });
  }

  let stdout = "";
  let stderr = "";
  let timedOut = false;

  try {
    const procResult = await new Promise((resolve) => {
      const child = spawn(pythonBin, args, { cwd, env, stdio: ["ignore", "pipe", "pipe"] });
      if (onSpawn && child.pid) {
        Promise.resolve(
          onSpawn({ pid: child.pid, processGroupId: null, startedAt: new Date().toISOString() })
        ).catch(() => {});
      }

      const timeoutTimer = setTimeout(() => {
        timedOut = true;
        child.kill("SIGTERM");
        setTimeout(() => {
          if (child.exitCode === null) child.kill("SIGKILL");
        }, graceSec * 1000).unref();
      }, timeoutSec * 1000);

      const onAbort = () => {
        child.kill("SIGTERM");
      };
      if (signal) {
        if (signal.aborted) child.kill("SIGTERM");
        else signal.addEventListener("abort", onAbort, { once: true });
      }

      child.stdout.on("data", (chunk) => {
        const text = chunk.toString("utf8");
        stdout += text;
        if (onLog) Promise.resolve(onLog("stdout", text)).catch(() => {});
      });
      child.stderr.on("data", (chunk) => {
        const text = chunk.toString("utf8");
        stderr += text;
        if (onLog) Promise.resolve(onLog("stderr", text)).catch(() => {});
      });
      child.on("close", (code, sig) => {
        clearTimeout(timeoutTimer);
        if (signal) signal.removeEventListener("abort", onAbort);
        resolve({ exitCode: code, signal: sig });
      });
      child.on("error", (err) => {
        clearTimeout(timeoutTimer);
        if (signal) signal.removeEventListener("abort", onAbort);
        stderr += `\n${err.message}`;
        resolve({ exitCode: 1, signal: null });
      });
    });

    let runnerMeta = null;
    try {
      const rawJson = await fs.readFile(resultFile, "utf-8");
      runnerMeta = JSON.parse(rawJson);
    } catch {
      runnerMeta = null;
    }

    const effectiveModel = runnerMeta?.model || model;
    const provider = runnerMeta?.provider || "apinex";
    const usage = runnerMeta?.usage || { inputTokens: 0, outputTokens: 0 };
    const content = runnerMeta?.content || stdout.trim();

    if (ctx.onUsage && runnerMeta) {
      await ctx.onUsage({
        usage,
        provider,
        biller: runnerMeta.biller || provider,
        model: effectiveModel,
        billingType: runnerMeta.billingType || "credits",
        costUsd: typeof runnerMeta.costUsd === "number" ? runnerMeta.costUsd : 0,
        complete: true,
      }).catch(() => {});
    }

    return {
      exitCode: procResult.exitCode,
      signal: procResult.signal,
      timedOut,
      errorMessage: timedOut
        ? `Timed out after ${timeoutSec}s`
        : procResult.exitCode !== 0
          ? runnerMeta?.error || stderr.trim() || `Exited with code ${procResult.exitCode}`
          : null,
      usage,
      provider,
      biller: runnerMeta?.biller || provider,
      model: effectiveModel,
      billingType: runnerMeta?.billingType || "credits",
      costUsd: typeof runnerMeta?.costUsd === "number" ? runnerMeta.costUsd : 0,
      summary: content ? content.slice(0, 500) : null,
      resultJson: {
        output: content,
        routeTrail: runnerMeta?.routeTrail || [],
      },
    };
  } finally {
    await fs.rm(tmpDir, { recursive: true, force: true }).catch(() => {});
  }
}

export function createServerAdapter() {
  return {
    type,
    execute,
    testEnvironment,
    sessionCodec,
    models,
    listModels,
    supportsLocalAgentJwt: true,
    supportsInstructionsBundle: true,
    instructionsPathKey: "instructionsFilePath",
    requiresMaterializedRuntimeSkills: false,
    runtimeToolDelivery: "environment",
    agentConfigurationDoc,
    getConfigSchema,
  };
}

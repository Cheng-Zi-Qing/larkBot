from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from jobs.settings import DEFAULT_DB_PATH as DEFAULT_JOBS_DB_PATH
from jobs.settings import DEFAULT_JOBS_FILE, load_settings
from jobs.settings import DEFAULT_LOG_DIR as DEFAULT_JOBS_LOG_DIR
from shared.result import Err

load_dotenv()

# --- LLM Provider ---
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "anthropic")  # anthropic | openai

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_BASE_URL = os.getenv("ANTHROPIC_BASE_URL", "")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "")

_DEFAULT_MODELS = {
    "anthropic": "claude-sonnet-5-5",
    "openai": "gpt-4o",
}
LLM_MODEL = os.getenv("LLM_MODEL", "") or _DEFAULT_MODELS.get(LLM_PROVIDER, "")
_OFFICIAL_CLAUDE = LLM_MODEL.startswith("claude") and not ANTHROPIC_BASE_URL
_DEFAULT_FAST_MODEL = "claude-haiku-5-5" if _OFFICIAL_CLAUDE else LLM_MODEL
LLM_FAST_MODEL = os.getenv("LLM_FAST_MODEL", "") or _DEFAULT_FAST_MODEL
LLM_PROMPT_CACHE = os.getenv("LLM_PROMPT_CACHE", "1") != "0"

PLANNING_PROMPT = (
    "你是一个任务规划器。根据用户消息判断是否需要调用工具。\n"
    "如果是简单问答（闲聊、知识问答等），直接回答，输出 JSON：\n"
    '{"type": "direct", "answer": "你的回答"}\n'
    "如果需要调用工具完成任务，输出执行计划 JSON：\n"
    '{"type": "plan", "steps": ["步骤1描述(附带具体目标，如URL/文件名/关键词)", "步骤2描述", ...]}\n'
    "步骤描述要具体，包含关键参数（文档链接、搜索词、表格名等）。\n"
    "只输出 JSON，不要输出其他内容。"
)

# --- Owner (only this open_id may talk to the bot) ---
OWNER_OPEN_ID = os.getenv("OWNER_OPEN_ID", "")

# --- Bot settings ---
MAX_HISTORY = int(os.getenv("MAX_HISTORY", "30"))
LOG_DIR = Path(os.getenv("LOG_DIR", "./logs"))
TOOL_TIMEOUT = int(os.getenv("TOOL_TIMEOUT", "30"))
DOC_READ_MAX_CHARS = int(os.getenv("DOC_READ_MAX_CHARS", "20000"))
PRD_TEMPLATE_DOC = os.getenv("PRD_TEMPLATE_DOC", "").strip()
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "1"))
MAX_AGENT_ROUNDS = int(os.getenv("MAX_AGENT_ROUNDS", "15"))
HOOKS_CUSTOM_DIR = Path(os.getenv("HOOKS_CUSTOM_DIR", "./hooks_custom"))
TOOLS_CUSTOM_DIR = Path(os.getenv("TOOLS_CUSTOM_DIR", "./tools_custom"))
PROJECT_ROOT = Path(__file__).resolve().parent
LOCAL_READ_ROOTS = tuple(
    Path(root.strip()).expanduser().resolve()
    for root in os.getenv("LOCAL_READ_ROOTS", "~").split(os.pathsep)
    if root.strip()
)
PERSONA_RULES_FILE = Path(os.getenv("PERSONA_RULES_FILE", "./personas_custom/rules.md"))

# --- Web Search ---
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")
EXA_API_KEY = os.getenv("EXA_API_KEY", "")

# --- Memory ---
LLM_SUMMARY_MODEL = os.getenv("LLM_SUMMARY_MODEL", "") or LLM_MODEL
SESSION_TIMEOUT_HOURS = int(os.getenv("SESSION_TIMEOUT_HOURS", "4"))
DB_PATH = os.getenv("DB_PATH", "./data/memory.db")
LOCAL_PRIVATE_PATHS = (
    PROJECT_ROOT / "data",
    PROJECT_ROOT / "logs",
    PROJECT_ROOT / ".env",
    Path(DB_PATH).resolve(),
    LOG_DIR.resolve(),
    Path(os.getenv("JOBS_FILE", DEFAULT_JOBS_FILE)).resolve(),
    Path(os.getenv("JOBS_DB_PATH", DEFAULT_JOBS_DB_PATH)).resolve(),
    Path(os.getenv("JOBS_LOG_DIR", DEFAULT_JOBS_LOG_DIR)).resolve(),
)

# --- Reflect ---
REFLECT_INTERVAL = int(os.getenv("REFLECT_INTERVAL", "3"))  # 每 N 步触发反思（0=禁用）
REFLECT_AFTER_PLAN = os.getenv("REFLECT_AFTER_PLAN", "true").lower() in ("true", "1", "yes")

# --- Embedding ---
EMBEDDING_API_KEY = os.getenv("EMBEDDING_API_KEY", "")  # Jina API key; empty = disabled
EMBEDDING_BASE_URL = os.getenv("EMBEDDING_BASE_URL", "https://api.jina.ai/v1/embeddings")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "jina-embeddings-v3")
EMBEDDING_DIM = int(os.getenv("EMBEDDING_DIM", "768"))

LOG_DIR.mkdir(parents=True, exist_ok=True)
Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)


def validate():
    if LLM_PROVIDER == "anthropic" and not ANTHROPIC_API_KEY:
        print("ERROR: LLM_PROVIDER=anthropic but ANTHROPIC_API_KEY is not set", file=sys.stderr)
        print("Run 'make init' to configure.", file=sys.stderr)
        sys.exit(1)
    if LLM_PROVIDER == "openai" and not OPENAI_API_KEY:
        print("ERROR: LLM_PROVIDER=openai but OPENAI_API_KEY is not set", file=sys.stderr)
        print("Run 'make init' to configure.", file=sys.stderr)
        sys.exit(1)
    if LLM_PROVIDER not in ("anthropic", "openai"):
        print(f"ERROR: Unknown LLM_PROVIDER: {LLM_PROVIDER}", file=sys.stderr)
        sys.exit(1)
    jobs_settings = load_settings(os.environ)
    if isinstance(jobs_settings, Err):
        print(f"ERROR: {jobs_settings.message}", file=sys.stderr)
        sys.exit(1)

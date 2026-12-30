import os
from pathlib import Path


APP_DIR = Path(os.getenv("LOCAL_DOC_AI_HOME", Path(__name__).resolve().parent.parent / "data"))
APP_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = Path(os.getenv("LOCAL_DOC_AI_DB", APP_DIR / "app.db"))
INDEX_PATH = Path(os.getenv("LOCAL_DOC_AI_INDEX", APP_DIR / "faiss.index"))
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3:4b-instruct-2507-q4_K_M")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "bge-small-en-v1.5")

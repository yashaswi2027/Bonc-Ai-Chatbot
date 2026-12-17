# BONC Network AI Chatbot (`bonc-ai-chatbot`)

Clean, standalone Python AI microservice designed to run smoothly on **< 6 GB RAM (`lite` profile)** and scale horizontally to **100,000+ users (`scale` profile)** without code changes.

## Architecture Highlights
- **Low-RAM `lite` Mode:** FastAPI + Ollama (`qwen3.5:2b` or `0.8b`) + FastEmbed ONNX (`bge-small-en-v1.5`, ~130 MB RAM, no PyTorch) + Qdrant embedded local storage + bounded in-memory TTL cache.
- **High-Scale `scale` Mode:** Stateless Gunicorn/Uvicorn workers + vLLM/Cloud LLM + Qdrant Cluster (`on_disk=True` mmap) + Redis shared session/FAQ cache + sliding-window rate limiting.
- **Fast Response Path:** `<1ms` guardrails -> `<10ms` FAQ/response cache -> `<1ms` fast-path router -> SSE token streaming.
- **Human-in-the-Loop:** Write actions (`RFQ`, `Profile Update`) pause and return a Confirmation Card until `/api/ai/chat/confirm-action` is called.

## Quick Start (Local `< 6 GB RAM`)
```powershell
cd d:\bonc-ai-chatbot
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env

# 1) Seed sample BONC knowledge into Qdrant
python scripts/seed_qdrant.py

# 2) Terminal 1: Start Mock .NET Server (port 9000)
uvicorn mock_backend.mock_dotnet:app --port 9000

# 3) Terminal 2: Start AI Chatbot API (port 8000)
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# 4) Terminal 3: Run automated benchmark
python evals/run_benchmark.py
```

## Production / .NET Handoff
1. Switch `BONC_DOTNET_BASE_URL` in `.env` from `http://127.0.0.1:9000` to live `.NET` API URL.
2. Set `APP_PROFILE=scale`, `QDRANT_MODE=server`, `CACHE_BACKEND=redis`, and point `LLM_BASE_URL` to your vLLM/GPU server.
3. Run `docker compose up -d --build`.

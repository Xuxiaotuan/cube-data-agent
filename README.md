# Cube Data Agent POC

Python + LangGraph + DeepSeek Flash + Cube + PostgreSQL.

## Local setup

```bash
conda activate xxt
python -m pip install -e '.[dev]'
docker compose up -d
pytest
```

The local secret belongs in `.env`; copy `.env.example` when setting up a new machine.

## Planned commands

```bash
docker compose logs -f cube
python -m app.cli smoke
uvicorn app.api:app --reload
```

The first runnable vertical slice is a sales query through Cube's REST API. The agent never connects to PostgreSQL directly.

## Architecture and real conversations

- [完整技术方案与真实对话示例](docs/data-agent-cube-poc-技术方案.md)
- [当前架构图](docs/assets/cube-data-agent-当前架构.png)
- [LangGraph 流程图](docs/assets/cube-data-agent-langgraph-流程图.png)

## Local services

| Service | Address | Purpose |
|---|---|---|
| PostgreSQL | `localhost:5432` | Source data |
| Cube API | `localhost:4000` | Semantic REST API |
| Cube Store | Docker-only | Production-mode Cube cache/queue |

## Role-based smoke test

The API defaults to an admin principal. To test the regional row filter, use ASCII region aliases:

```bash
curl -N -H 'x-role: regional_manager' -H 'x-region: south' \
  -H 'Content-Type: application/json' \
  -d '{"question":"按区域查询2026年7月销售额"}' \
  http://localhost:8000/threads/demo/messages
```

`south`, `east`, `north`, and `west` map to 华南、华东、华北和西部.

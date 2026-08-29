from __future__ import annotations

import argparse
import asyncio
import json

from app.auth import Principal, create_cube_token
from app.config import get_settings
from app.cube.catalog import SemanticCatalog
from app.cube.client import CubeClient
from app.cube.workflow import build_cube_data_workflow, default_july_plan


async def smoke() -> None:
    settings = get_settings()
    client = CubeClient(settings)
    with client.token_context(create_cube_token(settings, Principal("admin", None))):
        catalog = SemanticCatalog.from_meta(await client.get_meta())
        workflow = build_cube_data_workflow(
            llm=None,
            cube_client=client,
            catalog=catalog,
            planner=default_july_plan,
        )
        result = await workflow({"question": "7月销售额是多少？"})
    print(json.dumps({"answer": result["answer"], "evidence": result["evidence"]}, ensure_ascii=False, default=str))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["smoke"])
    args = parser.parse_args()
    if args.command == "smoke":
        asyncio.run(smoke())


if __name__ == "__main__":
    main()

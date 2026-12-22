"""Start both servers in one process (shared in-process push queue).

  python run.py            admin on 127.0.0.1:8000, public on 127.0.0.1:8001
Point your tunnel ONLY at 8001, e.g.  cloudflared tunnel --url http://127.0.0.1:8001
When hosted, the studio domain targets 8000 and the pass domain targets 8001.
"""
import asyncio
import os

import uvicorn

from app import load_copy
from app.main import admin_app, public_app


async def main() -> None:
    host = os.getenv("BIND_HOST", "127.0.0.1")  # 0.0.0.0 only inside a container
    servers = [
        uvicorn.Server(uvicorn.Config(admin_app, host=host, port=int(os.getenv("ADMIN_PORT", "8000")),
                                      log_level="info")),
        uvicorn.Server(uvicorn.Config(public_app, host=host, port=int(os.getenv("PUBLIC_PORT", "8001")),
                                      log_level="info", proxy_headers=True, forwarded_allow_ips="127.0.0.1")),
    ]
    await asyncio.gather(*(s.serve() for s in servers))


if __name__ == "__main__":
    load_copy.run()
    asyncio.run(main())

"""Serve deterministic real-page browser checks; no Cube, model or npm dependencies."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app.presentation import AnswerCard

ROOT = Path(__file__).resolve().parents[1]


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        content_type = "text/html; charset=utf-8"
        if path == "/":
            page = "\n".join(line for line in (ROOT / "app/static/index.html").read_text().splitlines()
                             if "fonts.googleapis.com" not in line and "fonts.gstatic.com" not in line)
            data = page.replace("</body>", '<script src="/checks.js" defer></script></body>').encode()
        elif path == "/matrix":
            data = ('<!doctype html><title>Browser regression matrix</title>'
                    '<h1>隔离浏览器回归 · 非真实业务数据</h1><div id="results"></div>'
                    '<script>addEventListener("message",e=>{if(e.origin!==location.origin)return;'
                    'const p=document.createElement("p");p.textContent=e.data;document.querySelector("#results").appendChild(p)})</script>'
                    + ''.join(f'<h2>{width}px</h2><iframe title="{width}px" src="/?width={width}" style="width:{width}px;height:844px;border:0"></iframe>'
                              for width in (320, 375, 414, 768, 1280))).encode()
        elif path == "/config":
            data = b"{}"
            content_type = "application/json"
        elif path == "/fixture-card":
            query = {"measures": ["sales.net_revenue"], "dimensions": ["sales.region"],
                     "timeDimensions": [{"dimension": "sales.order_date", "granularity": "week"}]}
            rows = [{"sales.region": "华南", "sales.order_date.week": "2026-07-06T00:00:00.000", "sales.net_revenue": 48020},
                    {"sales.region": "华南", "sales.order_date.week": "2026-06-29T00:00:00.000", "sales.net_revenue": 31180}]
            card = AnswerCard.from_state({"answer": "测试数据：统计结果可用，业务关联尚未验证。", "analysis_status": "partial",
                "cube_queries": [{"name": "main", "query": query}],
                "evidence_pack": {"result_sets": [{"query_id": "main", "rows": rows}]}})
            data = json.dumps(card.model_dump(mode="json")).encode()
            content_type = "application/json"
        elif path == "/checks.js":
            data = (ROOT / "tests/browser_presentation.js").read_bytes()
            content_type = "text/javascript"
        elif path.startswith("/static/") and "/" not in path.removeprefix("/static/"):
            file = ROOT / "app/static" / path.removeprefix("/static/")
            if not file.is_file():
                self.send_error(404)
                return
            data = file.read_bytes()
            content_type = "text/javascript" if file.suffix == ".js" else "text/css"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    print(f"Open http://127.0.0.1:{server.server_port}/matrix (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

"""本機預覽：模擬 Vercel，靜態檔來自 public/，/api/tool、/api/agent、/api/extract、/api/plan、/api/assist 走 Python 函式。

用法：python scripts/dev_server.py  → 打開 http://localhost:8000
"""
import importlib.util
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def load_handler(name: str):
    spec = importlib.util.spec_from_file_location(f"api_{name}", ROOT / "api" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.handler


APIS = {"/api/tool": load_handler("tool"), "/api/agent": load_handler("agent"), "/api/extract": load_handler("extract"),
        "/api/plan": load_handler("plan"),  # /api/plan：組員 V3（huanan.html）的單步 Bedrock Converse
        "/api/care": load_handler("care"),  # /api/care：照護引擎橋接（care_costs／care_pipeline），不呼叫 Bedrock
        "/api/assist": load_handler("assist")}  # /api/assist：V6 多模態健檢辨識／語意理解／智慧建檔（Vercel 以 api/*.py 自動路由）


class Dev(SimpleHTTPRequestHandler):
    _send = APIS["/api/tool"]._send  # 讓 api/ 的方法可以直接用在這個 handler 上

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT / "public"), **kw)

    def _route(self, method: str):
        h = APIS.get(self.path.split("?")[0])
        if not h:
            return False
        getattr(h, method)(self)
        return True

    def do_GET(self):
        if not self._route("do_GET"):
            super().do_GET()

    def do_POST(self):
        if not self._route("do_POST"):
            self.send_error(404)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    print(f"http://localhost:{port}")
    ThreadingHTTPServer(("", port), Dev).serve_forever()

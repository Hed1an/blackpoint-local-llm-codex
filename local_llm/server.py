"""HTTP 服务（interfaces.md §0.1 / §2.1 / §4.1）。

只监听 127.0.0.1，无鉴权（本地模型服务）。端口默认 8321（LOCAL_LLM_SERVICE_PORT）。

路由：
  GET  /health            健康检查（含上游连通性探测）
  POST /rewrite_prompt    阶段 ①
  POST /polish_response   阶段 ③

错误响应统一形状（§0.4）：{"error": {"code", "message", "retryable", "request_id"}}
HTTP 状态：4xx=客户端错误（不重试），5xx=上游/服务端问题（可重试）。
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .config import Config, load_config
from .errors import LLMError, bad_request, not_found
from .service import health, polish_response, rewrite_prompt

_UTF8 = "utf-8"


class LocalLLMHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    cfg = None  # 由 serve() 注入

    # ---------- 基础 ----------

    def log_message(self, fmt, *args):  # 静音默认访问日志，改用简洁行
        sys.stderr.write("[local_llm] %s\n" % (fmt % args))

    def _send(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode(_UTF8)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise bad_request("Content-Length 非法")
        if length <= 0:
            raise bad_request("请求体不能为空")
        if length > 10 * 1024 * 1024:
            raise bad_request("请求体超过 10MB 上限")
        try:
            raw = self.rfile.read(length).decode(_UTF8)
            return json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise bad_request("请求体不是合法 JSON（application/json, UTF-8）")

    # ---------- 路由 ----------

    def do_GET(self):
        if self.path.split("?")[0] == "/health":
            self._send(200, health(self.cfg))
        else:
            self._send_error(not_found(self.path))

    def do_POST(self):
        body = None
        try:
            body = self._read_json_body()
            if not isinstance(body, dict):
                raise bad_request("请求体必须是 JSON 对象")
            path = self.path.split("?")[0]
            if path == "/rewrite_prompt":
                result = rewrite_prompt(
                    body.get("user_message"),
                    context=body.get("context") or {},
                    options=body.get("options") or {},
                    cfg=self.cfg,
                )
                self._send(200, result)
            elif path == "/polish_response":
                result = polish_response(
                    body.get("code"),
                    body.get("user_message"),
                    language=body.get("language"),
                    options=body.get("options") or {},
                    cfg=self.cfg,
                )
                self._send(200, result)
            else:
                self._send_error(not_found(path))
        except LLMError as e:
            request_id = None
            if isinstance(body, dict):
                request_id = body.get("options", {}).get("request_id")
            self._send_error(e, request_id)

    def _send_error(self, err, request_id=None):
        payload = err.to_dict(request_id)
        self._send(err.http_status, payload)

    # ---------- 其他 ----------

    def do_PUT(self):
        self._send_error(not_found(self.path))

    def do_DELETE(self):
        self._send_error(not_found(self.path))


def serve(cfg=None, host="127.0.0.1", port=None):
    """启动 HTTP 服务（阻塞）。返回 (httpd, port)。port=None 时取配置；0=系统分配。"""
    cfg = cfg or Config()
    if port is None:
        port = cfg.port
    LocalLLMHandler.cfg = cfg
    httpd = ThreadingHTTPServer((host, port), LocalLLMHandler)
    return httpd, httpd.server_address[1]


if __name__ == "__main__":
    cfg = Config(load_config())
    httpd, port = serve(cfg)
    print(f"[local_llm] listening on http://127.0.0.1:{port} (model={cfg.model})", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[local_llm] stopped")

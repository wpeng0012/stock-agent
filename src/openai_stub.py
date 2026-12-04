import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any, Dict, List


class OpenAIStub:
    """本地的 OpenAI 兼容接口，用来让层级 Crew 在没有 DeepSeek 密钥时走完派活。"""

    def __init__(self) -> None:
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> str:
        self._thread.start()
        host, port = self._server.server_address
        return f"http://{host}:{port}/v1"

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def _handler(self):
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                payload = stub.complete(body)
                data = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format, *args):
                return

        return Handler

    def complete(self, body: Dict[str, Any]) -> Dict[str, Any]:
        messages = body.get("messages") or []
        tool_names = [
            tool["function"]["name"]
            for tool in body.get("tools") or []
            if tool.get("function", {}).get("name")
        ]
        if any("delegate_work" in name or name == "Delegate work to coworker" for name in tool_names):
            return self._manager(messages, tool_names)
        return self._worker(messages, tool_names)

    def _manager(self, messages: List[Dict[str, Any]], tool_names: List[str]) -> Dict[str, Any]:
        query = _query_text(messages)
        steps = _plan(query)
        delegate_name = next(
            name for name in tool_names
            if "delegate_work" in name or name == "Delegate work to coworker"
        )
        done = _tool_call_count(messages, delegate_name)
        if done < len(steps):
            role, task = steps[done]
            return _tool_response(delegate_name, {
                "task": task,
                "context": query,
                "coworker": role,
            })
        return _text_response("已根据派出的专家结果完成。")

    def _worker(self, messages: List[Dict[str, Any]], tool_names: List[str]) -> Dict[str, Any]:
        called = {name for name in tool_names if _tool_call_count(messages, name)}
        pending = [name for name in tool_names if name not in called and name != "Delegate work to coworker"]
        query = _query_text(messages)
        if "screen_stocks" in pending and any(word in query for word in ("筛选", "候选", "短线")):
            return _tool_response("screen_stocks", {"as_of": "", "top_n": 10})
        if "query_stock" in pending and "000001" in query:
            return _tool_response("query_stock", {"stock": "000001", "as_of": ""})
        if "research_events" in pending:
            return _tool_response("research_events", {
                "stock": "000001",
                "start_date": "",
                "end_date": "",
            })
        if "lookup_fundamentals" in pending:
            return _tool_response("lookup_fundamentals", {"stock": "000001", "as_of": ""})
        if "review_current_results" in pending:
            return _tool_response("review_current_results", {})
        return _text_response("工具结果已收到。")


def _plan(query: str):
    steps = []
    wants_quant = any(word in query for word in ("筛选", "候选", "能不能做短线"))
    only_research = (
        any(word in query for word in ("公告", "新闻", "研究"))
        and "能不能做短线" not in query
        and not any(word in query for word in ("筛选", "候选"))
    )
    only_fundamental = any(word in query for word in ("估值", "财务", "基本面"))
    if wants_quant:
        steps.append(("量化专家", "处理量化问题：" + query))
    if only_research:
        steps.append(("研究专家", "处理公告新闻：" + query))
    if only_fundamental:
        steps.append(("基本面专家", "处理基本面：" + query))
    return steps


def _query_text(messages: List[Dict[str, Any]]) -> str:
    chunks = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            chunks.append(content)
    text = "\n".join(chunks)
    for line in text.splitlines():
        if "用户问题：" in line:
            return line.split("用户问题：", 1)[1].strip()
    for marker in ("处理量化问题：", "处理公告新闻：", "处理基本面："):
        if marker in text:
            return text.split(marker, 1)[1].split("\n", 1)[0].strip()
    return text


def _tool_call_count(messages: List[Dict[str, Any]], name: str) -> int:
    count = 0
    for message in messages:
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            if function.get("name") == name:
                count += 1
    return count


def _tool_response(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    message = {
        "role": "assistant",
        "content": None,
        "tool_calls": [{
            "id": f"call_{name}",
            "type": "function",
            "function": {
                "name": name,
                "arguments": json.dumps(arguments, ensure_ascii=False),
            },
        }],
    }
    return _envelope(message, "tool_calls")


def _text_response(text: str) -> Dict[str, Any]:
    return _envelope({"role": "assistant", "content": text}, "stop")


def _envelope(message: Dict[str, Any], finish_reason: str) -> Dict[str, Any]:
    return {
        "id": "chatcmpl-stub",
        "object": "chat.completion",
        "created": 0,
        "model": "stub",
        "choices": [{
            "index": 0,
            "message": message,
            "finish_reason": finish_reason,
        }],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }

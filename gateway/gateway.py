"""Local gateway and smoke checks for all four team models."""

import argparse
import hmac
import json
import sqlite3
import subprocess
import time
from contextlib import closing, contextmanager
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


HOST = "127.0.0.1"
PORT = 8765
CLAUDE_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5")
GPT_MODEL = "gpt-6.2-sol"
CLAUDE_PATH = "/anthropic/v1/messages"
GPT_PATH = "/openai/v1/responses"
QWEN_PATH = "/qwen/v1/chat/completions"
MAX_REQUEST_BYTES = 1024 * 1024
PROGRAM_PATHS = {
    "/program/v1/chat/completions": QWEN_PATH,
    "/program/anthropic/v1/messages": CLAUDE_PATH,
    "/program/openai/v1/responses": GPT_PATH,
}
PROVIDERS = {CLAUDE_PATH: "anthropic", GPT_PATH: "openai", QWEN_PATH: "ollama"}
AGENTS = {CLAUDE_MODELS[0]: "pm", CLAUDE_MODELS[1]: "coder", GPT_MODEL: "analyst"}
CLAUDE_RATES = {
    CLAUDE_MODELS[0]: (4, 20, Decimal("0.20")),
    CLAUDE_MODELS[1]: (2, 10, Decimal("0.10")),
}


class ProgramBudget:
    def __init__(self, path, calls, cost):
        self.path = path
        self.calls = calls
        self.cost = cost
        with closing(sqlite3.connect(path, timeout=5)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS program_budget (
                run_id INTEGER PRIMARY KEY, calls INTEGER NOT NULL,
                cost_micros INTEGER NOT NULL
            )""")

    def usage(self, db, run_id):
        return db.execute(
            "SELECT calls, cost_micros FROM program_budget WHERE run_id = ?", (run_id,)
        ).fetchone() or (0, 0)

    def calls_exhausted(self, run_id):
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            return self.usage(db, run_id)[0] >= self.calls

    def reserve(self, run_id, amount):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            calls, cost = self.usage(db, run_id)
            if calls >= self.calls:
                return "program_call_limit"
            if cost + amount > self.cost:
                return "program_cost_limit"
            db.execute("""INSERT INTO program_budget VALUES (?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET calls = excluded.calls,
                cost_micros = excluded.cost_micros""", (run_id, calls + 1, cost + amount))
        return None

    def settle(self, run_id, reserved, actual):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("UPDATE program_budget SET cost_micros = cost_micros + ? WHERE run_id = ?",
                       (actual - reserved, run_id))


def program_budget_config(settings):
    try:
        calls = positive_id(settings.get("PROGRAM_MAX_CALLS", "200"))
        micros = Decimal(settings.get("PROGRAM_MAX_COST_USD", "5")) * 1_000_000
        if not micros.is_finite() or not 0 <= micros <= 2**63 - 1 or micros != int(micros):
            raise ValueError("invalid cost")
    except (ValueError, InvalidOperation):
        raise ValueError("Set PROGRAM_MAX_CALLS to a positive integer and PROGRAM_MAX_COST_USD to a nonnegative USD amount.") from None
    return calls, int(micros)


def program_cost_reservation(path, url, headers, body):
    if path == QWEN_PATH:
        return 0
    model = body["model"]
    if path == CLAUDE_PATH:
        allowed = {"model", "messages", "system", "max_tokens", "stream"}
        count_fields = {"model", "messages", "system"}
        count_url = url + "/count_tokens"
        limit_key = "max_tokens"
    else:
        allowed = {"model", "input", "instructions", "max_output_tokens", "stream", "store", "reasoning"}
        count_fields = {"model", "input", "instructions"}
        count_url = url + "/input_tokens"
        limit_key = "max_output_tokens"
    if body.keys() - allowed:
        raise ValueError("unsupported_program_request_fields")
    if path == CLAUDE_PATH:
        messages = body.get("messages")
        if not isinstance(messages, list) or not all(
            isinstance(item, dict) and isinstance(item.get("content"), str) for item in messages
        ) or not isinstance(body.get("system", ""), str):
            raise ValueError("program_claude_requires_text_messages")
    elif not isinstance(body.get("input"), str) or not isinstance(body.get("instructions", ""), str):
        raise ValueError("program_openai_requires_text_input")
    output_limit = body.setdefault(limit_key, 512)
    if type(output_limit) is not int or output_limit <= 0:
        raise ValueError("invalid_program_output_token_limit")
    request = {name: body[name] for name in count_fields if name in body}
    status, result = send_json(count_url, headers, request)
    count = result.get("input_tokens") if isinstance(result, dict) else None
    if status != 200 or type(count) is not int or count < 0:
        raise RuntimeError("program_token_count_failed")

    # Give the preflight estimate headroom before reserving the maximum output.
    input_limit = (count * 110 + 99) // 100 + 64
    if path == CLAUDE_PATH:
        input_rate, output_rate, _ = CLAUDE_RATES[model]
    else:
        input_rate, output_rate = (4, 15) if input_limit > 272_000 else (2, 10)
    return input_limit * input_rate + output_limit * output_rate


def office_db(path):
    # mode=rw prevents silently creating a database at a misspelled path.
    connection = sqlite3.connect(Path(path).expanduser().resolve().as_uri() + "?mode=rw",
                                 uri=True, timeout=5)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def positive_id(value):
    if not value.isascii() or not value.isdecimal() or len(value) > 19:
        raise ValueError("invalid_office_id")
    number = int(value)
    if not 0 < number <= 2**63 - 1:
        raise ValueError("invalid_office_id")
    return number


def estimate_cost(model, body, use, raw_usage):
    """Return standard token charges in USD micros, excluding provider-specific surcharges."""
    if model not in CLAUDE_RATES and model != GPT_MODEL:
        return 0
    incoming = use["input_tokens"]
    output = use["output_tokens"]
    cached = use["cache_read_input_tokens"]
    written = use["cache_write_input_tokens"]
    if any(type(count) is not int or count < 0 for count in (cached, written)):
        raise ValueError("invalid_cache_usage")
    fresh = incoming - cached - written
    if fresh < 0:
        raise ValueError("invalid_input_usage")
    if model in CLAUDE_RATES:
        input_rate, output_rate, hit_rate = CLAUDE_RATES[model]
        cache_creation = raw_usage.get("cache_creation") or {}
        hourly = cache_creation.get("ephemeral_1h_input_tokens", 0)
        if type(hourly) is not int or not 0 <= hourly <= written:
            raise ValueError("invalid_cache_write_usage")
        cost = (fresh * input_rate + cached * hit_rate + output * output_rate
                + (written - hourly) * input_rate * Decimal("1.25") + hourly * input_rate * 2)
    else:
        write_rate = Decimal("5") if body.get("prompt_cache_retention") == "12h" else Decimal("2.50")
        input_cost = fresh * 2 + cached * Decimal("0.10") + written * write_rate
        cost = input_cost * 2 + output * 15 if incoming > 272_000 else input_cost + output * 10
    return int(cost.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def save_call(path, run_id, task_id, record, body, raw_usage):
    incoming, output = record["input_tokens"], record["output_tokens"]
    if any(type(count) is not int or count < 0 for count in (incoming, output)):
        raise ValueError("token_usage_missing")
    model = record["model"]
    cost = estimate_cost(model, body, record, raw_usage)
    origin = record.get("origin", "agent")
    agent = AGENTS.get(model, "tester") if origin == "agent" else None
    with closing(office_db(path)) as connection, connection:
        cursor = connection.execute(
            """INSERT INTO llm_calls
               (run_id, task_id, agent_id, model, input_tokens, output_tokens,
                cost_micros, duration_ms, origin, at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (run_id, task_id, agent, model, incoming, output, cost,
             record["duration_ms"], origin, record["started_at"]),
        )
        row_id = cursor.lastrowid
    return row_id, cost


def token_usage(path, usage):
    """Normalize provider counters without treating missing usage as zero."""
    if path == CLAUDE_PATH:
        counts = {
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "cache_read_input_tokens": usage.get("cache_read_input_tokens", 0),
            "cache_write_input_tokens": usage.get("cache_creation_input_tokens", 0),
        }
        if type(counts["input_tokens"]) is int:
            counts["input_tokens"] += sum(
                count for key, count in counts.items()
                if key.startswith("cache_") and type(count) is int
            )
        return counts
    if path == GPT_PATH:
        details = usage.get("input_tokens_details") or {}
        return {
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "cache_read_input_tokens": details.get("cached_tokens", 0),
            "cache_write_input_tokens": details.get("cache_write_tokens", 0),
        }
    return {"input_tokens": usage.get("prompt_tokens"),
            "output_tokens": usage.get("completion_tokens")}


def stream_usage_event(usage, event):
    if not isinstance(event, dict):
        return
    kind = event.get("type")
    if kind == "message_start":
        event = event.get("message") or {}
    elif kind in ("response.completed", "response.incomplete", "response.failed"):
        event = event.get("response") or {}
    reported = event.get("usage")
    if isinstance(reported, dict):
        usage.update({key: value for key, value in reported.items() if value is not None})


def read_settings():
    path = Path(__file__).with_name(".env")
    settings = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, separator, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if not separator or not name or name.startswith("#"):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        settings[name] = value
    required = (
        "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OLLAMA_BASE_URL",
        "OLLAMA_MODEL", "GATEWAY_API_KEY",
    )
    missing = [name for name in required if not settings.get(name)]
    if missing:
        raise ValueError("Missing .env settings: " + ", ".join(missing))
    if not settings["OLLAMA_BASE_URL"].rstrip("/").endswith("/v1"):
        raise ValueError("OLLAMA_BASE_URL must end in /v1.")
    return settings


def curl_config(headers, body):
    config = ['header = "Content-Type: application/json"']
    config.extend("header = " + json.dumps(f"{key}: {value}") for key, value in headers.items())
    config.append("data-binary = " + json.dumps(json.dumps(body)))
    return "\n".join(config) + "\n"


def curl_command(url, timeout):
    return ["curl", "-q", "-sS", "--connect-timeout", "10",
            "--max-time", str(timeout), "--config", "-", "--url", url]


def send_json(url, headers, body, timeout=180):
    result = subprocess.run(
        curl_command(url, timeout) + ["--write-out", "\n%{http_code}"],
        input=curl_config(headers, body),
        capture_output=True,
        encoding="utf-8",
    )
    if result.returncode:
        return 502, {"error": {"code": f"curl_{result.returncode}"}}
    content, _, status = result.stdout.rpartition("\n")
    try:
        return int(status), json.loads(content)
    except ValueError:
        return 502, {"error": {"code": "upstream_response_not_json"}}


@contextmanager
def upstream_stream(url, headers, body):
    with subprocess.Popen(
        curl_command(url, 180) + ["--no-buffer", "--include", "--suppress-connect-headers"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    ) as process:
        try:
            with process.stdin:
                process.stdin.write(curl_config(headers, body).encode("utf-8"))
            yield process
        finally:
            if process.poll() is None:
                process.terminate()


def read_upstream_headers(output):
    while True:
        status_line = output.readline().split()
        if len(status_line) < 2 or not status_line[0].startswith(b"HTTP/"):
            raise ValueError("Missing upstream status")
        status = int(status_line[1])
        headers = {}
        for line in output:
            if not line.strip():
                break
            name, _, value = line.partition(b":")
            headers[name.lower()] = value.strip()
        if status >= 200:
            return status, headers


def make_routes(settings):
    return {
        CLAUDE_PATH: (
            "https://api.anthropic.com/v1/messages",
            {"x-api-key": settings["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"},
            CLAUDE_MODELS,
        ),
        GPT_PATH: (
            "https://api.openai.com/v1/responses",
            {"Authorization": "Bearer " + settings["OPENAI_API_KEY"]},
            (GPT_MODEL,),
        ),
        QWEN_PATH: (
            settings["OLLAMA_BASE_URL"].rstrip("/") + "/chat/completions",
            {},
            (settings["OLLAMA_MODEL"],),
        ),
    }


def error_code(data):
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            code = error.get("code") or error.get("type")
            if isinstance(code, str) and len(code) <= 80 and code.replace("_", "").isalnum():
                return code
    return "request_failed"


class Gateway(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, data):
        content = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        if self.path == "/health":
            self.reply(200, {"status": "ok"})
        else:
            self.reply(404, {"error": {"code": "unknown_route"}})

    def office_ids(self):
        run_header = self.headers.get("X-Office-Run-Id")
        task_header = self.headers.get("X-Office-Task-Id")
        if run_header is None and task_header is None:
            return None, None
        if run_header is None:
            raise ValueError("office_run_id_required")
        run_id = positive_id(run_header)
        task_id = positive_id(task_header) if task_header is not None else None
        if not self.server.office_db_path:
            raise sqlite3.OperationalError("OFFICE_DB_PATH is not configured")
        with closing(office_db(self.server.office_db_path)) as connection:
            if connection.execute("SELECT 1 FROM runs WHERE id = ?", (run_id,)).fetchone() is None:
                raise ValueError("office_run_not_found")
            if task_id is not None and connection.execute(
                "SELECT 1 FROM tasks WHERE run_id = ? AND id = ?", (run_id, task_id)
            ).fetchone() is None:
                raise ValueError("office_task_not_in_run")
        return run_id, task_id

    def stream_lines(self, upstream):
        for line in upstream:
            self.wfile.write(line)
            yield line

    def relay_stream(self, url, headers, body, usage):
        stream_headers = {**headers, "Accept": "text/event-stream"}
        with upstream_stream(url, stream_headers, body) as process:
            try:
                status, response_headers = read_upstream_headers(process.stdout)
            except (ValueError, OSError):
                self.reply(502, {"error": {"code": "upstream_stream_unavailable"}})
                return 502

            if not 200 <= status < 300:
                try:
                    code = error_code(json.loads(process.stdout.read(MAX_REQUEST_BYTES)))
                except ValueError:
                    code = "request_failed"
                self.reply(status, {"error": {"code": code}})
                return status

            content_type = response_headers.get(b"content-type", b"").split(b";", 1)[0].lower()
            if content_type != b"text/event-stream":
                self.reply(502, {"error": {"code": "upstream_response_not_sse"}})
                return 502

            self.send_response(status)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                for event in sse_events(self.stream_lines(process.stdout), strict=False):
                    stream_usage_event(usage, event)
            except (BrokenPipeError, ConnectionResetError):
                return "client_disconnected"
            if process.wait():
                return "upstream_stream_interrupted"
            return status

    def do_POST(self):
        program = self.path in PROGRAM_PATHS
        path = PROGRAM_PATHS.get(self.path, self.path)
        route = self.server.routes.get(path)
        token = getattr(self.server, "program_token", None) if program else self.server.token
        if program and (not token or (path != QWEN_PATH and not self.server.program_cloud)):
            self.reply(404, {"error": {"code": "program_route_disabled"}})
            return
        if route is None:
            self.reply(404, {"error": {"code": "unknown_route"}})
            return
        supplied = self.headers.get("x-api-key") or self.headers.get("Authorization", "").removeprefix("Bearer ")
        if not hmac.compare_digest(supplied.encode(), token.encode()):
            self.reply(401, {"error": {"code": "gateway_unauthorized"}})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_REQUEST_BYTES:
                self.reply(400, {"error": {"code": "invalid_request_length"}})
                return
            body = json.loads(self.rfile.read(length))
        except (ValueError, OSError):
            self.reply(400, {"error": {"code": "invalid_json"}})
            return
        url, headers, models = route
        if program and path == QWEN_PATH and isinstance(body, dict):
            body.setdefault("model", models[0])
        if not isinstance(body, dict) or body.get("model") not in models:
            self.reply(400, {"error": {"code": "model_not_allowed"}})
            return
        try:
            run_id, task_id = self.office_ids()
        except ValueError as error:
            self.reply(400, {"error": {"code": str(error)}})
            return
        except sqlite3.Error as error:
            print(f"office_db_unavailable: {error}", flush=True)
            self.reply(503, {"error": {"code": "office_db_unavailable"}})
            return
        if path == GPT_PATH:
            body["store"] = False
        if path == QWEN_PATH and body.get("stream") is True:
            options = body.get("stream_options")
            if options is None or isinstance(options, dict):
                body["stream_options"] = {**(options or {}), "include_usage": True}

        reserved = None
        if program:
            if run_id is None:
                self.reply(400, {"error": {"code": "office_run_id_required"}})
                return
            try:
                budget = self.server.program_budget
                if budget.calls_exhausted(run_id):
                    rejected = "program_call_limit"
                else:
                    reserved = program_cost_reservation(path, url, headers, body)
                    rejected = budget.reserve(run_id, reserved)
            except ValueError as error:
                self.reply(400, {"error": {"code": str(error)}})
                return
            except (RuntimeError, sqlite3.Error) as error:
                print(f"program_budget_unavailable: {error}", flush=True)
                self.reply(503, {"error": {"code": "program_budget_unavailable"}})
                return
            if rejected:
                self.reply(429, {"error": {"code": rejected}})
                return

        started_at = time.time()
        start = time.monotonic()
        usage = {}
        if body.get("stream") is True:
            status = self.relay_stream(url, headers, body, usage)
        else:
            status, response = send_json(url, headers, body)
            stream_usage_event(usage, response)
            if not 200 <= status < 300:
                response = {"error": {"code": error_code(response)}}
        record = {
            "event": "llm_call", "provider": PROVIDERS[path],
            "origin": "program" if program else "agent",
            "model": body["model"], "status": status, "started_at": started_at,
            "duration_ms": round((time.monotonic() - start) * 1000),
            **token_usage(path, usage),
        }
        if run_id is not None:
            record.update(run_id=run_id, task_id=task_id)
            try:
                row_id, cost = save_call(self.server.office_db_path, run_id, task_id, record, body, usage)
            except (sqlite3.Error, ValueError) as error:
                record["db_error"] = str(error)
            else:
                record.update(llm_call_id=row_id, cost_micros=cost)
                if program:
                    try:
                        self.server.program_budget.settle(run_id, reserved, cost)
                    except sqlite3.Error as error:
                        record["budget_error"] = str(error)
        print(json.dumps(record), flush=True)
        if body.get("stream") is not True:
            self.reply(status, response)


def response_text(path, data):
    if path == CLAUDE_PATH:
        return " ".join(item["text"] for item in data["content"] if item["type"] == "text")
    if path == GPT_PATH:
        return " ".join(block["text"] for item in data["output"] if item["type"] == "message"
                        for block in item["content"] if block["type"] == "output_text")
    return data["choices"][0]["message"]["content"] or ""


def model_requests(settings, prompt):
    messages = [{"role": "user", "content": prompt}]
    return [
        (CLAUDE_PATH, {"model": model, "messages": messages, "max_tokens": 1024})
        for model in CLAUDE_MODELS
    ] + [
        (GPT_PATH, {"model": GPT_MODEL, "input": prompt, "max_output_tokens": 1024,
                    "reasoning": {"effort": "low"}}),
        (QWEN_PATH, {"model": settings["OLLAMA_MODEL"], "messages": messages, "stream": False}),
    ]


def check_gateway(settings, run_id=None):
    checks = model_requests(settings, "Reply with exactly OK.")
    passed = 0
    for path, body in checks:
        status, data = send_json(
            f"http://{HOST}:{PORT}{path}",
            check_headers(settings, run_id),
            body, timeout=210,
        )
        if not 200 <= status < 300:
            print(f"FAIL {body['model']} HTTP {status} {error_code(data)}", flush=True)
            continue
        try:
            answer = response_text(path, data).strip()
        except (KeyError, IndexError, TypeError, AttributeError):
            answer = ""
        if answer:
            passed += 1
            print(f"PASS {body['model']} {answer}", flush=True)
        else:
            print(f"FAIL {body['model']} empty response", flush=True)
    print(f"Passed {passed}/{len(checks)}")
    return 0 if passed == len(checks) else 1


def sse_events(response, strict=True):
    data = []
    for raw_line in response:
        line = raw_line.rstrip(b"\r\n")
        if line.startswith(b"data:"):
            data.append(line[5:].lstrip())
        elif not line and data:
            payload = b"\n".join(data)
            data.clear()
            try:
                yield "[DONE]" if payload == b"[DONE]" else json.loads(payload)
            except ValueError:
                if strict:
                    raise


def echo_tool(path):
    schema = {
        "type": "object", "properties": {"value": {"type": "string"}},
        "required": ["value"], "additionalProperties": False,
    }
    tool = {"name": "echo_test", "description": "Echo the requested test string."}
    if path == CLAUDE_PATH:
        return {**tool, "input_schema": schema}
    if path == GPT_PATH:
        return {"type": "function", **tool, "parameters": schema}
    return {"type": "function", "function": {**tool, "parameters": schema}}


def stream_result(path, events):
    text = []
    calls = {}
    ended = False
    for event in events:
        if event == "[DONE]":
            ended = path == QWEN_PATH
            break
        kind = event.get("type")
        if kind in ("error", "response.failed", "response.incomplete"):
            raise ValueError("Provider reported an error or incomplete stream")
        if path == CLAUDE_PATH:
            if kind == "content_block_start":
                block = event["content_block"]
                if block["type"] == "tool_use":
                    calls[event["index"]] = [block["name"], "", block.get("input")]
            elif kind == "content_block_delta":
                delta = event["delta"]
                if delta["type"] == "text_delta":
                    text.append(delta["text"])
                elif delta["type"] == "input_json_delta" and event["index"] in calls:
                    calls[event["index"]][1] += delta["partial_json"]
            elif kind == "message_stop":
                ended = True
        elif path == GPT_PATH:
            if kind == "response.output_text.delta":
                text.append(event["delta"])
            elif kind == "response.output_item.done" and event["item"]["type"] == "function_call":
                item = event["item"]
                calls[event["output_index"]] = [item["name"], item["arguments"], None]
            elif kind == "response.completed":
                ended = True
        else:
            for choice in event.get("choices", []):
                delta = choice.get("delta") or {}
                text.append(delta.get("content") or "")
                for call in delta.get("tool_calls") or []:
                    item = calls.setdefault(call.get("index", 0), ["", "", None])
                    function = call.get("function") or {}
                    item[0] += function.get("name") or ""
                    arguments = function.get("arguments")
                    if isinstance(arguments, str):
                        item[1] += arguments
                    elif isinstance(arguments, dict):
                        item[2] = arguments
    if not ended:
        raise ValueError("Missing stream completion event")
    tools = [(name, json.loads(parts) if parts else initial) for name, parts, initial in calls.values()]
    return "".join(text).strip(), tools


def check_headers(settings, run_id):
    headers = {"Authorization": "Bearer " + settings["GATEWAY_API_KEY"]}
    if run_id is not None:
        headers["X-Office-Run-Id"] = str(run_id)
    return headers


def check_streaming(settings, run_id=None):
    passed = 0
    for use_tool, prompt in (
        (False, "Reply with exactly OK."),
        (True, "Call the echo_test tool with value 'ping'. Use the tool instead of answering in text."),
    ):
        for path, body in model_requests(settings, prompt):
            body["stream"] = True
            label = f"{body['model']} {'streamed tool call' if use_tool else 'streamed text'}"
            if use_tool:
                body["tools"] = [echo_tool(path)]
            connection = HTTPConnection(HOST, PORT, timeout=210)
            try:
                connection.request("POST", path, json.dumps(body), {
                    **check_headers(settings, run_id),
                    "Content-Type": "application/json",
                })
                with connection.getresponse() as response:
                    if response.status != 200:
                        data = json.loads(response.read())
                        print(f"FAIL {label}: HTTP {response.status} {error_code(data)}", flush=True)
                        continue
                    if response.getheader("Content-Type", "").split(";", 1)[0] != "text/event-stream":
                        raise ValueError("Expected an event stream")
                    answer, calls = stream_result(path, sse_events(response))
                success = ("echo_test", {"value": "ping"}) in calls if use_tool else bool(answer)
                if success:
                    passed += 1
                    print(f"PASS {label}", flush=True)
                else:
                    print(f"FAIL {label}: missing expected text or tool arguments", flush=True)
            except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError) as error:
                print(f"FAIL {label}: {error}", flush=True)
            finally:
                connection.close()
    print(f"Passed {passed}/8")
    return 0 if passed == 8 else 1


def check_program(settings, run_id):
    token = settings.get("GATEWAY_PROGRAM_API_KEY")
    if not token:
        raise ValueError("Missing GATEWAY_PROGRAM_API_KEY in .env.")
    status, response = send_json(
        f"http://{HOST}:{PORT}/program/v1/chat/completions",
        {"Authorization": "Bearer " + token, "X-Office-Run-Id": str(run_id)},
        {"messages": [{"role": "user", "content": "Reply with exactly OK."}]},
    )
    if status == 200:
        print(f"HTTP 200 {response_text(QWEN_PATH, response)}")
        return 0
    print(f"HTTP {status} {error_code(response)}")
    return 1


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="Check four ordinary model responses.")
    modes.add_argument("--check-stream", action="store_true", help="Check streamed text and tool calls.")
    modes.add_argument("--check-program", action="store_true", help="Send one Qwen request through the program limit.")
    parser.add_argument("--run-id", type=positive_id, help="Record check calls under an existing Office run.")
    args = parser.parse_args()
    if args.run_id is not None and not (args.check or args.check_stream or args.check_program):
        parser.error("--run-id is for a check command.")
    try:
        settings = read_settings()
        program_token = settings.get("GATEWAY_PROGRAM_API_KEY")
        if program_token and program_token == settings["GATEWAY_API_KEY"]:
            raise ValueError("Use a separate GATEWAY_PROGRAM_API_KEY for generated programs.")
        if args.check_program and (args.run_id is None or not program_token):
            raise ValueError("--check-program requires --run-id and GATEWAY_PROGRAM_API_KEY.")
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    if args.check:
        return check_gateway(settings, args.run_id)
    if args.check_stream:
        return check_streaming(settings, args.run_id)
    if args.check_program:
        return check_program(settings, args.run_id)
    with ThreadingHTTPServer((HOST, PORT), Gateway) as server:
        server.routes = make_routes(settings)
        server.token = settings["GATEWAY_API_KEY"]
        server.office_db_path = settings.get("OFFICE_DB_PATH")
        server.program_token = program_token
        server.program_cloud = settings.get("PROGRAM_ALLOW_CLOUD", "").lower() == "true"
        if program_token:
            try:
                if not server.office_db_path:
                    raise ValueError("Set OFFICE_DB_PATH before enabling program routes.")
                office_path = Path(server.office_db_path).expanduser().resolve()
                budget_path = office_path.with_name(office_path.stem + "-program-budget.sqlite3")
                server.program_budget = ProgramBudget(budget_path, *program_budget_config(settings))
            except (OSError, ValueError, sqlite3.Error) as error:
                parser.exit(1, f"{error}\n")
        print(f"Gateway listening at http://{HOST}:{PORT}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

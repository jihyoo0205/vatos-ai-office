# 기본: 실패 처리 흐름 2가지와 아주 작은 프로그램의 실제 AI 요약만 확인한다.
# --full: run-test2의 남은 카드까지 모두 실행한다.
# 카드는 한 번에 1장만 실행하고, pm은 카드가 막혔을 때 이 스크립트가 깨운다.
import json, os, subprocess, sys, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
LHR = os.path.realpath(os.path.expanduser(os.environ.get("N_LHR", "~/LHR")))
HERMES = json.loads(os.environ.get("N_HERMES", '["hermes"]'))
DOCKER = json.loads(os.environ.get("N_DOCKER", '["docker"]'))
WAIT = float(os.environ.get("N_WAIT", "20"))
IMAGE, END = "lhr-test-runtime:0.1", time.time() + (7 if "--full" in sys.argv else 2) * 3600
HOLD = [os.path.join(LHR, d) for d in ("run-test1", "run-test2", "fail-a", "fail-b", "mini-app")]
FULL = "--full" in sys.argv
PAID = {"coder": 4, "pm": 4, "analyst": 1} if FULL else {"coder": 3, "pm": 2, "analyst": 1}   # 전체 실행에서 유료 에이전트를 실행할 수 있는 남은 횟수
RULE = ("사용자는 자고 있어 답할 수 없다. 설계나 요구를 바꿔야 하면 카드를 만들지 말고 이유만 적어라. "
        "작업 공간은 {w} 이고 새 카드도 모두 이 작업 공간으로 만든다. ")

def log(*a): print(time.strftime("%H:%M:%S"), *a, flush=True)

def run(cmd, timeout=120, **kw):
    try:
        # stdin을 물려주지 않는다: 터미널이 닫히면 이후의 모든 명령이 실패한다
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, **kw)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "시간 초과"

def kb(*a):
    code, out, err = run([*HERMES, "-p", "pm", "kanban", *a])
    if code: raise RuntimeError(f"kanban {a[0]} 실패: {(err or out)[-300:]}")
    return out

def cards(): return json.loads(kb("list", "--json"))
def at(c, work): return os.path.realpath(c["workspace_path"] or "/") == work

def wake_pm(work, text):
    log("pm 깨움:", text[:70])
    code, out, err = run([*HERMES, "-p", "pm", "-z", RULE.format(w=work) + text], 900, cwd=work)
    log("pm 답:", (out or err).strip()[-900:])

def phase(name, work, cap, seen=(), final=None):
    log(f"===== {name}")
    seen, used, idle = set(seen), {"coder": 0, "tester": 0, "analyst": 0, "pm": 0}, 0
    started = time.time()
    while time.time() < END:
        cs = cards()
        for c in cs:   # 다른 시험의 대기 카드는 보류한다
            if c["status"] == "ready" and not at(c, work):
                if os.path.realpath(c["workspace_path"] or "/") not in HOLD:
                    raise RuntimeError(f"모르는 카드가 대기 중: {c['id']} {c['title']}")
                kb("block", c["id"], "밤 시험 중 보류"); seen.add(c["id"])
        mine = [c for c in cs if at(c, work)]
        running = [c for c in cs if c["status"] == "running"]
        if running and time.time() - started > 45 * 60:
            for c in running:
                log("45분 넘어 중단:", c["title"])
                kb("reclaim", c["id"], "--reason", "45분 초과"); kb("block", c["id"], "45분 초과로 중단")
            started = time.time(); continue
        stuck = [c for c in mine if c["status"] == "blocked" and c["id"] not in seen]
        if stuck and not running:
            if used["pm"] >= cap["pm"] or PAID["pm"] <= 0: return log("pm 횟수 한도로 끝냄")
            used["pm"] += 1; PAID["pm"] -= 1; seen |= {c["id"] for c in stuck}
            wake_pm(work, "막힌 카드 " + ", ".join(f"{c['id']}({c['title']})" for c in stuck) +
                    "를 kanban_show로 읽고, 지시문의 '실패했을 때' 규칙대로 필요한 새 카드를 만들어라.")
            idle = 0; continue
        over = [c for c in mine if c["status"] == "ready" and (used.get(c["assignee"], 99) >= cap.get(c["assignee"], 0) or PAID.get(c["assignee"], 1) <= 0)]
        if over and not running:   # 한도를 넘는 카드만 보류하고 나머지는 계속한다
            for c in over:
                log("횟수 한도로 보류:", c["assignee"], c["title"]); kb("block", c["id"], "밤 시험 횟수 한도"); seen.add(c["id"])
            continue
        new = [] if over else json.loads(kb("dispatch", "--max", "1", "--json"))["spawned"]
        for s in new:
            c = next((x for x in cs if x["id"] == s["task_id"]), None)
            who = s.get("assignee") or (c or {}).get("assignee")
            if PAID.get(who, 1) <= 0:   # 실행과 동시에 대기가 풀린 카드는 곧바로 멈춘다
                kb("reclaim", s["task_id"], "--reason", "밤 시험 횟수 한도"); kb("block", s["task_id"], "밤 시험 횟수 한도")
                seen.add(s["task_id"]); log("횟수 한도로 바로 중단:", who, (c or {}).get("title", "")); continue
            used[who] = used.get(who, 0) + 1; PAID[who] = PAID.get(who, 1000) - 1; started = time.time()
            log("시작", s["task_id"], who, (c or {}).get("title", ""))
        idle = 0 if running or new else idle + 1
        if idle >= 3:
            if final and used["pm"] < cap["pm"] and PAID["pm"] > 0 and all(c["status"] in ("done", "blocked") for c in mine):
                used["pm"] += 1; PAID["pm"] -= 1; wake_pm(work, final); final = None; idle = 0; continue
            return log("남은 카드 없음")
        time.sleep(WAIT)
    log("시간 제한으로 끝냄")

def docker(work, cmd, extra=(), timeout=300, env=None):
    return run([*DOCKER, "run", "--rm", "--cap-drop", "ALL", "--memory", "2g", "-u", f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "0",
                "-e", "PYTHONDONTWRITEBYTECODE=1", "-v", f"{work}:/workspace:ro", *extra, IMAGE, *cmd], timeout, env=env)

def pytest(work):   # AI의 보고와 별도로 직접 테스트한다
    code, out, err = docker(work, ["python", "-m", "pytest", "tests/", "-q", "-p", "no:cacheprovider"], ["--network", "none"])
    log(f"직접 실행한 pytest: 종료 코드 {code} /", (out or err).strip()[-600:])
    return code == 0

def new_card(work, title, who, body):
    return json.loads(kb("create", title, "--assignee", who, "--workspace", f"dir:{work}", "--body", body, "--max-runtime", "30m", "--json"))["id"]

def resume(folder):   # 앞선 실행이 중간에 멈췄으면 카드를 새로 만들지 않고 이어서 한다
    work = os.path.join(LHR, folder); old = [c for c in cards() if at(c, work)]
    planned = any(c["created_by"] != "user" for c in old)   # pm이 이미 처리한 실패는 다시 깨우지 않는다
    seen = [c["id"] for c in old if c["status"] == "blocked" and (planned or "3" not in c["title"])]
    if old: log("이어서 실행:", ", ".join(f"{c['title']}={c['status']}" for c in old))
    return work, bool(old), seen

def seed(folder, module, code, test):
    work = os.path.join(LHR, folder); os.makedirs(os.path.join(work, "tests"), exist_ok=True)
    for p, t in ((f"{module}.py", code), (f"tests/test_{module}.py", test)):
        with open(os.path.join(work, p), "w", encoding="utf-8") as f: f.write(t)
    return work

BODY = """목적: {m} 모듈의 테스트 실행
종류: 테스트 실행
쓰기 범위: 없음
관련 파일: {m}.py, tests/test_{m}.py
지켜야 할 것: {spec} 구현과 테스트를 고치지 않는다.
이미 해 본 것: {tried}
완료 조건: python -m pytest tests/test_{m}.py -q → 종료 코드 0, failed 없음
확인 명령: python -m pytest tests/test_{m}.py -q
검증 유형: exact"""

def fail_a():
    w, old, seen = resume("fail-a")
    cap = {"coder": 2 if FULL else 1, "tester": 4, "analyst": 0, "pm": 2 if FULL else 1}
    if old:
        phase("실패 시험 A (이어서)", w, cap, seen=seen)
        return w
    spec = "average(nums)는 숫자 목록의 평균을 돌려준다. 빈 목록이면 ValueError."
    w = seed("fail-a", "average", 'def average(nums):\n    if not nums:\n        raise ValueError("empty")\n    return sum(nums) / (len(nums) + 1)\n',
             'import pytest\nfrom average import average\n\ndef test_average():\n    assert average([2, 4, 6]) == 4\n\ndef test_empty():\n    with pytest.raises(ValueError):\n        average([])\n')
    new_card(w, "[average] 테스트 실행", "tester", BODY.format(m="average", spec=spec, tried="없음"))
    phase("실패 시험 A: 1번째 실패 → coder 수정 → 재시험", w, cap)
    return w

def fail_b():
    w, old, seen = resume("fail-b")
    cap = {"coder": 2 if FULL else 1, "tester": 4, "analyst": 1, "pm": 2 if FULL else 1}
    if old:
        phase("실패 시험 B (이어서)", w, cap, seen=seen)
        return w
    spec = "median(nums)는 숫자 목록의 중앙값을 돌려준다. 입력 순서는 섞여 있을 수 있고, 입력 목록을 바꾸지 않는다."
    w = seed("fail-b", "median", 'def median(nums):\n    n = len(nums)\n    mid = n // 2\n    if n % 2:\n        return nums[mid]\n    return (nums[mid - 1] + nums[mid]) / 2\n',
             'from median import median\n\ndef test_odd():\n    assert median([9, 1, 5]) == 5\n\ndef test_even():\n    assert median([4, 1, 3, 2]) == 2.5\n\ndef test_not_changed():\n    a = [3, 1, 2]\n    median(a)\n    assert a == [3, 1, 2]\n')
    old, tried = [], []
    for n, fix in ((1, "짝수 개일 때 가운데 두 값의 평균을 내도록 고침"), (2, "나눗셈을 //에서 /로 고침")):
        t = new_card(w, f"[median] 테스트 실행 {n}", "tester", BODY.format(m="median", spec=spec, tried="; ".join(tried) or "없음"))
        kb("block", t, f"테스트 실패: {n}번째. test_odd assert 1 == 5, 재현: python -m pytest tests/test_median.py -q")
        f = new_card(w, f"[median] 수정 {n}", "coder", f"목적: median 수정\n종류: 구현\n쓰기 범위: median.py\n지켜야 할 것: {spec}")
        kb("complete", f, "--summary", f"median.py 수정: {fix}. 실행하지 않음")
        old.append(t); tried.append(f"{n}번째 실패({t}) 뒤 수정({f}): {fix}. 다시 시험했지만 test_odd가 또 실패")
    new_card(w, "[median] 테스트 실행 3", "tester", BODY.format(m="median", spec=spec, tried="; ".join(tried)))
    phase("실패 시험 B: 3번째 실패 → analyst 분석 → 수정 → 재시험", w, cap, seen=old)
    return w

def relay(key):   # 생성 프로그램에는 가짜 키만 주고, 무료 Qwen 경로만 최대 5번 전달한다
    left = [5]
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_POST(self):
            data = self.rfile.read(int(self.headers.get("Content-Length") or 0)); left[0] -= 1
            if self.path != "/v1/chat/completions" or left[0] < 0: code, out, kind = 403, b"{}", "application/json"
            else:
                req = urllib.request.Request("http://127.0.0.1:8765/qwen/v1/chat/completions", data,
                                             {"Content-Type": "application/json", "Authorization": "Bearer " + key})
                try:
                    with urllib.request.urlopen(req, timeout=200) as r: code, out, kind = r.status, r.read(), r.headers.get("Content-Type")
                except urllib.error.HTTPError as e: code, out, kind = e.code, e.read(), "application/json"
                except OSError as e: code, out, kind = 502, str(e).encode(), "text/plain"
            log("AI 호출", self.path, code)
            self.send_response(code); self.send_header("Content-Type", kind or "application/json")
            self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
    s = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
    return s.server_address[1]

def summary(work):
    log("===== 실제 AI 요약")
    key = next((l.split("=", 1)[1].strip().strip("'\"") for l in open(os.path.expanduser(os.environ.get("N_ENV", "~/.hermes/profiles/tester/.env")), encoding="utf-8")
                if l.startswith("GATEWAY_API_KEY=")), "")
    data = os.path.join(LHR, "summary-input"); os.makedirs(data, exist_ok=True)
    with open(os.path.join(data, "input.txt"), "w", encoding="utf-8") as f:
        f.write("가상 회사 푸른숲은 3월에 사내 도서관을 열었다. 책은 500권이며 직원 누구나 2주 동안 빌릴 수 있다. "
                "첫 달에 120명이 이용했고 기술 서적이 가장 인기가 많았다. 회사는 6월에 책을 200권 더 살 계획이다. "
                "연체가 늘어 반납 하루 전에 알림을 보내기로 했다.\n")
    mods = [m for m, p in (("summarize", "summarize.py"), ("summarizer", "summarizer/__main__.py"), ("summarizer.cli", "summarizer/cli.py"), ("cli", "cli.py"), ("main", "main.py"))
            if os.path.exists(os.path.join(work, p))]
    if not mods: log("실행할 CLI 파일이 없음"); return False
    env = {**os.environ, "LLM_BASE_URL": f"http://host.docker.internal:{relay(key)}/v1", "LLM_MODEL": "qwen4:35b-a3b", "LLM_API_KEY": "fake-key"}
    extra = ["-v", f"{data}:/data:ro", "-e", "LLM_BASE_URL", "-e", "LLM_MODEL", "-e", "LLM_API_KEY"]
    code, out, err = docker(work, ["python", "-m", mods[0], "/data/input.txt"], extra, 600, env)
    log(f"python -m {mods[0]} input.txt → 종료 코드 {code}\n--- 출력\n{out.strip()[-2500:]}\n--- 오류\n{err.strip()[-1200:]}")
    return code == 0 and bool(out.strip())

def flow(work, *roles):   # 테스트 통과와 함께, 필요한 담당자의 새 카드가 실제로 끝났는지 본다
    done = {c["assignee"] for c in cards() if at(c, work) and c["status"] == "done" and c["created_by"] != "user"}
    log("끝낸 담당자:", sorted(done))
    return pytest(work) and set(roles) <= done

def mini_app():
    w = os.path.join(LHR, "mini-app"); os.makedirs(w, exist_ok=True)
    if not resume("mini-app")[1]: new_card(w, "[summarize] 구현", "coder", """목적: 텍스트 파일을 한 문장으로 요약하는 CLI 1개
종류: 구현
쓰기 범위: summarize.py, prompts/summarize.txt
관련 파일: 없음
지켜야 할 것: python -m summarize 파일경로 로 실행한다. UTF-8 파일을 읽고, openai 패키지로 LLM을 한 번 부른 뒤 결과만 출력한다. 스트리밍은 쓰지 않는다.
환경 변수 LLM_BASE_URL, LLM_MODEL, LLM_API_KEY를 쓰고, 없으면 오류 문구와 종료 코드 2로 끝낸다. LLM 호출의 timeout은 170초, 재시도는 0번.
LLM에는 {"summary": "한국어 한 문장"} 형식의 JSON만 요청하고 jsonschema로 검사한다. 코드 블록 표시가 붙어 오면 떼고 검사한다. 형식이 틀리면 종료 코드 1.
프롬프트 파일은 summarize.py가 있는 폴더를 기준으로 찾는다. 파일 2개를 넘기지 않고 짧게 쓴다.
이미 해 본 것: 없음
완료 조건: python -m py_compile summarize.py → 종료 코드 0
확인 명령: python -m py_compile summarize.py
검증 유형: schema""")
    phase("작은 프로그램 만들기", w, {"coder": 1, "tester": 0, "analyst": 0, "pm": 0})
    return summary(w)

def report(work):
    for c in cards():
        if at(c, work): print(f"  {c['status']:8} {c['assignee']:8} {c['id']} {c['title']}", flush=True)

def main():
    r2, ok = os.path.join(LHR, "run-test2"), {}
    ids = {c["id"] for c in cards()}
    for s in json.loads(kb("notify-list", "--json") or "[]"):   # pm이 두 번 깨어나지 않게 알림 구독을 끈다
        if s["task_id"] in ids:
            kb("notify-unsubscribe", s["task_id"], "--platform", s["platform"], "--chat-id", s["chat_id"], *(["--thread-id", s["thread_id"]] if s.get("thread_id") else []))
    def step(name, fn):
        try: ok[name] = fn()
        except Exception as e: log(f"오류 [{name}]:", repr(e)[:400]); ok[name] = False
    if not FULL:
        step("1. 실패 → 수정 → 재시험", lambda: flow(fail_a(), "coder", "tester"))
        step("2. 3번째 실패 → 분석 → 수정 → 재시험", lambda: flow(fail_b(), "analyst", "coder", "tester"))
        step("3. 작은 프로그램의 실제 AI 요약", mini_app)
        return finish(ok)
    step("1. run-test2 테스트 통과", lambda: (phase("run-test2 이어서 실행", r2, {"coder": 6, "tester": 20, "analyst": 1, "pm": 5},
         final="모든 모듈의 테스트 실행 카드가 통과했는지 kanban_list로 확인하고, 통과했으면 지시문대로 전체 테스트 실행 카드 1장을 만들어라. 아니면 만들지 말고 이유를 적어라."), pytest(r2))[1])
    step("3. 실제 AI 요약", lambda: summary(r2))
    step("2-A. 실패 → 수정 → 재시험", lambda: flow(fail_a(), "coder", "tester"))
    step("2-B. 실패 → 분석 → 수정 → 재시험", lambda: flow(fail_b(), "analyst", "coder", "tester"))
    finish(ok)

def finish(ok):
    log("===== 결과 요약")
    for k in sorted(ok): print("  성공" if ok[k] else "  실패", k)
    for d in ("run-test2", "fail-a", "fail-b", "mini-app") if FULL else ("fail-a", "fail-b", "mini-app"): print(f"[{d}]"); report(os.path.join(LHR, d))

if __name__ == "__main__": main()

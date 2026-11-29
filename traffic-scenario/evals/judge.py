# 작업 폴더에서 온 명령을 심판 폴더의 실험 도구로 실행하는 심판 프로세스
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 에이전트에게 열어 주는 명령. 출발 상태 변경과 유입 전달은 받지 않음
ALLOWED = {"snapshot", "adopt", "replay", "run", "verify", "status", "logs", "scope", "restart", "compare", "rollback", "progress"}


# 명령 하나를 심판 폴더에서 실행
def execute(argv):
    # 축하 단계는 PR이 실제로 올라갔을 때 실행 쪽만 보낼 수 있음
    forged = isinstance(argv, list) and argv[:1] == ["progress"] and "celebrating" in argv

    if not isinstance(argv, list) or not argv or argv[0] not in ALLOWED or not all(isinstance(a, str) for a in argv) or forged:
        return {"output": json.dumps({"error": "COMMAND_NOT_ALLOWED", "allowed": sorted(ALLOWED)}, ensure_ascii=False) + "\n", "code": 2}

    done = subprocess.run([sys.executable, "-B", "-m", "agent_bridge", *argv], cwd=ROOT, capture_output=True, text=True)
    record(argv, done)

    if argv[0] == "progress" and len(argv) >= 4:
        relay(argv[2], argv[3])

    return {"output": done.stdout or done.stderr, "code": done.returncode}


# 채점이 에이전트의 출력 대신 읽도록 실행한 명령과 판정을 에이전트가 쓸 수 없는 심판 폴더에 기록
def record(argv, done):
    try:
        out = json.loads(done.stdout)
    except ValueError:
        out = {}

    out = out if isinstance(out, dict) else {}
    line = {"argv": argv, "code": done.returncode, "decision": out.get("decision"), "judgement": out.get("judgement")}

    # 저장소를 새로 받은 직후에는 데이터 폴더가 없음
    (ROOT / "data").mkdir(exist_ok=True)

    with (ROOT / "data" / "judge-log.jsonl").open("a") as file:
        file.write(json.dumps(line, ensure_ascii=False) + "\n")


# 시험 서버에서 남긴 진행 알림을 실행한 터미널과 운영 서버의 화면에 전달
def relay(phase, message):
    print(f"[{phase}] {message}", file=sys.stderr, flush=True)

    # 결과 요약에 가설을 싣도록 에이전트가 남긴 알림을 심판 폴더에 기록
    (ROOT / "data").mkdir(exist_ok=True)

    with (ROOT / "data" / "progress.jsonl").open("a") as file:
        file.write(json.dumps({"at": time.time(), "phase": phase, "message": message}, ensure_ascii=False) + "\n")

    control, data = os.getenv("MBM_RELAY_CONTROL"), os.getenv("MBM_RELAY_DATA")
    # 수정하는 동안 운영 쪽 유입이 이어져 실험이 바뀌므로 보낼 때마다 가장 최근 실험을 찾음
    folders = [f for f in (Path(data) / "runs").glob("*") if (f / "config.json").exists()] if control and data else []

    if not folders:
        return

    run_id = max(folders, key=lambda f: (f / "config.json").stat().st_mtime).name

    body = {"run_id": run_id, "operation_id": "agent", "message_id": "msg-" + uuid.uuid4().hex[:16], "phase": phase, "message": message}
    request = urllib.request.Request(control + "/api/agent/progress", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})

    # 화면 알림이 실패해도 명령 결과는 그대로 돌려줌
    try:
        urllib.request.urlopen(request, timeout=3).close()
    except OSError:
        pass


# 작업 폴더의 명령 요청 수신
class Handler(BaseHTTPRequestHandler):
    # 명령 요청 처리
    def do_POST(self):
        try:
            result = execute(json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)))))
        except ValueError:
            result = {"output": json.dumps({"error": "BAD_REQUEST"}) + "\n", "code": 2}

        body = json.dumps(result, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # 접속 기록이 에이전트 실행 기록과 섞이지 않도록 끔
    def log_message(self, *args):
        pass


if __name__ == "__main__":
    p = argparse.ArgumentParser(prog="evals.judge")
    p.add_argument("--port", type=int, default=8002)
    ThreadingHTTPServer(("127.0.0.1", p.parse_args().port), Handler).serve_forever()

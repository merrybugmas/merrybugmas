# 운영 서버는 그대로 두고 복사한 시험 서버에서 고친 뒤 채택된 수정만 PR로 준비
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

from agent_bridge import publish

from . import runner

ROOT = Path(__file__).resolve().parents[1]
LIMITS = json.loads((ROOT / "agent_bridge" / "limits.json").read_text())
# 실제 수정 한 번의 진행 알림과 결과 요약을 남겨 두었다가 Codex 없이 다시 재생하는 파일
TAPE = ROOT / "recordings" / "repair.json"


# 운영 서버에서 가장 최근에 보낸 실험의 번호와 유입 조건 조회
def latest_run(data_dir):
    folders = [f for f in (Path(data_dir) / "runs").glob("*") if (f / "config.json").exists()] if (Path(data_dir) / "runs").is_dir() else []

    if not folders:
        raise SystemExit(json.dumps({"error": "NO_RUN", "message": "넘겨받을 실험이 없습니다. 화면에서 유입을 먼저 보내세요."}, ensure_ascii=False))

    folder = max(folders, key=lambda f: (f / "config.json").stat().st_mtime)

    return folder.name, json.loads((folder / "config.json").read_text())


# 운영에서 난 유입과 같은 속도와 같은 순서의 앞부분만 시험 서버에 보낼 조건으로 축소
def sample(config):
    limit = LIMITS["verify_request_count"][1]
    count = min(config["request_count"], limit)
    # 대기열은 몇 초 안에 차므로 같은 속도면 짧은 유입으로도 같은 문제가 재현되고 검증 시간이 줄어듦
    duration = round(config["arrival_duration_s"] * count / config["request_count"], 2)

    return {**config, "request_count": count, "arrival_duration_s": duration}


# 시험 서버의 진행 상황을 운영 서버의 화면에 전달
def notifier(control, data_dir, tape=None):
    def notify(phase, message):
        print(f"[{phase}] {message}", file=sys.stderr, flush=True)

        if tape is not None:
            tape.append({"at": time.time(), "phase": phase, "message": message})

        # 수정하는 동안 유입이 이어져 실험이 바뀌므로 보낼 때마다 가장 최근 실험을 찾음
        body = {"run_id": latest_run(data_dir)[0], "operation_id": "agent", "message_id": "msg-" + uuid.uuid4().hex[:16], "phase": phase, "message": message}

        # 에이전트는 네트워크로 운영 서버에 직접 알림을 보낼 수 있으므로 화면은 이 번호가 맞는 축하 신호만 받아들임
        if phase == "celebrating":
            path = Path(data_dir) / "repair-summary.json"
            path.write_text(json.dumps({**(json.loads(path.read_text()) if path.exists() else {}), "celebrate": body["message_id"]}, ensure_ascii=False, indent=2))

        request = urllib.request.Request(control + "/api/agent/progress", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})

        # 화면 알림이 실패해도 수정 작업은 계속함
        try:
            urllib.request.urlopen(request, timeout=3).close()
        except OSError:
            pass

    return notify


# 에이전트가 수정 전에 남긴 알림에서 가설을 말한 문장만 골라 원인으로 씀
def hypothesis(messages):
    for message in messages:
        for sentence in message.split(". "):
            if "가설" in sentence:
                return sentence.removeprefix("가설: ").removeprefix("가설은 ").strip()[:90]

    return ""


# 화면에 보여 줄 결과 요약을 운영 서버의 데이터 폴더에 저장
def summarize(data_dir, result, out, diff=""):
    judge = Path(result["judge"]) / "data"
    notes = [json.loads(line) for line in (judge / "progress.jsonl").read_text().splitlines()] if (judge / "progress.jsonl").exists() else []
    cause = hypothesis(n["message"] for n in notes)
    decision = json.loads((judge / "bridge-decision.json").read_text()) if (judge / "bridge-decision.json").exists() else {}
    rate = decision.get("customer_success_rate", {})
    added = sum(line.startswith("+") and not line.startswith("+++") for line in diff.splitlines())
    removed = sum(line.startswith("-") and not line.startswith("---") for line in diff.splitlines())
    files = ", ".join(f.removeprefix("traffic-scenario/") for f in (out.get("pr") or {}).get("files", []))
    pr = (out.get("pr") or {})
    value = {"passed": bool(out.get("passed")), "outcome": out.get("outcome"), "before": rate.get("before"), "after": rate.get("after"), "cause": cause,
             "fix": f"{files} +{added}줄 -{removed}줄" if files else "", "pr": pr.get("url") or ("올릴 내용 준비됨" if pr.get("dry_run") else "")}

    if out.get("outcome") == "untouched":
        value.update(cause="정상으로 판정", fix="수정하지 않음", after=(result.get("load") or {}).get("customer_success_rate"),
                     before=(result.get("load") or {}).get("customer_success_rate"))

    (Path(data_dir) / "repair-summary.json").write_text(json.dumps(value, ensure_ascii=False, indent=2))

    return value


# 채택된 수정의 진행 알림을 시작부터 지난 시간과 함께 녹화 파일로 저장
def record(tape, started, result, summary):
    judge = Path(result["judge"]) / "data" / "progress.jsonl"
    # 에이전트가 시험 서버에서 남긴 알림은 심판이 따로 적어 두므로 실행기의 알림과 시간순으로 합침
    steps = tape + ([json.loads(line) for line in judge.read_text().splitlines()] if judge.exists() else [])
    steps = [{"at": round(s["at"] - started, 1), "phase": s["phase"], "message": s["message"]} for s in sorted(steps, key=lambda s: s["at"]) if "at" in s]
    TAPE.parent.mkdir(exist_ok=True)
    TAPE.write_text(json.dumps({"steps": steps, "summary": summary}, ensure_ascii=False, indent=2))


# 녹화해 둔 수정 과정을 같은 시간 간격으로 화면에 다시 보냄. Codex와 시험 서버는 쓰지 않음
def replay(data_dir, control, confirm=False, speed=1.0, wait=time.sleep):
    if not TAPE.exists():
        raise SystemExit(json.dumps({"error": "NO_RECORDING", "message": "녹화가 없습니다. ./demo codex로 실제 수정을 한 번 성공시키면 만들어집니다."}, ensure_ascii=False))

    tape = json.loads(TAPE.read_text())
    notify = notifier(control, data_dir)
    notify("analyzing", "녹화해 둔 수정 과정을 다시 재생합니다. Codex는 실행하지 않습니다.")
    last = 0.0

    # 마지막 알림은 PR을 올린 녹화인지와 이번 요청에 따라 달라지므로 따로 보냄
    for step in tape["steps"][:-1]:
        wait(max(0.0, step["at"] - last) / speed)
        last = step["at"]
        notify(step["phase"], step["message"])

    summary = {**tape["summary"], "pr": "(녹화) " + tape["summary"].get("pr", "")}
    summary.pop("celebrate", None)
    (Path(data_dir) / "repair-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    celebrate = confirm and tape["steps"][-1]["phase"] == "celebrating"
    notify("celebrating" if celebrate else "finished", "녹화 재생이 끝났습니다. " + tape["steps"][-1]["message"])

    return {"replayed": True, "steps": len(tape["steps"]), "celebrated": celebrate}


# 시험 환경에서 고치고 채택된 수정의 PR 준비
def repair(data_dir, control, confirm=False, draft=True, agent=True, model="gpt-6.2-sol", effort="medium", timeout=1800):
    run_id, config = latest_run(data_dir)
    tape, started = [], time.time()
    notify = notifier(control, data_dir, tape)
    notify("analyzing", "운영 서버는 그대로 두고 시험 서버를 따로 준비합니다.")
    dest = Path(tempfile.mkdtemp(prefix="mbm-repair-")) / time.strftime("%H%M%S")
    print(f"시험 환경: {dest}", file=sys.stderr, flush=True)
    result = runner.run_once("live", dest, Path(data_dir) / "catalog.sqlite", agent=agent, model=model, effort=effort, timeout=timeout,
                             load=sample(config), strip=False, notify=notify, relay=(control, str(Path(data_dir).resolve())))
    out = {"production_run": run_id, "test_environment": result["root"], "test_port": result["port"], "load": result.get("load"),
           "outcome": result.get("outcome"), "passed": result.get("passed"), "decisions": result.get("decisions")}

    if result.get("outcome") != "repaired" or not result.get("passed"):
        notify("finished" if result.get("outcome") == "untouched" else "failed",
               "시험 서버에서 정상으로 판정돼 수정하지 않았습니다." if result.get("outcome") == "untouched" else "채택된 수정이 없어 PR을 만들지 않았습니다.")
        summarize(data_dir, result, out)

        return out

    # 시험 환경의 작업 폴더에서 바뀐 내용만 뽑아 PR로 올림
    diff = subprocess.run(["git", "diff", "HEAD", "--", *publish.FILES], cwd=Path(result["workspace"]).parent, capture_output=True, text=True, check=True).stdout
    out["pr"] = publish.publish(Path(result["judge"]) / "data", confirm, draft, diff=diff)
    summary = summarize(data_dir, result, out, diff)
    # PR이 실제로 올라갔을 때만 화면에 축하 연출을 띄움
    if out["pr"].get("published"):
        notify("celebrating", "시험 서버 검증을 통과한 수정을 PR로 올렸습니다. 병합은 사람이 합니다.")
    else:
        notify("finished", "채택된 수정의 PR 내용을 준비했습니다. 운영 서버는 바뀌지 않았습니다.")

    record(tape, started, result, summary)
    out["recording"] = str(TAPE)

    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(prog="evals.repair")
    p.add_argument("--publish", action="store_true")
    p.add_argument("--ready", action="store_true")
    p.add_argument("--skip-agent", action="store_true")
    p.add_argument("--replay", action="store_true", default=bool(os.getenv("MBM_REPAIR_REPLAY")))
    p.add_argument("--speed", type=float, default=float(os.getenv("MBM_REPLAY_SPEED", "1")))
    p.add_argument("--model", default=os.getenv("CODEX_MODEL", "gpt-6.2-sol"))
    p.add_argument("--effort", default=os.getenv("CODEX_EFFORT", "medium"))
    p.add_argument("--timeout", type=int, default=1800)
    args = p.parse_args()
    data = Path(os.getenv("MBM_DATA_DIR", ROOT / "data")).resolve()
    control = os.getenv("MBM_CONTROL_URL", "http://127.0.0.1:8000")

    if args.replay:
        print(json.dumps(replay(data, control, args.publish, args.speed), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(repair(data, control, args.publish, not args.ready, not args.skip_agent, args.model, args.effort, args.timeout), ensure_ascii=False, indent=2))

# 화면의 축하 연출 미리 보기. 켜져 있는 화면에 축하 단계를 보내거나 서버 없이 연출만 띄운다
import argparse
import os
import tempfile
import time
from pathlib import Path

from . import repair


# 서버 없이 수정 단계의 엘프 동작과 결과 요약과 축하 연출을 차례로 보여 주는 화면 실행
def preview(seconds=600):
    import threading

    from frontend.app import TrafficWorld, run_terminal
    from frontend.session import PHASES, Session

    session = Session("http://127.0.0.1:9")
    world = TrafficWorld(session)
    session.run_id, session.celebrate_id = "run-preview", "preview"
    session.run = {"run_id": "run-preview", "status": "completed", "telemetry_complete": True, "agent_phase": "idle", "source_run_id": None,
                   "server_counts": {"received": 6000, "queued": 0, "processing": 0, "succeeded": 2640, "failed": 3360, "cancelled": 0},
                   "client_counts": {"planned": 6000, "sent": 6000, "success": 2640, "failed": 3360, "pending": 0, "dropped": 0},
                   "metrics": {"avg_response_ms": 2400.0, "p95_response_ms": 3100.0, "failure_rate": 0.56, "success_rps": 41.0}}
    sample = {"passed": True, "before": 0.44, "after": 1.0, "cause": "상품 표 전체 조회와 임시 정렬이 대기를 쌓음",
              "fix": "backend/catalog.py +3줄", "pr": "초안 PR 등록", "celebrate": "preview"}

    # 네 초마다 다음 단계로 넘기며 마지막에 결과 요약과 축하 연출을 띄움
    def cycle():
        started = time.monotonic()
        # 줄 선 고객의 모습도 볼 수 있게 화면 배치가 끝난 뒤 대기 중인 요청을 몇 개 넣음
        time.sleep(1)
        session.apply([{"type": "request.received", "request_id": f"r{i}", "customer_id": f"c{i}", "data": {}} for i in range(14)])

        while time.monotonic() - started < seconds:
            for phase in ("analyzing", "modifying", "restarting", "testing", "comparing", "finished", "celebrating", "failed"):
                session.phase, session.agent = phase, PHASES[phase] + ": 미리 보기입니다. q로 종료합니다."
                session.summary = sample if phase in ("finished", "celebrating") else None
                session.celebrate_until = time.monotonic() + 4 if phase == "celebrating" else 0
                time.sleep(4)

    threading.Thread(target=cycle, daemon=True).start()
    run_terminal(world, Path(tempfile.mkdtemp()))


if __name__ == "__main__":
    p = argparse.ArgumentParser(prog="evals.celebrate")
    p.add_argument("--preview", action="store_true")

    if p.parse_args().preview:
        preview()
    else:
        data = Path(os.getenv("MBM_DATA_DIR", repair.ROOT / "data")).resolve()
        control = os.getenv("MBM_CONTROL_URL", "http://127.0.0.1:8000")
        repair.notifier(control, data)("celebrating", "축하 연출 미리 보기입니다.")

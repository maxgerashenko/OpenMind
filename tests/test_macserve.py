import threading
import time

import httpx

from openmind.macserve import make_server


def start(job, key="trig"):
    srv = make_server(job, key, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def test_needs_the_key_and_only_offers_run_now():
    ran = []
    srv, url = start(lambda: ran.append(1) or "ok")
    try:
        assert httpx.get(url + "/health").status_code == 200
        assert httpx.post(url + "/run-now").status_code == 401
        assert httpx.post(url + "/run-now", headers={"Authorization": "Bearer nope"}).status_code == 401
        assert httpx.post(url + "/other", headers={"Authorization": "Bearer trig"}).status_code == 404
        assert httpx.get(url + "/run-now").status_code == 404
        assert ran == []
        assert httpx.post(url + "/run-now", headers={"Authorization": "Bearer trig"}).status_code == 202
        for _ in range(50):
            if ran:
                break
            time.sleep(0.05)
        assert ran == [1]
    finally:
        srv.shutdown()


def test_one_crawl_at_a_time_and_survives_a_failing_job():
    gate = threading.Event()
    calls = []

    def job():
        calls.append(1)
        gate.wait(5)
        raise RuntimeError("boom")

    srv, url = start(job)
    h = {"Authorization": "Bearer trig"}
    try:
        assert httpx.post(url + "/run-now", headers=h).status_code == 202
        assert httpx.post(url + "/run-now", headers=h).status_code == 409
        gate.set()
        for _ in range(50):
            if httpx.post(url + "/run-now", headers=h).status_code == 202:
                break
            time.sleep(0.05)
        assert len(calls) >= 2
    finally:
        gate.set()
        srv.shutdown()

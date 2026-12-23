import logging
import threading

from server.app import run
from server.config import Config


def test_run_releases_the_request_log(certs, tmp_path):
    (tmp_path / "certs").symlink_to(certs.chain.parent)
    config = Config(data_dir=tmp_path, log_requests=True, device_port=0, state_port=0)
    stop = threading.Event()
    stop.set()
    for _ in range(2):
        run(config, stop)
        assert logging.getLogger("syr_local.requests").handlers == []

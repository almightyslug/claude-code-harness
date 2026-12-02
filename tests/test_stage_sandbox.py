import errno
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent.parent / "claude" / "tools"
sys.path.insert(0, str(TOOLS))
import stage  # noqa: E402


class FakeSocket:
    def __init__(self, bind_error: OSError | None) -> None:
        self.bind_error = bind_error

    def __call__(self, *args: object) -> "FakeSocket":
        return self

    def __enter__(self) -> "FakeSocket":
        return self

    def __exit__(self, *args: object) -> None:
        pass

    def bind(self, path: str) -> None:
        if self.bind_error:
            raise self.bind_error


class SandboxCheckTest(unittest.TestCase):
    def check(self, bind_error: OSError | None) -> None:
        env = {k: v for k, v in os.environ.items() if k != stage.SOCKET_CHECK_OFF_VAR}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(stage.socket, "socket", FakeSocket(bind_error)):
            stage.check_outside_sandbox()

    def test_socket_bind_refused_inside_sandbox(self):
        with self.assertRaises(stage.Refusal) as caught:
            self.check(PermissionError(errno.EPERM, "Operation not permitted"))
        self.assertEqual(str(caught.exception), stage.SANDBOX_REFUSAL)

    def test_socket_bind_allowed_outside_sandbox(self):
        self.check(None)


if __name__ == "__main__":
    unittest.main()

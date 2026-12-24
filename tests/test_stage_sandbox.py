import errno
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent.parent / "claude" / "tools"
sys.path.insert(0, str(TOOLS))
import stage  # noqa: E402


class SandboxCheckTest(unittest.TestCase):
    def test_socket_bind_refused_inside_sandbox(self):
        env = {k: v for k, v in os.environ.items() if k != stage.SOCKET_CHECK_OFF_VAR}
        probe = mock.MagicMock()
        probe.__enter__.return_value.bind.side_effect = PermissionError(errno.EPERM, "Operation not permitted")
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(stage.socket, "socket", return_value=probe), self.assertRaises(stage.Refusal):
            stage.check_outside_sandbox()


if __name__ == "__main__":
    unittest.main()

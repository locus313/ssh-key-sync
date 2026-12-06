#!/usr/bin/env python3
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "sync-ssh-keys.sh"


class SyncSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.home = root / "home"
        (self.home / ".ssh").mkdir(parents=True)
        self.authorized = self.home / ".ssh" / "authorized_keys"
        self.authorized.write_text("existing authorization\n")
        self.fixture = root / "download"
        self.marker = root / "labeled"
        self.script = root / "sync-ssh-keys.sh"
        shutil.copy(SCRIPT, self.script)
        (root / "users.conf").write_text(
            'declare -A USER_KEYS=(["sync-test"]="raw:https://example.invalid/keys")\n'
        )
        bin_dir = root / "bin"
        bin_dir.mkdir()
        commands = {
            "id": '#!/bin/sh\nif [ "$1" = sync-test ]; then exit 0; fi\n'
                  'if [ "$1" = -u ] && [ "$2" = sync-test ]; then /usr/bin/id -u; exit; fi\n'
                  'exec /usr/bin/id "$@"\n',
            "getent": '#!/bin/sh\nprintf "sync-test:x:%s:%s::%s:/bin/sh\\n" '
                      '"$(/usr/bin/id -u)" "$(/usr/bin/id -g)" "$TEST_HOME"\n',
            "curl": '#!/bin/sh\nwhile [ "$1" != -o ]; do shift; done\ncp "$TEST_FIXTURE" "$2"\n',
            "chown": "#!/bin/sh\nexit 0\n",
            "selinuxenabled": '#!/bin/sh\n[ "${TEST_SELINUX:-0}" = 1 ]\n',
            "matchpathcon": '#!/bin/sh\n[ "${TEST_CONTEXT_FAIL:-0}" = 0 ] || exit 1\n'
                            '[ "$1" = -n ] && [ "$2" = "$TEST_HOME/.ssh/authorized_keys" ] || exit 1\n'
                            'printf "%s\\n" "system_u:object_r:ssh_home_t:s0"\n',
            "chcon": '#!/bin/sh\n[ "${TEST_LABEL_FAIL:-0}" = 0 ] || exit 1\n'
                     '[ "$1" = "system_u:object_r:ssh_home_t:s0" ] && [ -f "$2" ] || exit 1\n'
                     'touch "$TEST_MARKER"\n',
        }
        for name, content in commands.items():
            path = bin_dir / name
            path.write_text(content)
            path.chmod(0o755)
        self.env = dict(os.environ, PATH=str(bin_dir) + ":" + os.environ["PATH"],
                        TEST_HOME=str(self.home), TEST_FIXTURE=str(self.fixture),
                        TEST_MARKER=str(self.marker))
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f",
                        str(root / "test-key")], check=True)
        self.public_key = (root / "test-key.pub").read_text()

    def sync(self):
        return subprocess.run(["bash", str(self.script)], env=self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def test_invalid_downloads_preserve_existing_keys(self):
        for data in ("", "# comment only\n", "invalid key\n",
                     self.public_key + "invalid key\n"):
            with self.subTest(data=data):
                self.fixture.write_text(data)
                self.assertNotEqual(self.sync().returncode, 0)
                self.assertEqual(self.authorized.read_text(), "existing authorization\n")

    def test_valid_authorized_key_options_are_accepted(self):
        data = '# comment\n' + self.public_key + 'command="echo ok",no-agent-forwarding ' + self.public_key.rstrip("\n")
        self.fixture.write_text(data)
        self.assertEqual(self.sync().returncode, 0)
        self.assertEqual(self.authorized.read_text(), data)

    def test_selinux_labeling_failure_preserves_existing_keys(self):
        self.fixture.write_text(self.public_key)
        self.env["TEST_SELINUX"] = "1"
        for failed_tool in ("TEST_CONTEXT_FAIL", "TEST_LABEL_FAIL"):
            with self.subTest(failed_tool=failed_tool):
                self.env[failed_tool] = "1"
                self.assertNotEqual(self.sync().returncode, 0)
                self.assertEqual(self.authorized.read_text(), "existing authorization\n")
                del self.env[failed_tool]

    def test_selinux_labels_staged_file(self):
        self.fixture.write_text(self.public_key)
        self.env["TEST_SELINUX"] = "1"
        self.assertEqual(self.sync().returncode, 0)
        self.assertTrue(self.marker.exists())
        self.assertEqual(self.authorized.read_text(), self.public_key)


if __name__ == "__main__":
    unittest.main()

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
        self.chown_log = root / "chown.log"
        self.mv_log = root / "mv.log"
        self.escape = root / "escape"
        self.escape.mkdir()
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
            "chown": '#!/bin/sh\n[ "${TEST_CHOWN_FAIL:-0}" = 0 ] || exit 1\n'
                     'printf "%s\\n" "$*" >> "$TEST_CHOWN_LOG"\n'
                     'if [ "${TEST_SWAP_SSH:-0}" = 1 ]; then\n'
                     '  /usr/bin/mv "$TEST_HOME/.ssh" "$TEST_HOME/.ssh-original" || exit 1\n'
                     '  ln -s "$TEST_ESCAPE_DIR" "$TEST_HOME/.ssh" || exit 1\n'
                     'fi\n',
            "chmod": '#!/bin/sh\n[ "${TEST_CHMOD_FAIL:-0}" = 0 ] || exit 1\n'
                     'exec /usr/bin/chmod "$@"\n',
            "mv": '#!/bin/sh\n[ "${TEST_MV_FAIL:-0}" = 0 ] || exit 1\n'
                  '[ "$(stat -c %d "$2")" = "$(stat -c %d "$(dirname "$3")")" ] || exit 2\n'
                  'printf "%s\\n" "same-filesystem" >> "$TEST_MV_LOG"\n'
                  'exec /usr/bin/mv "$@"\n',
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
                        TEST_MARKER=str(self.marker), TEST_CHOWN_LOG=str(self.chown_log),
                        TEST_MV_LOG=str(self.mv_log), TEST_ESCAPE_DIR=str(self.escape),
                        TMPDIR=str(root))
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

    def test_symlink_paths_are_rejected(self):
        self.fixture.write_text(self.public_key)
        original_ssh = self.home / ".ssh-original"
        (self.home / ".ssh").rename(original_ssh)
        (self.home / ".ssh").symlink_to(self.escape, target_is_directory=True)
        result = self.sync()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Refusing symlink .ssh directory", result.stdout + result.stderr)
        self.assertEqual((original_ssh / "authorized_keys").read_text(),
                         "existing authorization\n")
        self.assertFalse((self.escape / "authorized_keys").exists())

        (self.home / ".ssh").unlink()
        original_ssh.rename(self.home / ".ssh")
        external_keys = self.escape / "authorized_keys"
        external_keys.write_text("external authorization\n")
        self.authorized.unlink()
        self.authorized.symlink_to(external_keys)
        result = self.sync()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Refusing to write through symlink authorized_keys",
                      result.stdout + result.stderr)
        self.assertEqual(external_keys.read_text(), "external authorization\n")

    def test_path_is_rechecked_before_replacement(self):
        self.fixture.write_text(self.public_key)
        self.env["TEST_SWAP_SSH"] = "1"
        result = self.sync()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Refusing symlink .ssh directory", result.stdout + result.stderr)
        self.assertEqual((self.home / ".ssh-original" / "authorized_keys").read_text(),
                         "existing authorization\n")
        self.assertFalse((self.escape / "authorized_keys").exists())

    def test_replacement_failures_preserve_existing_keys(self):
        self.fixture.write_text(self.public_key)
        failures = {
            "TEST_CHOWN_FAIL": "Failed to set ownership of staged authorized_keys",
            "TEST_CHMOD_FAIL": "Failed to set permissions on staged authorized_keys",
            "TEST_MV_FAIL": "Failed to install authorized_keys",
        }
        for flag, message in failures.items():
            with self.subTest(flag=flag):
                self.env[flag] = "1"
                result = self.sync()
                del self.env[flag]
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stdout + result.stderr)
                self.assertEqual(self.authorized.read_text(), "existing authorization\n")

    def test_cross_filesystem_staging_fails_without_replacing_keys(self):
        shared_memory = Path("/dev/shm")
        if not shared_memory.is_dir():
            self.skipTest("/dev/shm is unavailable")
        with tempfile.TemporaryDirectory(dir=shared_memory) as temp_dir:
            if os.stat(temp_dir).st_dev == os.stat(self.home).st_dev:
                self.skipTest("/dev/shm shares the target filesystem")
            self.fixture.write_text(self.public_key)
            self.env["TMPDIR"] = temp_dir
            result = self.sync()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("across filesystems", result.stdout + result.stderr)
        self.assertEqual(self.authorized.read_text(), "existing authorization\n")
        self.assertFalse(self.mv_log.exists())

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

    def test_identical_keys_are_not_replaced(self):
        self.authorized.write_text(self.public_key)
        self.fixture.write_text(self.public_key)
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.mv_log.exists())

    def test_successful_replacement_is_atomic_with_expected_metadata(self):
        self.fixture.write_text(self.public_key)
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.authorized.read_text(), self.public_key)
        self.assertEqual(self.authorized.stat().st_mode & 0o777, 0o600)
        self.assertIn("same-filesystem", self.mv_log.read_text())
        self.assertIn(f"sync-test:{os.getgid()} ", self.chown_log.read_text())


if __name__ == "__main__":
    unittest.main()

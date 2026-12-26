# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""setup.sh: backup, rollback and clean-up (ADR 0031), with stand-ins for docker and curl."""

import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "ghcr.io/reschcloud/podcast-radio"
STUBS = {
    "id": "echo 0",
    "sleep": "",
    "df": 'echo header; echo "disk 99999999 0 $FREE_KB 0% /"',
    "docker": r"""echo "docker $*" >>"$LOG"
case "$*" in
  "images "*) cat "$IMAGES" ;;
  "info -f"*) echo / ;;
  "rmi "*) grep -v -e "${2##*:} " -e " $2$" "$IMAGES" >"$IMAGES.new"; mv "$IMAGES.new" "$IMAGES" ;;
  "compose ps -q"*) echo app ;;
  "inspect "*) if grep -q '^PODCAST_RADIO_VERSION=9.9.9$' .env && [ -n "$BROKEN" ]; then
      echo "exited 0"
    else echo "running 0 healthy"; fi ;;
esac""",
    "curl": r"""out=""; url=""; code=""
while [ $# -gt 0 ]; do
  case "$1" in -o) out="$2"; shift ;; -w) code=1; shift ;; -H) shift ;; -*) ;; *) url="$1" ;; esac
  shift
done
case "$url" in
  */releases*) echo '"tag_name": "v9.9.9"' ;;
  */manifests/*) [ -z "$code" ] || printf 200 ;;
  */v9.9.9/docs/*) ;;
  */v9.9.9/*) cp "$SOURCE/${url##*/}" "$out" ;;
esac""",
}


class SetupScript(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.app = self.base / "app"
        (self.app / "data").mkdir(parents=True)
        (self.app / "backups").mkdir()
        (self.base / "bin").mkdir()
        for name, body in STUBS.items():
            stub = self.base / "bin" / name
            stub.write_text(f"#!/bin/sh\n{body}\n")
            stub.chmod(0o755)
        for name in ("setup.sh", ".env.example"):
            shutil.copy(ROOT / name, self.app)
        (self.app / "compose.yaml").write_text("old\n")
        (self.app / ".env").write_text(
            "PODCAST_RADIO_VERSION=2.0.0\nPODCAST_RADIO_ADMIN_PASSWORD=secret-secret-1\n"
        )
        (self.app / ".env").chmod(0o600)
        (self.app / "data" / "app.db").write_text("database")
        (self.app / "data" / "media").mkdir()
        (self.app / "data" / "media" / "episode.mp3").write_text("audio")
        self.images = self.base / "images"
        self.images.write_text(
            f"{IMAGE} 2.0.0 installed\n{IMAGE} 1.9.0 old\n{IMAGE} <none> lost\n"
            "other/app 1.0 other\n"
        )

    def run_setup(self, *args, broken="", free_mb=5000):
        log = self.base / "log"
        log.write_text("")
        env = {
            **os.environ,
            "PATH": f"{self.base / 'bin'}:{os.environ['PATH']}",
            "LOG": str(log),
            "BROKEN": broken,
            "SOURCE": str(ROOT),
            "FREE_KB": str(free_mb * 1024),
            "IMAGES": str(self.images),
        }
        done = subprocess.run(
            ["sh", "./setup.sh", *args, "--yes"],
            cwd=self.app,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            start_new_session=True,
        )
        self.log = log.read_text()
        self.output = done.stdout + done.stderr + self.log
        return done.returncode

    def backups(self):
        return sorted(p.name for p in (self.app / "backups").iterdir())

    def old_backups(self, *names):
        for age, name in enumerate(names, 1):  # the newest first
            path = self.app / "backups" / name
            path.write_text("no archive")
            os.utime(path, (10**9 - age, 10**9 - age))

    def allow_rollback(self):
        script = self.app / "setup.sh"  # --yes answers this question with no
        script.write_text(script.read_text().replace('confirm "Roll back now?" n', "true"))

    def env_version(self):
        return (self.app / ".env").read_text().splitlines()[0]

    def test_update_cleans_up_only_its_own_images(self):
        self.assertEqual(self.run_setup("update"), 0, self.output)
        self.assertEqual(self.env_version(), "PODCAST_RADIO_VERSION=9.9.9")
        self.assertIn("secret-secret-1", (self.app / ".env").read_text())
        self.assertEqual((self.app / ".env").stat().st_mode & 0o777, 0o600)
        self.assertEqual(
            [x.split()[2] for x in self.images.read_text().splitlines()], ["installed", "other"]
        )
        self.assertLess(self.log.index("docker rmi"), self.log.index("compose pull"))

    def test_rollback_brings_the_data_back(self):
        self.assertEqual(self.run_setup("update"), 0, self.output)
        (self.app / "data" / "app.db").write_text("new")
        self.allow_rollback()
        self.assertEqual(self.run_setup("rollback"), 0, self.output)
        self.assertEqual((self.app / "data" / "app.db").read_text(), "database")
        self.assertEqual(self.env_version(), "PODCAST_RADIO_VERSION=2.0.0")
        # episodes are not in the archive and stay (ADR 0024)
        self.assertEqual((self.app / "data" / "media" / "episode.mp3").read_text(), "audio")
        archive = next((self.app / "backups").glob("pre-update-*"))
        with tarfile.open(archive) as tar:
            self.assertFalse([n for n in tar.getnames() if "media" in n])

    def test_unhealthy_release_is_rolled_back(self):
        self.assertEqual(self.run_setup("update", broken="1"), 1)
        self.assertEqual(self.env_version(), "PODCAST_RADIO_VERSION=2.0.0", self.output)
        self.assertEqual((self.app / "data" / "app.db").read_text(), "database")

    def test_broken_archive_does_not_cost_the_data(self):
        self.old_backups("pre-update-v1.9.0-1.tar.gz")
        self.allow_rollback()
        self.assertEqual(self.run_setup("rollback"), 1)
        self.assertIn("Could not restore", self.output)
        self.assertEqual((self.app / "data" / "app.db").read_text(), "database")
        self.assertNotIn("compose down", self.log)

    def test_makes_room_before_a_new_backup(self):
        manual = [f"podcast-radio-{n}.tar.gz" for n in range(9)]
        self.old_backups(*manual, "pre-update-v1.9.0-1.tar.gz", "podcast-radio-x.tar.gz.partial")
        self.assertEqual(self.run_setup("backup"), 0, self.output)
        left = self.backups()
        self.assertEqual(len(left), 7, left)
        self.assertIn("pre-update-v1.9.0-1.tar.gz", left)  # the oldest, but needed for a rollback
        self.assertEqual([n for n in manual if n in left], manual[:5])

    def test_full_disk_changes_nothing(self):
        self.assertEqual(self.run_setup("update", free_mb=400), 1)
        self.assertEqual(self.env_version(), "PODCAST_RADIO_VERSION=2.0.0")
        self.assertNotIn("compose stop", self.log)
        self.assertEqual(self.run_setup("backup", free_mb=100), 1)
        self.assertNotIn("compose stop", self.log)
        self.assertEqual(self.backups(), [])


if __name__ == "__main__":
    unittest.main()

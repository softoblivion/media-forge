"""tools and procs: discovery, version parsing, verified ffmpeg install, capability probe, process control."""

from __future__ import annotations

import functools
import hashlib
import http.server
import json
import shutil
import sys
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from media_forge.core import procs, tools
from media_forge.core.paths import AppPaths

from tests.core_support import FFMPEG, ScratchCase, needs_ffmpeg


class LocalServer:
    """A static HTTP server on 127.0.0.1 serving one folder (for download tests)."""

    def __init__(self, folder: Path) -> None:
        handler = functools.partial(_QuietHandler, directory=str(folder))
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> "LocalServer":
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass


class ParseTest(unittest.TestCase):
    def test_version(self):
        self.assertEqual(tools.parse_ffmpeg_version("ffmpeg version 9.0.2-full_build-www.gyan.dev Copyright"),
                         "9.0.2")
        self.assertEqual(tools.parse_ffmpeg_version("ffmpeg version n7.1 Copyright"), "7.1")
        self.assertEqual(tools.parse_ffmpeg_version("ffmpeg version N-118000-gabc123-20260101 Copyright"),
                         "N-118000")
        self.assertIsNone(tools.parse_ffmpeg_version("nothing"))

    def test_sums(self):
        sha = "a" * 64
        sums = tools.parse_sums(f"{sha}  ffmpeg-master-latest-win64-gpl.zip\n{'b' * 64} *other.zip\njunk\n")
        self.assertEqual(sums["ffmpeg-master-latest-win64-gpl.zip"], sha)
        self.assertEqual(sums["other.zip"], "b" * 64)

    def test_progress_parser(self):
        blocks = []
        parser = procs.ProgressParser(blocks.append)
        for line in ["frame=10", "out_time_us=500000", "speed=2.5x", "progress=continue", "out_time_us=N/A",
                     "progress=end"]:
            parser.feed(line)
        self.assertEqual(len(blocks), 2)
        self.assertEqual(procs.out_time_seconds(blocks[0]), 0.5)
        self.assertEqual(procs.speed_factor(blocks[0]), 2.5)
        self.assertIsNone(procs.out_time_seconds(blocks[1]))


class InstallTest(ScratchCase):
    def _fake_release(self, folder: Path) -> str:
        folder.mkdir(parents=True, exist_ok=True)
        zpath = folder / tools.FFMPEG_ZIP
        exe = Path(sys.executable).read_bytes()[:4096]
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("ffmpeg-master-latest-win64-gpl/bin/ffmpeg.exe", exe)
            zf.writestr("ffmpeg-master-latest-win64-gpl/bin/ffprobe.exe", exe + b"probe")
            zf.writestr("ffmpeg-master-latest-win64-gpl/doc/readme.txt", "doc")
        sha = hashlib.sha256(zpath.read_bytes()).hexdigest()
        (folder / tools.FFMPEG_SUMS).write_text(f"{sha}  {tools.FFMPEG_ZIP}\n", encoding="utf-8")
        return sha

    def test_find_prefers_bin(self):
        paths = AppPaths(home=self.out / "find")
        paths.ensure()
        found = tools.find_ffmpeg(paths, use_path=False)
        self.assertIsNone(found)
        paths.binary("ffmpeg.exe").write_bytes(b"x")
        paths.binary("ffprobe.exe").write_bytes(b"x")
        found = tools.find_ffmpeg(paths)
        self.assertEqual(found.source, "bin")
        self.assertEqual(Path(found.ffmpeg), paths.binary("ffmpeg.exe"))

    def test_verified_download_and_extract(self):
        release = self.out / "release"
        sha = self._fake_release(release)
        paths = AppPaths(home=self.out / "install")
        paths.ensure()
        seen = []
        with LocalServer(release) as server:
            tool = tools.download_ffmpeg(paths, on_progress=lambda d, t: seen.append(d), base_url=server.url)
        self.assertEqual(tool.source, "bin")
        self.assertTrue(paths.binary("ffmpeg.exe").is_file())
        self.assertTrue(paths.binary("ffprobe.exe").is_file())
        self.assertFalse(list(paths.bin_dir.glob("*.part")))
        self.assertFalse(list(paths.cache_dir.glob("*.part")))
        self.assertIn(sha, paths.versions_file.read_text(encoding="utf-8"))
        self.assertTrue(seen)

    def test_checksum_mismatch_installs_nothing(self):
        release = self.out / "release_bad"
        self._fake_release(release)
        (release / tools.FFMPEG_SUMS).write_text(f"{'0' * 64}  {tools.FFMPEG_ZIP}\n", encoding="utf-8")
        paths = AppPaths(home=self.out / "install_bad")
        paths.ensure()
        with LocalServer(release) as server, self.assertRaises(tools.DownloadError):
            tools.download_ffmpeg(paths, base_url=server.url)
        self.assertFalse(paths.binary("ffmpeg.exe").exists())
        self.assertFalse(list(paths.cache_dir.glob("*.part")))


@needs_ffmpeg
class CapabilitiesTest(unittest.TestCase):
    def test_probe(self):
        tool = tools.FFmpeg(FFMPEG, shutil.which("ffprobe"), "path")
        caps = tools.probe_capabilities(tool)
        self.assertEqual(caps["ffmpeg"], "ready")
        self.assertTrue(caps["ffmpeg_version"])
        self.assertIn("libx264", caps["encoders"])
        self.assertEqual(set(caps["nvenc"]), {"h264", "h265", "av1"})
        self.assertIsInstance(caps["avif"], bool)
        public = tools.public_capabilities({**caps, "models": {}})
        self.assertNotIn("encoders", public)
        missing = tools.probe_capabilities(None)
        self.assertEqual(missing["ffmpeg"], "missing")
        self.assertFalse(any(missing["nvenc"].values()))


class CapabilityRecordTest(ScratchCase):
    """A start whose ffmpeg, ffprobe and display drivers are the ones of an earlier start runs no tool: the earlier
    probe's result is read from `bin/capabilities.json` (its NVENC test encodes start CUDA, which holds up WebView2's
    GPU start and with it the first frame of the window)."""

    FIRST = {"ffmpeg_version": "9.0.2", "encoders": ["h264_nvenc", "libx264"],
             "nvenc": {"h264": True, "h265": False, "av1": False}, "gpu_name": "Test GPU"}

    def setUp(self) -> None:
        home = self.out / f"home_{self._testMethodName}"
        self.paths = AppPaths(home=home)
        self.paths.ensure()
        self.tool_dir = self.out / f"tools_{self._testMethodName}"
        self.tool_dir.mkdir(parents=True, exist_ok=True)
        (self.tool_dir / "ffmpeg.exe").write_bytes(b"ffmpeg")
        (self.tool_dir / "ffprobe.exe").write_bytes(b"ffprobe")
        self.tool = tools.FFmpeg(str(self.tool_dir / "ffmpeg.exe"), str(self.tool_dir / "ffprobe.exe"), "path")
        self.drivers = [["Test GPU", "32.0.16.1742", "pci\\ven_10de&dev_2705"]]
        self.result = dict(self.FIRST)
        self.probes = 0
        no_tool = tools.probe_capabilities(None)

        def probe(tool):
            if tool is None:
                return json_copy(no_tool)
            self.probes += 1
            caps = json_copy(no_tool)
            caps.update(ffmpeg="ready", ffmpeg_path=tool.ffmpeg, **json_copy(self.result))
            return caps

        patches = [mock.patch.object(tools, "probe_capabilities", probe),
                   mock.patch.object(tools, "display_drivers", lambda: json_copy(self.drivers))]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def caps(self) -> dict:
        return tools.capabilities(self.tool, self.paths)

    def test_unchanged_tools_and_drivers_are_not_probed_again(self):
        first = self.caps()
        second = self.caps()
        self.assertEqual(self.probes, 1)
        for key in ("ffmpeg", "ffmpeg_version", "ffmpeg_path", "encoders", "nvenc", "gpu_name", "avif", "heif"):
            self.assertEqual(second[key], first[key], key)
        self.assertTrue(self.paths.capabilities_file.is_file())

    def test_a_changed_ffmpeg_is_probed_again(self):
        self.caps()
        (self.tool_dir / "ffmpeg.exe").write_bytes(b"ffmpeg, a newer build")
        self.result["ffmpeg_version"] = "9.1"
        self.assertEqual(self.caps()["ffmpeg_version"], "9.1")
        self.assertEqual(self.probes, 2)

    def test_another_ffmpeg_path_is_probed_again(self):
        self.caps()
        other = self.out / f"other_{self._testMethodName}"
        other.mkdir(parents=True, exist_ok=True)
        for name in ("ffmpeg.exe", "ffprobe.exe"):
            (other / name).write_bytes((self.tool_dir / name).read_bytes())
        self.tool = tools.FFmpeg(str(other / "ffmpeg.exe"), str(other / "ffprobe.exe"), "bin")
        self.assertEqual(self.caps()["ffmpeg_path"], str(other / "ffmpeg.exe"))
        self.assertEqual(self.probes, 2)

    def test_a_changed_display_driver_is_probed_again(self):
        self.caps()
        self.drivers = [["Test GPU", "32.0.16.1800", "pci\\ven_10de&dev_2705"]]
        self.result["nvenc"] = {"h264": True, "h265": True, "av1": True}
        self.assertTrue(self.caps()["nvenc"]["av1"])
        self.assertEqual(self.probes, 2)

    def test_an_old_record_is_probed_again(self):
        self.caps()
        record = json.loads(self.paths.capabilities_file.read_text(encoding="utf-8"))
        record["probed_at"] -= tools.CAPS_RECORD_MAX_AGE + 60
        self.paths.capabilities_file.write_text(json.dumps(record), encoding="utf-8")
        self.caps()
        self.assertEqual(self.probes, 2)

    def test_a_failed_probe_is_tried_again_next_time(self):
        self.result.update(ffmpeg_version=None, encoders=[])
        self.caps()
        self.caps()
        self.assertEqual(self.probes, 2)

    def test_an_unreadable_record_is_probed_again_and_replaced(self):
        self.paths.capabilities_file.write_text("{not json", encoding="utf-8")
        self.assertEqual(self.caps()["gpu_name"], "Test GPU")
        self.assertEqual(self.probes, 1)
        self.caps()
        self.assertEqual(self.probes, 1)

    def test_no_tool_is_never_recorded(self):
        caps = tools.capabilities(None, self.paths)
        self.assertEqual(caps["ffmpeg"], "missing")
        self.assertFalse(self.paths.capabilities_file.exists())

    def test_display_drivers_reads_the_registry_without_a_process(self):
        mock.patch.stopall()
        with mock.patch.object(procs, "run", side_effect=AssertionError("no process")):
            drivers = tools.display_drivers()
        self.assertIsInstance(drivers, list)
        for entry in drivers:
            self.assertEqual(len(entry), 3)
            self.assertTrue(all(isinstance(v, str) for v in entry))


def json_copy(value):
    return json.loads(json.dumps(value))


class ProcsTest(ScratchCase):
    def test_run_and_capture(self):
        res = procs.run([sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr)"],
                        capture=True)
        self.assertEqual(res.returncode, 0)
        self.assertEqual(res.stdout.strip(), b"out")
        self.assertEqual(res.stderr, ["err"])

    def test_missing_executable(self):
        res = procs.run([str(self.out / "nope.exe")])
        self.assertIsNone(res.returncode)
        self.assertTrue(res.start_error)

    def test_cancel_kills_tree(self):
        marker = self.out / "child_alive.txt"
        child = self.out / "child.py"
        child.write_text("import pathlib, sys, time\ntime.sleep(3)\npathlib.Path(sys.argv[1]).write_text('alive')\n",
                         encoding="utf-8")
        parent = self.out / "parent.py"
        parent.write_text("import subprocess, sys, time\nsubprocess.Popen([sys.executable, sys.argv[1], sys.argv[2]])\n"
                          "time.sleep(30)\n", encoding="utf-8")
        cancel = threading.Event()
        threading.Timer(1.5, cancel.set).start()
        start = time.monotonic()
        res = procs.run([sys.executable, str(parent), str(child), str(marker)], cancel=cancel)
        self.assertTrue(res.cancelled)
        self.assertLess(time.monotonic() - start, 10)
        time.sleep(3.5)
        self.assertFalse(marker.exists(), "the grandchild survived the cancel")

    def test_timeout(self):
        res = procs.run([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.5)
        self.assertTrue(res.timed_out)

    def test_a_process_that_outlives_its_job_kill_is_waited_for_after_the_kill(self):
        import io
        import subprocess
        from unittest import mock

        calls = []

        class Proc:  # survives the job kill and the 10 s wait; ends once killed directly
            stdout, stderr, returncode = io.BytesIO(b""), io.BytesIO(b""), None

            def wait(self, timeout=None):
                calls.append(("wait", timeout))
                if self.returncode is None:
                    raise subprocess.TimeoutExpired("ffmpeg", timeout)
                return self.returncode

            def kill(self):
                calls.append(("kill", None))
                self.returncode = 1

        cancel = threading.Event()
        cancel.set()
        job = mock.Mock()
        with mock.patch.object(procs, "spawn", return_value=Proc()):
            res = procs.run(["ffmpeg"], cancel=cancel, job=job)
        self.assertTrue(res.cancelled)
        self.assertEqual(calls[-2:], [("kill", None), ("wait", 5)])


if __name__ == "__main__":
    unittest.main()

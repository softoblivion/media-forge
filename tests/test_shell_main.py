"""Entry-point helpers: arguments, UI folder, port range, data paths, single instance, fake engine loading."""

from __future__ import annotations

import os
import sys
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from media_forge.shell import main  # noqa: E402


class MainHelpersTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(main.WINDOW_TITLE, "Media Forge")
        self.assertEqual(main.MUTEX_NAME, "Local\\MediaForge.SingleInstance")
        self.assertEqual(main.BACKGROUND, "#04070f")
        self.assertEqual(main.START_SIZE, (630, 840))
        self.assertEqual(main.SIZE_LADDER[-1], (480, 640))
        self.assertEqual(main.MIN_SIZE, (480, 640))          # the smallest designed size is the minimum window
        self.assertEqual(main.HTTP_PORT_FIRST, 42101)

    def test_parse_args(self):
        args = main.parse_args(["--debug", "--fake", "--ui-dir", "C:\\ui"])
        self.assertTrue(args.debug and args.fake)
        self.assertEqual(args.ui_dir, "C:\\ui")
        self.assertFalse(main.parse_args([]).debug)
        self.assertEqual(main.parse_args([]).files, [])

    def test_parse_args_takes_files_as_absolute_paths(self):
        # Open with / Send To / a file dropped on the exe: the shell passes the paths as plain arguments.
        args = main.parse_args(["clip one.mp4", "--debug", "C:\\media\\photo.jpg"])
        self.assertTrue(args.debug)
        self.assertEqual(args.files, [os.path.abspath("clip one.mp4"), "C:\\media\\photo.jpg"])

    def test_a_file_whose_name_starts_with_a_dash_is_a_file(self):
        args = main.parse_args(["-1.mp4", "--debug", "-h.jpg", "--fake", "--ui-dir", "C:\\ui", "--deb"])
        self.assertTrue(args.debug and args.fake)
        self.assertEqual(args.ui_dir, "C:\\ui")
        self.assertEqual(args.files, [os.path.abspath("-1.mp4"), os.path.abspath("-h.jpg"), os.path.abspath("--deb")])

    def test_closing_the_window_stops_the_hand_over_first(self):
        class Event:
            def __init__(self):
                self.handlers = []

            def __iadd__(self, handler):
                self.handlers.append(handler)
                return self

        order = []
        window = type("Window", (), {})()
        window.events = type("Events", (), {})()
        window.events.shown, window.events.loaded, window.events.closing = Event(), Event(), Event()
        bridge = mock.Mock(_shutdown=lambda: order.append("shutdown"))
        receiver = mock.Mock(stop=lambda: order.append("receiver"))
        main._wire_window_events(window, bridge, None, receiver)
        window.events.closing.handlers[0]()
        self.assertEqual(order, ["receiver", "shutdown"])

    def test_ui_dir(self):
        self.assertEqual(main.resolve_ui_dir(), Path(main.__file__).resolve().parents[1] / "ui")
        self.assertEqual(main.resolve_ui_dir("C:\\x\\ui"), Path("C:\\x\\ui").resolve())
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "_MEIPASS", "C:\\mei", create=True):
            self.assertEqual(main.resolve_ui_dir(), Path("C:\\mei") / "media_forge" / "ui")

    def test_shell_paths_from_core_paths(self):
        class CorePaths:
            home = Path("C:\\data")
            log_dir = Path("C:\\data\\logs")
            webview_dir = Path("C:\\data\\webview")
            updates_dir = Path("C:\\data\\updates")

        paths = main.ShellPaths(CorePaths())
        self.assertEqual(paths.webview_dir, Path("C:\\data\\webview"))
        self.assertIsNone(paths.exe_path)

    def test_second_instance_brings_first_to_front(self):
        with mock.patch("media_forge.shell.winutil.acquire_single_instance", return_value=None), \
                mock.patch("media_forge.shell.winutil.bring_window_to_front") as front:
            self.assertEqual(main.main([]), 0)
        front.assert_called_once_with("Media Forge")

    def test_second_instance_hands_its_files_to_the_first(self):
        with mock.patch("media_forge.shell.winutil.acquire_single_instance", return_value=None), \
                mock.patch("media_forge.shell.winutil.bring_window_to_front") as front, \
                mock.patch("media_forge.shell.winutil.message_box") as box, \
                mock.patch("media_forge.shell.instance.hand_over", return_value="sent") as send:
            self.assertEqual(main.main(["C:\\media\\a.mp4"]), 0)
        self.assertEqual(send.call_args.args, (["C:\\media\\a.mp4"],))
        front.assert_called_once_with("Media Forge")
        box.assert_not_called()

    def test_second_instance_without_files_sends_nothing(self):
        with mock.patch("media_forge.shell.winutil.acquire_single_instance", return_value=None), \
                mock.patch("media_forge.shell.winutil.bring_window_to_front"), \
                mock.patch("media_forge.shell.instance.hand_over") as send:
            self.assertEqual(main.main(["--debug"]), 0)
        send.assert_not_called()

    def test_second_instance_says_so_when_the_first_does_not_answer(self):
        with mock.patch("media_forge.shell.winutil.acquire_single_instance", return_value=None), \
                mock.patch("media_forge.shell.winutil.bring_window_to_front"), \
                mock.patch("media_forge.shell.winutil.message_box") as box, \
                mock.patch("media_forge.shell.instance.hand_over", return_value="no answer"):
            self.assertEqual(main.main(["C:\\media\\a.mp4"]), 0)
        box.assert_called_once_with("Media Forge", main.MSG_NOT_HANDED_OVER, error=True)

    def test_second_instance_names_a_refusal_by_the_open_window(self):
        with mock.patch("media_forge.shell.winutil.acquire_single_instance", return_value=None) as acquire, \
                mock.patch("media_forge.shell.winutil.bring_window_to_front"), \
                mock.patch("media_forge.shell.winutil.message_box") as box, \
                mock.patch("media_forge.shell.instance.hand_over", return_value="refused"):
            self.assertEqual(main.main(["C:\\media\\a.mp4"]), 0)
        box.assert_called_once_with("Media Forge", main.MSG_HAND_OVER_REFUSED, error=True)
        self.assertEqual(acquire.call_count, 1)  # a refusal is final: no wait for the mutex

    def test_fake_module_loads(self):
        module = main.load_fake_module()
        engine = module.FakeEngine(lambda *_: None, "0.1.0")
        self.assertIn("items", engine.state())


class WindowSettingsTest(unittest.TestCase):
    PRIMARY = ((0, 0, 1920, 1032), 1.0, True)
    SECOND = ((1920, 0, 4480, 1400), 1.5, False)

    def test_window_settings_read_safely(self):
        bounds = {"x": 1, "y": 2, "width": 630, "height": 840}
        self.assertEqual(main.window_settings({"ui_scale": 150, "window_bounds": bounds}), (150, bounds))
        self.assertEqual(main.window_settings({"ui_scale": "x", "window_bounds": {"x": 1}}), (100, None))
        self.assertEqual(main.window_settings(None), (100, None))

    def test_window_settings_are_read_from_the_file_before_the_engine_exists(self):
        folder = Path(os.environ.get("MEDIA_FORGE_HOME") or os.environ.get("TEMP", ".")) / f"winset_{uuid.uuid4().hex}"
        folder.mkdir(parents=True)
        path = folder / "settings.json"
        self.assertEqual(main.read_window_settings(path), (100, None))  # no file yet: the first start
        bounds = {"x": 10, "y": 20, "width": 600, "height": 800}
        path.write_text('{"ui_scale": 125, "window_bounds": %s}' % str(bounds).replace("'", '"'), encoding="utf-8")
        self.assertEqual(main.read_window_settings(path), (125, bounds))
        path.write_text("{not json", encoding="utf-8")
        self.assertEqual(main.read_window_settings(path), (100, None))
        self.assertEqual(path.read_text(encoding="utf-8"), "{not json")  # repairing the file is the engine's job
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["settings.json"])

    def test_the_engine_is_created_once_when_the_window_shows(self):
        class Event:
            def __init__(self):
                self.handlers = []

            def __iadd__(self, handler):
                self.handlers.append(handler)
                return self

        window = type("Window", (), {"native": None})()
        window.events = type("Events", (), {})()
        window.events.shown, window.events.loaded, window.events.closing = Event(), Event(), Event()
        bridge = mock.Mock(_start_updates=lambda: None)
        started = []
        main._wire_window_events(window, bridge, None, None, (100, None), lambda: started.append(1))
        self.assertEqual(started, [])  # nothing before the window is on screen
        window.events.shown.handlers[0]()
        window.events.shown.handlers[0]()
        self.assertEqual(started, [1])

    def test_the_engine_handle_waits_for_the_engine(self):
        handle = main.EngineHandle()
        engine = mock.Mock()
        engine.get_settings.return_value = {"theme": "nova"}

        def create():
            time.sleep(0.2)
            return engine

        ready = []
        self.assertTrue(handle.begin(create, on_ready=ready.append))
        self.assertFalse(handle.begin(create))  # once
        self.assertEqual(handle.get_settings(), {"theme": "nova"})  # waited for the engine
        deadline = time.monotonic() + 5
        while not ready and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(ready, [engine])

    def test_an_engine_that_failed_or_never_began_is_unavailable_at_once(self):
        never = main.EngineHandle()
        start = time.monotonic()
        with self.assertRaises(main.EngineUnavailable):
            never.cancel_all()
        self.assertIsNone(getattr(never, "save_settings", None))  # a shutdown never waits for an engine that won't come
        self.assertLess(time.monotonic() - start, 0.5)
        failed = main.EngineHandle()
        errors = []
        failed.begin(lambda: (_ for _ in ()).throw(RuntimeError("no core")), on_error=errors.append)
        with self.assertRaises(main.EngineUnavailable):
            failed.state()
        deadline = time.monotonic() + 5
        while not errors and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual([str(e) for e in errors], ["no core"])

    def test_initial_args_without_bounds_are_the_start_size(self):
        self.assertEqual(main.initial_window_args(100, None, [self.PRIMARY]), {"width": 630, "height": 840})
        self.assertEqual(main.initial_window_args(100, {"x": 0, "y": 0, "width": 630, "height": 840}, []),
                         {"width": 630, "height": 840})

    def test_initial_args_restore_in_logical_px_of_the_primary_monitor(self):
        bounds = {"x": 300, "y": 80, "width": 700, "height": 900}
        self.assertEqual(main.initial_window_args(100, bounds, [self.PRIMARY]),
                         {"x": 300, "y": 80, "width": 700, "height": 900})
        self.assertEqual(main.initial_window_args(125, bounds, [self.PRIMARY]),
                         {"x": 300, "y": 0, "width": 875, "height": 1032})
        hidpi = ((0, 0, 2880, 1560), 1.5, True)
        self.assertEqual(main.initial_window_args(100, bounds, [hidpi]),
                         {"x": 200, "y": 53, "width": 700, "height": 900})

    def test_initial_args_on_a_missing_monitor_are_centred_on_the_primary(self):
        bounds = {"x": 2200, "y": 100, "width": 630, "height": 840}
        self.assertEqual(main.initial_window_args(100, bounds, [self.PRIMARY]),
                         {"x": 645, "y": 96, "width": 630, "height": 840})
        self.assertEqual(main.initial_window_args(100, bounds, [self.PRIMARY, self.SECOND]),
                         {"x": 2200, "y": 100, "width": 945, "height": 1260})


class FakeHook:
    """The part of winutil.WindowHook that WindowGeometry uses, on a 1920 x 1032 work area at 96 dpi."""

    def __init__(self, rect=(600, 100, 630, 840)):
        self.rect = rect
        self.zoom = 1.0
        self.minimized = False
        self.minimum = main.MIN_SIZE
        self.work = (0, 0, 1920, 1032)

    def client_rect(self):
        return self.rect

    def scale(self):
        return 1.0

    def work_area(self):
        return self.work

    def min_client(self, zoom=None):
        z = self.zoom if zoom is None else zoom
        return round(self.minimum[0] * z), round(self.minimum[1] * z)

    def is_minimized(self):
        return self.minimized

    def place(self, rect, apply=None):
        self.rect = tuple(rect)
        if apply is not None:
            apply(*rect)
        return rect


class FakeBridge:
    def __init__(self):
        self.scales: list = []
        self.applied: list = []
        self.saved: list = []

    def _on_window_scales(self, scales, applied=None):
        self.scales.append(list(scales))
        self.applied.append(applied)

    def _save_window_bounds(self, bounds):
        self.saved.append(bounds)


class WindowGeometryTest(unittest.TestCase):
    def setUp(self):
        self.control = type("Control", (), {"ZoomFactor": 1.0})()
        self.bounds_calls: list = []
        native = type("Native", (), {})()
        native.webview = self.control
        native.SetBounds = lambda *b: self.bounds_calls.append(b)
        self.window = type("Window", (), {"native": native})()
        self.hook = FakeHook()
        self.bridge = FakeBridge()
        self.geometry = main.WindowGeometry(self.window, self.hook, self.bridge, (100, 125, 150, 175, 200))

    def test_first_start_is_the_ladder_size_centred(self):
        with mock.patch("media_forge.shell.winutil.monitors", return_value=[]):
            self.assertEqual(self.geometry.start(100, None), (645, 96, 630, 840))
        self.assertEqual(self.bridge.scales, [[100, 125, 150]])
        self.assertEqual(self.bounds_calls, [(645, 96, 630, 840)])

    def test_start_restores_the_bounds_at_the_scale_step(self):
        monitors = [((0, 0, 1920, 1032), 1.0, True)]
        with mock.patch("media_forge.shell.winutil.monitors", return_value=monitors):
            self.geometry.start(125, {"x": 300, "y": 10, "width": 640, "height": 800})
        self.assertEqual(self.hook.rect, (300, 10, 800, 1000))
        self.assertEqual(self.control.ZoomFactor, 1.25)
        self.assertEqual(self.hook.zoom, 1.25)

    def test_scale_change_keeps_centre_and_proportions_and_saves(self):
        self.hook.rect = (700, 150, 600, 800)
        self.geometry.percent = 125
        self.hook.zoom = 1.25
        self.geometry.set_scale(100)
        self.assertEqual(self.hook.rect, (760, 230, 480, 640))
        self.assertEqual(self.control.ZoomFactor, 1.0)
        self.assertEqual(self.bridge.saved[-1], {"x": 760, "y": 230, "width": 480, "height": 640})
        self.geometry.set_scale(150)
        self.assertEqual(self.hook.rect, (640, 70, 720, 960))
        self.assertEqual(self.bridge.saved[-1], {"x": 640, "y": 70, "width": 480, "height": 640})  # same logical size

    def test_a_stored_step_that_does_not_fit_starts_as_the_largest_that_does(self):
        # Scale 200 % chosen on a large monitor; this one (1920 x 1032 work area at 96 dpi) fits 150 % at most.
        with mock.patch("media_forge.shell.winutil.monitors", return_value=[]):
            self.geometry.start(200, None)
        self.assertEqual((self.geometry.chosen, self.geometry.percent), (200, 150))
        self.assertEqual(self.control.ZoomFactor, 1.5)
        self.assertLessEqual(self.hook.rect[3], 1032)
        self.assertEqual(self.bridge.applied, [150])
        self.assertEqual(self.bridge.saved, [])          # neither the setting nor the bounds are written

    def test_stored_bounds_at_a_step_that_does_not_fit_open_inside_the_work_area(self):
        monitors = [((0, 0, 1920, 1032), 1.0, True)]
        with mock.patch("media_forge.shell.winutil.monitors", return_value=monitors):
            self.geometry.start(200, {"x": 300, "y": 10, "width": 640, "height": 800})
        self.assertEqual(self.geometry.percent, 150)
        self.assertEqual(self.hook.rect, (300, 0, 960, 1032))
        self.assertEqual(self.hook.zoom, 1.5)

    def test_the_monitor_of_the_stored_bounds_decides_the_step(self):
        big = ((1920, 0, 4480, 1400), 1.0, False)       # 2560 x 1400 at 96 dpi: 200 % fits (1280 <= 1400)
        monitors = [((0, 0, 1920, 1032), 1.0, True), big]
        with mock.patch("media_forge.shell.winutil.monitors", return_value=monitors):
            self.geometry.start(200, {"x": 2000, "y": 20, "width": 640, "height": 660})
        self.assertEqual(self.geometry.percent, 200)

    def test_a_display_change_refits_the_step_and_brings_the_chosen_one_back(self):
        self.hook.work = (0, 0, 2560, 1400)
        with mock.patch("media_forge.shell.winutil.monitors", return_value=[]):
            self.geometry.start(200, None)
        self.assertEqual(self.geometry.percent, 200)
        self.hook.work = (0, 0, 1920, 1032)               # moved to a smaller monitor
        self.geometry.on_display()
        self.assertEqual((self.geometry.chosen, self.geometry.percent), (200, 150))
        self.assertEqual(self.control.ZoomFactor, 1.5)
        x, y, w, h = self.hook.rect
        self.assertTrue(y >= 0 and y + h <= 1032 and x + w <= 1920, self.hook.rect)
        self.hook.work = (0, 0, 2560, 1400)               # and back
        self.geometry.on_display()
        self.assertEqual(self.geometry.percent, 200)
        self.assertEqual(self.bridge.applied[-3:], [200, 150, 200])
        self.assertEqual(self.bridge.saved, [])

    def test_scale_change_while_minimized_only_zooms(self):
        self.hook.minimized = True
        self.geometry.set_scale(150)
        self.assertEqual(self.control.ZoomFactor, 1.5)
        self.assertEqual(self.hook.rect, (600, 100, 630, 840))
        self.assertEqual(self.bridge.saved, [])
        self.geometry.save()
        self.assertEqual(self.bridge.saved, [])   # a minimized window keeps its stored bounds


class OpensTheWindow(BaseException):
    """Raised where a start goes on to build its window, so the test stops it there."""


@unittest.skipUnless(sys.platform == "win32", "named mutex and pipe")
class SecondStartTest(unittest.TestCase):
    """A real second start against a first instance that owns a private mutex and has no pipe (it is closing)."""

    def setUp(self):
        from media_forge.shell import instance, winutil

        self.winutil = winutil
        tag = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self.mutex_name = f"Local\\MediaForge.Test-{tag}"
        self.pipe = f"{instance.PIPE_PREFIX}test-{tag}"
        self.release = threading.Event()
        self.holding = threading.Event()
        self.first = threading.Thread(target=self._first_instance, daemon=True)
        self.first.start()
        self.assertTrue(self.holding.wait(2.0))
        self.receivers = []
        self.handles = []
        self.addCleanup(self._cleanup)

    def _first_instance(self):
        handle = self.winutil.acquire_single_instance(self.mutex_name)
        self.holding.set()
        self.release.wait(30)
        self.winutil.release_single_instance(handle)

    def _cleanup(self):
        self.release.set()
        self.first.join(5)
        for handle in self.handles:
            self.winutil.release_single_instance(handle)

    def _start(self, files, wait):
        """Run main.main as a second start; returns (result, seconds, box mock)."""
        receivers, handles = self.receivers, self.handles
        real = main._second_start

        def second_start(*args):
            handle = real(*args)
            if handle is not None:
                handles.append(handle)
            return handle

        class Receiver:
            def __init__(self, *args, **kwargs):
                receivers.append(self)
                raise OpensTheWindow()

        started = time.monotonic()
        with mock.patch.object(main, "MUTEX_NAME", self.mutex_name), \
                mock.patch.object(main, "SECOND_START_WAIT", wait), \
                mock.patch.object(main, "_second_start", second_start), \
                mock.patch("media_forge.shell.instance.pipe_name", return_value=self.pipe), \
                mock.patch("media_forge.shell.instance.FileReceiver", Receiver), \
                mock.patch("media_forge.shell.winutil.bring_window_to_front"), \
                mock.patch("media_forge.shell.winutil.message_box") as box:
            try:
                result = main.main(files)
            except OpensTheWindow:
                result = "window"
        return result, time.monotonic() - started, box

    def test_a_start_whose_files_find_no_window_becomes_the_instance_when_the_first_one_closes(self):
        threading.Timer(1.0, self.release.set).start()
        result, seconds, box = self._start(["C:\\media\\a.mp4"], 10.0)
        self.assertEqual(result, "window")       # it went on to open its own window, with its files
        self.assertEqual(len(self.receivers), 1)
        self.assertEqual(len(self.handles), 1)  # and owns the mutex
        box.assert_not_called()
        self.assertGreater(seconds, 0.8)
        self.assertLess(seconds, 4.0)

    def test_a_start_reports_when_the_first_instance_keeps_its_mutex(self):
        result, seconds, box = self._start(["C:\\media\\a.mp4"], 1.5)
        self.assertEqual(result, 0)
        self.assertEqual(self.receivers, [])
        box.assert_called_once_with("Media Forge", main.MSG_NOT_HANDED_OVER, error=True)
        self.assertGreater(seconds, 1.4)
        self.assertLess(seconds, 4.0)

    def test_an_abandoned_mutex_is_acquired(self):
        name = self.mutex_name + "-abandoned"
        owned = threading.Event()
        gone = threading.Event()

        def owner_that_ends():
            self.handles.append(self.winutil.acquire_single_instance(name))  # closed by the clean-up
            owned.set()
            gone.wait(5)  # ends without releasing: the mutex is abandoned when its thread ends

        thread = threading.Thread(target=owner_that_ends, daemon=True)
        thread.start()
        self.assertTrue(owned.wait(2.0))
        self.assertIsNone(self.winutil.acquire_single_instance(name, 0.2))  # still owned
        gone.set()
        thread.join(2.0)
        handle = self.winutil.acquire_single_instance(name, 2.0)
        self.assertIsNotNone(handle)
        self.handles.append(handle)


if __name__ == "__main__":
    unittest.main()

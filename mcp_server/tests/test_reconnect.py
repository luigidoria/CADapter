"""Offline unit tests for unified SolidWorks COM reconnection (generic + curated).

No live SolidWorks instance is required: COM/pywin32 calls are mocked in-process.

    .venv\\Scripts\\python.exe -m unittest mcp_server.tests.test_reconnect
"""
import contextlib
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import pythoncom  # noqa: E402
from mcp_server import mcp_solidworks as M  # noqa: E402
from solidworks import sw_com as C  # noqa: E402


class _FakeSW:
    def __init__(self, revision: str):
        self.RevisionNumber = revision
        self.Visible = False
        self.prefs = {}
        self._oleobj_ = self

    def SetUserPreferenceToggle(self, pref, value):
        self.prefs[pref] = value

    def QueryInterface(self, _iid):
        return self


class _FakeModule:
    @staticmethod
    def ISldWorks(oleobj):
        return oleobj


class ReconnectTests(unittest.TestCase):
    def setUp(self):
        self._orig_app = M._app
        self._orig_curated = M._curated_connected
        self._orig_handles = dict(M._handles)
        self._orig_sw_app = C._APP
        self._orig_sw_mod = C._MOD
        M._app = None
        M._curated_connected = False
        M._handles.clear()
        C._APP = None
        C._MOD = None

    def tearDown(self):
        M._app = self._orig_app
        M._curated_connected = self._orig_curated
        M._handles.clear()
        M._handles.update(self._orig_handles)
        C._APP = self._orig_sw_app
        C._MOD = self._orig_sw_mod

    def _patch_com(self, active_ref):
        """Patch COM attach entry points so both generic and curated attach to active_ref[0]."""
        def _get_active_generic(_iid):
            if active_ref[0] is None:
                raise pythoncom.com_error(-2147221021, "Operation unavailable", None, None)
            return active_ref[0]

        def _get_active_curated(_progid):
            if active_ref[0] is None:
                raise pythoncom.com_error(-2147221021, "Operation unavailable", None, None)
            return active_ref[0]

        return contextlib.ExitStack(), _get_active_generic, _get_active_curated

    def test_reconnect_refreshes_both_generic_and_curated_connections(self):
        old_sw = _FakeSW("34.1.0")
        new_sw = _FakeSW("34.3.2")
        active = [old_sw]
        stack, get_generic, get_curated = self._patch_com(active)

        with stack:
            stack.enter_context(mock.patch.object(pythoncom, "CoInitialize"))
            stack.enter_context(mock.patch.object(pythoncom, "GetActiveObject", side_effect=get_generic))
            stack.enter_context(mock.patch.object(M.win32com.client.dynamic, "Dispatch", side_effect=lambda x: x))
            stack.enter_context(mock.patch.object(C, "_typelib_version", return_value=(34, 0)))
            stack.enter_context(mock.patch.object(C.win32.gencache, "EnsureModule", return_value=_FakeModule))
            stack.enter_context(mock.patch.object(C.win32, "GetActiveObject", side_effect=get_curated))

            # Establish both connections against old_sw and cache a handle.
            self.assertIs(M._get_app(), old_sw)
            M._connect_curated()
            self.assertIs(C.app(), old_sw)
            M._handles["handle_1"] = object()

            # Simulate SolidWorks restarting with a new COM instance.
            active[0] = new_sw
            out = M._sw_reconnect_impl()

            self.assertEqual(out, {"status": "ok", "revision": "34.3.2"})
            self.assertEqual(M._handles, {})
            self.assertIs(M._get_app(), new_sw)
            self.assertIs(C.app(), new_sw)
            self.assertTrue(M._curated_connected)

    def test_sw_verb_uses_new_instance_after_reconnect(self):
        old_sw = _FakeSW("34.1.0")
        new_sw = _FakeSW("34.3.2")
        active = [old_sw]
        seen_apps = []

        class _FakeCatalog:
            VerbError = ValueError

            @staticmethod
            def verb(_name):
                return lambda: None

            @staticmethod
            def call(_name, _args, resolver=None):
                seen_apps.append(C.app())
                return {"revision": C.app().RevisionNumber}

        stack, get_generic, get_curated = self._patch_com(active)
        with stack:
            stack.enter_context(mock.patch.object(pythoncom, "CoInitialize"))
            stack.enter_context(mock.patch.object(pythoncom, "GetActiveObject", side_effect=get_generic))
            stack.enter_context(mock.patch.object(M.win32com.client.dynamic, "Dispatch", side_effect=lambda x: x))
            stack.enter_context(mock.patch.object(C, "_typelib_version", return_value=(34, 0)))
            stack.enter_context(mock.patch.object(C.win32.gencache, "EnsureModule", return_value=_FakeModule))
            stack.enter_context(mock.patch.object(C.win32, "GetActiveObject", side_effect=get_curated))
            stack.enter_context(mock.patch.object(M, "_get_catalog", return_value=_FakeCatalog))

            first = M._sw_verb_impl("inspect.mass", "{}")
            self.assertEqual(first["result"]["revision"], "34.1.0")
            self.assertIs(seen_apps[-1], old_sw)

            active[0] = new_sw
            M._sw_reconnect_impl()

            second = M._sw_verb_impl("inspect.mass", "{}")
            self.assertEqual(second["result"]["revision"], "34.3.2")
            self.assertIs(seen_apps[-1], new_sw)
            self.assertIs(M._get_app(), new_sw)

    def test_reconnect_before_curated_use_keeps_curated_lazy(self):
        old_sw = _FakeSW("34.1.0")
        new_sw = _FakeSW("34.3.2")
        active = [old_sw]
        stack, get_generic, get_curated = self._patch_com(active)

        with stack:
            stack.enter_context(mock.patch.object(pythoncom, "CoInitialize"))
            stack.enter_context(mock.patch.object(pythoncom, "GetActiveObject", side_effect=get_generic))
            stack.enter_context(mock.patch.object(M.win32com.client.dynamic, "Dispatch", side_effect=lambda x: x))
            stack.enter_context(mock.patch.object(C, "_typelib_version", return_value=(34, 0)))
            stack.enter_context(mock.patch.object(C.win32.gencache, "EnsureModule", return_value=_FakeModule))
            stack.enter_context(mock.patch.object(C.win32, "GetActiveObject", side_effect=get_curated))

            self.assertIs(M._get_app(), old_sw)
            self.assertFalse(C.is_connected())

            active[0] = new_sw
            out = M._sw_reconnect_impl()
            self.assertEqual(out["revision"], "34.3.2")
            self.assertIs(M._get_app(), new_sw)
            self.assertFalse(C.is_connected())

            # First curated verb call connects cleanly to new_sw.
            M._connect_curated()
            self.assertIs(C.app(), new_sw)

    def test_reconnect_clears_stale_state_even_when_sw_is_down(self):
        old_sw = _FakeSW("34.1.0")
        active = [old_sw]
        stack, get_generic, get_curated = self._patch_com(active)

        with stack:
            stack.enter_context(mock.patch.object(pythoncom, "CoInitialize"))
            stack.enter_context(mock.patch.object(pythoncom, "GetActiveObject", side_effect=get_generic))
            stack.enter_context(mock.patch.object(M.win32com.client.dynamic, "Dispatch", side_effect=lambda x: x))
            stack.enter_context(mock.patch.object(C, "_typelib_version", return_value=(34, 0)))
            stack.enter_context(mock.patch.object(C.win32.gencache, "EnsureModule", return_value=_FakeModule))
            stack.enter_context(mock.patch.object(C.win32, "GetActiveObject", side_effect=get_curated))

            M._get_app()
            M._connect_curated()
            M._handles["handle_1"] = object()

            active[0] = None
            with self.assertRaisesRegex(RuntimeError, "SolidWorks is not running"):
                M._sw_reconnect_impl()

            self.assertIsNone(M._app)
            self.assertFalse(M._curated_connected)
            self.assertFalse(C.is_connected())
            self.assertEqual(M._handles, {})

    def test_rpc_server_unavailable_auto_resets_both_layers(self):
        old_sw = _FakeSW("34.1.0")
        M._app = old_sw
        M._curated_connected = True
        M._handles["handle_1"] = object()
        C._APP = old_sw

        def _boom():
            raise pythoncom.com_error(-2147023174, "The RPC server is unavailable.", None, None)

        with mock.patch.object(M, "_on_com_thread", side_effect=lambda fn, *a, **kw: fn(*a, **kw)):
            with self.assertRaisesRegex(RuntimeError, "-2147023174"):
                M._run_com_tool(_boom)

        self.assertIsNone(M._app)
        self.assertFalse(M._curated_connected)
        self.assertFalse(C.is_connected())
        self.assertEqual(M._handles, {})

    def test_rpc_busy_preserves_connections(self):
        old_sw = _FakeSW("34.1.0")
        M._app = old_sw
        M._curated_connected = True
        C._APP = old_sw

        def _busy():
            raise pythoncom.com_error(-2147418111, "Call was rejected by callee.", None, None)

        with mock.patch.object(M, "_on_com_thread", side_effect=lambda fn, *a, **kw: fn(*a, **kw)):
            with self.assertRaisesRegex(RuntimeError, "-2147418111"):
                M._run_com_tool(_busy)

        self.assertIs(M._app, old_sw)
        self.assertTrue(M._curated_connected)
        self.assertIs(C._APP, old_sw)

    def test_sw_com_disconnect_and_reconnect(self):
        old_sw = _FakeSW("34.1.0")
        new_sw = _FakeSW("34.3.2")
        active = [old_sw]
        stack, _, get_curated = self._patch_com(active)

        with stack:
            stack.enter_context(mock.patch.object(pythoncom, "CoInitialize"))
            stack.enter_context(mock.patch.object(C, "_typelib_version", return_value=(34, 0)))
            stack.enter_context(mock.patch.object(C.win32.gencache, "EnsureModule", return_value=_FakeModule))
            stack.enter_context(mock.patch.object(C.win32, "GetActiveObject", side_effect=get_curated))

            self.assertIs(C.connect(launch=False), old_sw)
            self.assertTrue(C.is_connected())

            active[0] = new_sw
            self.assertIs(C.reconnect(launch=False), new_sw)
            self.assertIs(C.app(), new_sw)

            # Failed connect(launch=False) must not leave stale _APP behind.
            active[0] = None
            with self.assertRaisesRegex(RuntimeError, "launch=False"):
                C.connect(launch=False)
            self.assertFalse(C.is_connected())


if __name__ == "__main__":
    unittest.main()

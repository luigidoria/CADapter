"""Offline unit tests for `sw_assembly.sweep_collision_angle`.

No live SolidWorks instance is required: transforms, solver behavior, and interference
checks are simulated with pure-Python 3D rotation matrices.

    .venv\\Scripts\\python.exe -m unittest solidworks.tests.unit.test_sweep_collision
"""
import math
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)
))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from solidworks import sw_assembly as A  # noqa: E402


def _rodrigues(axis_dir, angle_deg: float) -> list:
    """Return a 16-element SolidWorks-style transform array for a 3D rotation."""
    ax, ay, az = [float(v) for v in axis_dir]
    norm = math.sqrt(ax * ax + ay * ay + az * az)
    ux, uy, uz = ax / norm, ay / norm, az / norm
    rad = math.radians(angle_deg)
    c, s = math.cos(rad), math.sin(rad)
    t = 1.0 - c
    return [
        t * ux * ux + c,      t * ux * uy - s * uz, t * ux * uz + s * uy,
        t * ux * uy + s * uz, t * uy * uy + c,      t * uy * uz - s * ux,
        t * ux * uz - s * uy, t * uy * uz + s * ux, t * uz * uz + c,
        0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0,
    ]


def _mat3_mul(a, b) -> list:
    out = [0.0] * 16
    for r in range(3):
        for c in range(3):
            out[r * 3 + c] = sum(a[r * 3 + k] * b[k * 3 + c] for k in range(3))
    out[9:12] = [a[9] + b[9], a[10] + b[10], a[11] + b[11]]
    out[12] = 1.0
    return out


class _FakeTransform:
    def __init__(self, arr16):
        self.ArrayData = tuple(arr16)

    def Multiply(self, other):
        return _FakeTransform(_mat3_mul(self.ArrayData, other.ArrayData))


class _FakeModelDoc:
    def __init__(self, on_rebuild=None):
        self._on_rebuild = on_rebuild
        self.rebuilds = 0

    def EditRebuild3(self):
        self.rebuilds += 1
        if self._on_rebuild is not None:
            self._on_rebuild()
        return True


class _FakeComponent:
    def __init__(self, name="tongue-1", *, fixed=False, base_arr=None,
                 solver_mode="accept", clamp_deg=None, axis_dir=(0, 0, 1)):
        self.Name2 = name
        self._fixed = fixed
        self._base_arr = list(base_arr or _rodrigues((0, 0, 1), 0.0))
        self.Transform2 = _FakeTransform(self._base_arr)
        self._solver_mode = solver_mode
        self._clamp_deg = clamp_deg
        self._axis_dir = axis_dir
        self.solve_calls = []

    def IsFixed(self):
        return self._fixed

    def SetTransformAndSolve(self, xf):
        arr = list(xf.ArrayData)
        self.solve_calls.append(arr)
        is_restore = A._rotation_angle_deg(self._base_arr, arr) < 1e-6
        if is_restore:
            self.Transform2 = _FakeTransform(arr)
            return True
        if self._solver_mode == "reject":
            return False
        if self._solver_mode == "snapback":
            # Moves transiently, then EditRebuild3 snaps it back to base.
            self.Transform2 = _FakeTransform(arr)
            return True
        if self._solver_mode == "clamp" and self._clamp_deg is not None:
            req_deg = A._rotation_angle_deg(self._base_arr, arr)
            if req_deg > self._clamp_deg:
                clamped = _mat3_mul(_rodrigues(self._axis_dir, self._clamp_deg), self._base_arr)
                self.Transform2 = _FakeTransform(clamped)
                return True
        self.Transform2 = _FakeTransform(arr)
        return True


class SweepCollisionAngleTests(unittest.TestCase):
    def _run_sweep(self, comp, *, interference_fn=None, on_rebuild=None,
                   axis_point=(0.0, 0.0, 0.0), axis_dir=(0.0, 0.0, 1.0), **kwargs):
        md = _FakeModelDoc(on_rebuild=on_rebuild)
        interference_fn = interference_fn or (lambda _deg: [])

        def _fake_interferences():
            cur_deg = A._rotation_angle_deg(comp._base_arr, comp.Transform2.ArrayData)
            return interference_fn(cur_deg)

        with mock.patch.object(A.C, "cast", side_effect=lambda obj, _iface: obj), \
             mock.patch.object(A, "_component", return_value=comp), \
             mock.patch.object(A, "_md", return_value=md), \
             mock.patch.object(A, "_rot_transform",
                               side_effect=lambda _pt, ax, deg: _FakeTransform(_rodrigues(ax, deg))), \
             mock.patch.object(A, "_make_transform", side_effect=lambda arr: _FakeTransform(arr)), \
             mock.patch.object(A, "interferences", side_effect=_fake_interferences):
            return A.sweep_collision_angle(comp, axis_point, axis_dir, **kwargs)

    def test_solver_rejection_raises_and_restores_pose(self):
        comp = _FakeComponent(solver_mode="reject")
        with self.assertRaisesRegex(RuntimeError, "failed to rotate.*SetTransformAndSolve=False"):
            self._run_sweep(comp, step=15, amax=165)
        self.assertAlmostEqual(
            A._rotation_angle_deg(comp._base_arr, comp.Transform2.ArrayData), 0.0, places=5
        )

    def test_silent_snapback_raises_even_when_solver_returns_true(self):
        comp = _FakeComponent(solver_mode="snapback")

        def _snap_back():
            comp.Transform2 = _FakeTransform(comp._base_arr)

        with self.assertRaisesRegex(RuntimeError, "failed to rotate.*actual=0.00 deg"):
            self._run_sweep(comp, on_rebuild=_snap_back, step=15, amax=165)
        self.assertAlmostEqual(
            A._rotation_angle_deg(comp._base_arr, comp.Transform2.ArrayData), 0.0, places=5
        )

    def test_partial_clamped_rotation_raises(self):
        comp = _FakeComponent(solver_mode="clamp", clamp_deg=40.0)
        with self.assertRaisesRegex(RuntimeError, "failed to rotate to 45 deg.*actual=40.00 deg"):
            self._run_sweep(comp, step=15, amax=165)
        self.assertAlmostEqual(
            A._rotation_angle_deg(comp._base_arr, comp.Transform2.ArrayData), 0.0, places=5
        )

    def test_fixed_component_raises_immediately(self):
        comp = _FakeComponent(fixed=True)
        with self.assertRaisesRegex(RuntimeError, "is fixed and cannot rotate"):
            self._run_sweep(comp, step=15, amax=165)
        self.assertEqual(comp.solve_calls, [])

    def test_default_step_catches_narrow_intermediate_collision(self):
        # Obstacle sits strictly between 30 and 45 deg (missed by a 15-deg step).
        comp = _FakeComponent()
        last_ok, hit = self._run_sweep(
            comp,
            interference_fn=lambda deg: [{"volume_mm3": 1.0}] if 32.0 <= deg <= 43.0 else [],
            amax=90,
        )
        self.assertIsNotNone(hit)
        self.assertGreaterEqual(last_ok, 31.0)
        self.assertLess(last_ok, 32.0)
        self.assertGreaterEqual(hit, 32.0)
        self.assertLessEqual(hit - last_ok, 1.0)
        self.assertAlmostEqual(
            A._rotation_angle_deg(comp._base_arr, comp.Transform2.ArrayData), 0.0, places=5
        )

    def test_binary_search_refines_coarse_step_collision(self):
        comp = _FakeComponent()
        last_ok, hit = self._run_sweep(
            comp,
            interference_fn=lambda deg: [{"volume_mm3": 2.5}] if deg >= 83.0 else [],
            step=15,
            amax=165,
            refine_deg=1.0,
        )
        self.assertIsNotNone(hit)
        self.assertGreaterEqual(last_ok, 82.0)
        self.assertLess(last_ok, 83.0)
        self.assertGreaterEqual(hit, 83.0)
        self.assertLessEqual(hit - last_ok, 1.0)
        self.assertAlmostEqual(
            A._rotation_angle_deg(comp._base_arr, comp.Transform2.ArrayData), 0.0, places=5
        )

    def test_free_rotation_without_collision_reaches_amax(self):
        # Non-identity starting pose and inclined axis; amax=170 is not a multiple of 15.
        base = _rodrigues((1, 0, 0), 37.0)
        comp = _FakeComponent(base_arr=base)
        last_ok, hit = self._run_sweep(
            comp,
            axis_dir=(1.0, 1.0, 0.0),
            step=15,
            amax=170,
        )
        self.assertEqual((last_ok, hit), (170, None))
        self.assertAlmostEqual(
            A._rotation_angle_deg(comp._base_arr, comp.Transform2.ArrayData), 0.0, places=5
        )

    def test_invalid_parameters_raise_value_error(self):
        comp = _FakeComponent()
        for kwargs in (
            {"step": 0},
            {"step": -5},
            {"amax": 0},
            {"refine_deg": -1},
            {"angle_tol_deg": 0},
            {"axis_dir": (0, 0, 0)},
        ):
            with self.assertRaises(ValueError):
                self._run_sweep(comp, **kwargs)

    def test_pose_restored_when_interferences_raises(self):
        comp = _FakeComponent()

        def _fail(_deg):
            raise RuntimeError("interference manager exploded")

        with self.assertRaisesRegex(RuntimeError, "interference manager exploded"):
            self._run_sweep(comp, interference_fn=_fail, step=15, amax=60)
        self.assertAlmostEqual(
            A._rotation_angle_deg(comp._base_arr, comp.Transform2.ArrayData), 0.0, places=5
        )


if __name__ == "__main__":
    unittest.main()

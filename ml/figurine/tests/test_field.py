"""Signed distance fields and the marching-tetrahedra mesher: closed, wound outward, the right size and volume."""

import numpy as np

from .. import field as fd
from .. import meshops as mo


def ball_field(radius: float = 10.0, step: float = 0.5):
    axes = fd.grid((-12, -12, -12), (12, 12, 12), step)
    return (np.linalg.norm(fd.points(axes), axis=-1) - radius).astype(np.float32), axes


def test_tetra_mesh_of_a_ball_is_closed_and_has_its_volume():
    f, axes = ball_field()
    m = fd.tetra_mesh(f, axes)
    assert mo.is_closed(m)
    assert abs(m.volume - 4 / 3 * np.pi * 1000) / (4 / 3 * np.pi * 1000) < 0.005
    assert np.allclose(m.extents, 20, atol=0.1)


def test_a_solid_that_fills_the_grid_is_closed_at_its_edge():
    axes = fd.grid((-5, -5, -5), (5, 5, 5), 0.5)
    m = fd.tetra_mesh(np.full([len(a) for a in axes], -1.0, np.float32), axes)
    assert mo.is_closed(m) and np.allclose(m.extents, 10.5, atol=1e-6)


def test_snapping_leaves_no_sliver_faces():
    # a box whose faces lie exactly on grid planes: without snapping its edges make faces with no area
    axes = fd.grid((-6, -6, -6), (6, 6, 6), 0.25)
    P = fd.points(axes)
    f = (np.abs(P).max(-1) - 4).astype(np.float32)
    m = fd.tetra_mesh(f, axes)
    assert mo.is_closed(m)
    _, area = m.face_normals()
    assert area.min() > 1e-4
    assert abs(m.volume - 512) < 3.0  # its sharp edges come out bevelled a quarter step


def test_distance_field_is_exact_near_the_surface_and_signed():
    sphere = mo.sphere(10, 64, 32)
    axes = fd.grid((-12, -12, -12), (12, 12, 12), 0.5)
    d = fd.distance_field(sphere, axes)
    true = np.linalg.norm(fd.points(axes), axis=-1) - 10
    near = np.abs(true) < 1.0
    assert np.abs(d[near] - true[near]).max() < 0.05
    assert (d[true < -2] < 0).all() and (d[true > 2] > 0).all()
    assert mo.is_closed(fd.tetra_mesh(d, axes))


def test_layer_sdf_reads_the_outline_between_grid_points():
    axes = fd.grid((-6, -6, 0), (6, 6, 0), 0.5)
    P = fd.points(axes)[:, :, 0]
    values = (np.hypot(P[..., 0], P[..., 1]) - 3.3).astype(np.float32)  # a disc whose edge falls between points
    sd = fd.layer_sdf(values, 0.5, up=4)
    centre = np.unravel_index(np.argmin(sd), sd.shape)
    assert abs(sd[centre] + 3.3) < 0.15

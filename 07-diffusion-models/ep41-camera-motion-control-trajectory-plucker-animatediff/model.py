"""
Diffusion Models Masterclass - Episode 41: Camera & Motion Control in Video Diffusion
Plucker Ray Coordinates (CameraCtrl), 6-DoF Trajectory Injection & AnimateDiff Motion Modules
"""

import math
import unittest
from typing import List, Tuple, Dict


# ============================================================================
# Linear Algebra Helpers (Pure Python, Zero External Dependencies)
# ============================================================================

def _cross(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> Tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _norm(v: Tuple[float, float, float]) -> float:
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _mat3_vec3(m: List[List[float]], v: Tuple[float, float, float]) -> Tuple[float, float, float]:
    return (
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    )


def _rot_y(yaw_rad: float) -> List[List[float]]:
    c, s = math.cos(yaw_rad), math.sin(yaw_rad)
    return [
        [c, 0.0, s],
        [0.0, 1.0, 0.0],
        [-s, 0.0, c],
    ]


# ============================================================================
# Phase 1: Plucker Coordinate Camera Ray Embedding (CameraCtrl)
# ============================================================================

class PluckerCameraEncoder:
    """
    CameraCtrl Plucker Coordinate Encoder:
    Converts camera intrinsics (fx, fy, cx, cy) and 6-DoF extrinsics (R, t)
    for every pixel (u, v) into a 6-channel geometric ray representation:
        P(u, v) = [ m_x, m_y, m_z, d_x, d_y, d_z ]
    where:
        d = normalize(R @ K^-1 @ [u, v, 1]^T)   (unit world-space ray direction)
        m = o x d                               (ray moment vector, o = t)

    Key geometric invariants:
      - ||d|| == 1.0
      - m . d == 0.0  (moment is strictly orthogonal to ray direction)
      - Shift invariance along the ray: (o + lambda * d) x d == o x d
    """

    def __init__(self, height: int = 4, width: int = 4, fx: float = 4.0, fy: float = 4.0):
        self.height = height
        self.width = width
        self.fx = fx
        self.fy = fy
        self.cx = (width - 1) / 2.0
        self.cy = (height - 1) / 2.0

    def pixel_plucker(
        self,
        u: float,
        v: float,
        rot_c2w: List[List[float]],
        origin: Tuple[float, float, float],
    ) -> Tuple[float, float, float, float, float, float]:
        # Unproject pixel to camera-space ray: K^-1 [u, v, 1]^T
        ray_cam = ((u - self.cx) / self.fx, (v - self.cy) / self.fy, 1.0)
        # Rotate into world space and unit-normalize
        ray_world = _mat3_vec3(rot_c2w, ray_cam)
        inv_len = 1.0 / max(_norm(ray_world), 1e-12)
        d = (ray_world[0] * inv_len, ray_world[1] * inv_len, ray_world[2] * inv_len)
        # Moment m = o x d
        m = _cross(origin, d)
        return (m[0], m[1], m[2], d[0], d[1], d[2])

    def encode_trajectory(
        self,
        poses: List[Tuple[List[List[float]], Tuple[float, float, float]]],
    ) -> List[List[List[Tuple[float, float, float, float, float, float]]]]:
        """Returns [F][H][W] grid of 6-channel Plucker embeddings."""
        frames = []
        for rot_c2w, origin in poses:
            grid = []
            for v in range(self.height):
                row = [self.pixel_plucker(float(u), float(v), rot_c2w, origin) for u in range(self.width)]
                grid.append(row)
            frames.append(grid)
        return frames


def build_camera_trajectory(mode: str, num_frames: int = 4) -> List[Tuple[List[List[float]], Tuple[float, float, float]]]:
    """Generates parametric 6-DoF camera paths ('dolly_in', 'pan_right', 'orbit')."""
    poses = []
    for f in range(num_frames):
        alpha = f / max(1, num_frames - 1)
        if mode == "dolly_in":
            poses.append((_rot_y(0.0), (0.0, 0.0, -2.0 + 1.5 * alpha)))
        elif mode == "pan_right":
            poses.append((_rot_y(0.45 * alpha), (0.0, 0.0, -2.0)))
        elif mode == "orbit":
            angle = 0.6 * alpha
            radius = 2.0
            poses.append((_rot_y(-angle), (radius * math.sin(angle), 0.1 * alpha, -radius * math.cos(angle))))
        else:
            raise ValueError(f"Unsupported camera trajectory mode: {mode}")
    return poses


# ============================================================================
# Phase 2: CameraCtrl Zero-Initialized Pose Residual Injector
# ============================================================================

class CameraCtrlInjector:
    """
    Projects 6-channel Plucker ray embeddings into the video diffusion latent
    channel dimension and adds them via a zero-initialized residual gate `alpha`.
    When `alpha == 0.0` (step 0), the frozen video backbone is preserved bit-for-bit;
    as `alpha` learns during fine-tuning, 6-DoF Plucker geometry steers motion.
    """

    def __init__(self, latent_dim: int = 8, residual_scale: float = 0.0):
        self.latent_dim = latent_dim
        self.residual_scale = residual_scale
        self.proj = [
            [0.25 * math.sin((c + 1) * 0.41 + (p + 1) * 0.27) for p in range(6)]
            for c in range(latent_dim)
        ]

    def inject(
        self,
        latents: List[List[float]],
        plucker_tokens: List[Tuple[float, float, float, float, float, float]],
    ) -> List[List[float]]:
        assert len(latents) == len(plucker_tokens), "Token count mismatch between latents and Plucker rays"
        out: List[List[float]] = []
        for z, p in zip(latents, plucker_tokens):
            cond = [sum(self.proj[c][k] * p[k] for k in range(6)) for c in range(self.latent_dim)]
            out.append([z[c] + self.residual_scale * cond[c] for c in range(self.latent_dim)])
        return out


# ============================================================================
# Phase 3: AnimateDiff Temporal Motion Module (Frozen 2D + Temporal Attention)
# ============================================================================

class AnimateDiffMotionModule:
    """
    AnimateDiff Plug-and-Play Motion Module:
    Operates strictly along the temporal axis F for each spatial location independently,
    injecting sinusoidal frame-position embeddings and temporal self-attention on top
    of frozen 2D spatial features with a learnable residual gate `motion_scale`.
    """

    def __init__(self, dim: int = 8, motion_scale: float = 0.35):
        self.dim = dim
        self.motion_scale = motion_scale
        scale = 1.0 / math.sqrt(dim)
        self.w_q = [[scale * math.cos((i + 1) * 0.23 + (j + 1) * 0.19) for j in range(dim)] for i in range(dim)]
        self.w_k = [[scale * math.sin((i + 1) * 0.31 + (j + 1) * 0.13) for j in range(dim)] for i in range(dim)]
        self.w_v = [[scale * math.cos((i + 1) * 0.17 + (j + 1) * 0.29) for j in range(dim)] for i in range(dim)]

    def _temporal_pos_encoding(self, frame_idx: int) -> List[float]:
        pe = []
        for d in range(self.dim):
            freq = 1.0 / (10000.0 ** ((2 * (d // 2)) / max(1, self.dim)))
            pe.append(math.sin(frame_idx * freq) if d % 2 == 0 else math.cos(frame_idx * freq))
        return pe

    @staticmethod
    def _proj(tokens: List[List[float]], w: List[List[float]]) -> List[List[float]]:
        return [[sum(row[j] * tok[j] for j in range(len(tok))) for row in w] for tok in tokens]

    def forward_temporal_tube(self, frame_tokens: List[List[float]]) -> List[List[float]]:
        """Applies temporal self-attention across F frames at a single spatial coordinate (h, w)."""
        f_len = len(frame_tokens)
        pos_tokens = [
            [frame_tokens[t][d] + 0.1 * self._temporal_pos_encoding(t)[d] for d in range(self.dim)]
            for t in range(f_len)
        ]
        q = self._proj(pos_tokens, self.w_q)
        k = self._proj(pos_tokens, self.w_k)
        v = self._proj(pos_tokens, self.w_v)

        inv_sqrt_d = 1.0 / math.sqrt(self.dim)
        out: List[List[float]] = []
        for t in range(f_len):
            scores = [sum(q[t][d] * k[s][d] for d in range(self.dim)) * inv_sqrt_d for s in range(f_len)]
            max_s = max(scores)
            exps = [math.exp(s - max_s) for s in scores]
            denom = sum(exps)
            weights = [e / denom for e in exps]
            attn = [sum(weights[s] * v[s][d] for s in range(f_len)) for d in range(self.dim)]
            # Residual connection preserves frozen 2D spatial features when motion_scale == 0
            out.append([frame_tokens[t][d] + self.motion_scale * attn[d] for d in range(self.dim)])
        return out


# ============================================================================
# Verification Test Suite (5 Architectural Guarantees)
# ============================================================================

class TestCameraMotionControl(unittest.TestCase):
    def test_plucker_orthogonality_and_unit_direction(self):
        encoder = PluckerCameraEncoder(height=4, width=4)
        poses = build_camera_trajectory("orbit", num_frames=4)
        rays = encoder.encode_trajectory(poses)
        self.assertEqual(len(rays), 4)
        for frame in rays:
            for row in frame:
                for p in row:
                    m = (p[0], p[1], p[2])
                    d = (p[3], p[4], p[5])
                    self.assertAlmostEqual(_norm(d), 1.0, places=6)
                    self.assertAlmostEqual(_dot(m, d), 0.0, places=6)

    def test_plucker_ray_origin_shift_invariance(self):
        encoder = PluckerCameraEncoder(height=4, width=4)
        rot = _rot_y(0.35)
        origin = (0.7, -0.4, -2.1)
        p1 = encoder.pixel_plucker(2.0, 1.0, rot, origin)
        d = (p1[3], p1[4], p1[5])
        # Shift camera origin by +5.0 along the exact same ray direction d
        shifted_origin = (origin[0] + 5.0 * d[0], origin[1] + 5.0 * d[1], origin[2] + 5.0 * d[2])
        p2 = encoder.pixel_plucker(2.0, 1.0, rot, shifted_origin)
        for k in range(6):
            self.assertAlmostEqual(p1[k], p2[k], places=6)

    def test_distinct_camera_trajectories_produce_distinct_plucker_embeddings(self):
        encoder = PluckerCameraEncoder(height=2, width=2)
        dolly = encoder.encode_trajectory(build_camera_trajectory("dolly_in", num_frames=4))
        orbit = encoder.encode_trajectory(build_camera_trajectory("orbit", num_frames=4))
        diff = sum(
            abs(dolly[f][v][u][k] - orbit[f][v][u][k])
            for f in range(4) for v in range(2) for u in range(2) for k in range(6)
        )
        self.assertGreater(diff, 5.0)

    def test_cameractrl_zero_init_preserves_frozen_backbone_and_nonzero_steers(self):
        encoder = PluckerCameraEncoder(height=2, width=2)
        dolly_rays = [p for row in encoder.encode_trajectory(build_camera_trajectory("dolly_in", 2))[-1] for p in row]
        orbit_rays = [p for row in encoder.encode_trajectory(build_camera_trajectory("orbit", 2))[-1] for p in row]
        base_latents = [[0.2 * (i + 1) + 0.05 * d for d in range(8)] for i in range(4)]

        zero_injector = CameraCtrlInjector(latent_dim=8, residual_scale=0.0)
        self.assertEqual(zero_injector.inject(base_latents, dolly_rays), base_latents)

        active_injector = CameraCtrlInjector(latent_dim=8, residual_scale=0.5)
        out_dolly = active_injector.inject(base_latents, dolly_rays)
        out_orbit = active_injector.inject(base_latents, orbit_rays)
        delta = sum(abs(out_dolly[i][d] - out_orbit[i][d]) for i in range(4) for d in range(8))
        self.assertGreater(delta, 0.5)

    def test_animatediff_motion_module_couples_temporal_frames_across_frozen_spatial(self):
        module_zero = AnimateDiffMotionModule(dim=8, motion_scale=0.0)
        module_live = AnimateDiffMotionModule(dim=8, motion_scale=0.4)
        tube_a = [[0.1 * (t + 1) + 0.05 * d for d in range(8)] for t in range(4)]
        tube_b = [list(row) for row in tube_a]
        tube_b[-1] = [row_val + 3.0 for row_val in tube_b[-1]]  # Mutate last frame only

        # Zero gate preserves frozen 2D features bit-for-bit
        self.assertEqual(module_zero.forward_temporal_tube(tube_a), tube_a)

        # Active motion module couples frame 3 back into frame 0 via temporal attention
        out_a = module_live.forward_temporal_tube(tube_a)
        out_b = module_live.forward_temporal_tube(tube_b)
        frame0_coupling = sum(abs(out_a[0][d] - out_b[0][d]) for d in range(8))
        self.assertGreater(frame0_coupling, 0.05)


if __name__ == "__main__":
    unittest.main(verbosity=2)

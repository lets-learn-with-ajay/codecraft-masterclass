"""
Diffusion Models Masterclass - Episode 38: Video DiT Foundations (Sora-Style Architecture)
3D Spacetime Patchification, Orthogonal 3D Rotary Position Embeddings (RoPE-3D) & Native Aspect Ratios
"""

import math
import unittest
from typing import List, Tuple


# ============================================================================
# Phase 1: 3D Spacetime Patchification (Unifying Variable Aspect & Duration)
# ============================================================================

class SpacetimePatchifier:
    """
    Slices a 4D single-video latent volume (T, H, W, C) into a flat sequence of
    spacetime patch tokens of patch size (p_t, p_h, p_w), returning both token
    vectors and their exact integer 3D grid coordinates (t_idx, y_idx, x_idx).
    """

    def __init__(self, p_t: int = 2, p_h: int = 2, p_w: int = 2):
        self.p_t = p_t
        self.p_h = p_h
        self.p_w = p_w

    def patchify(
        self, video: List[List[List[List[float]]]]
    ) -> Tuple[List[List[float]], List[Tuple[int, int, int]]]:
        """Converts (T, H, W, C) -> (tokens[N, p_t*p_h*p_w*C], coords[N, (t, y, x)])."""
        T = len(video)
        H = len(video[0])
        W = len(video[0][0])
        assert T % self.p_t == 0 and H % self.p_h == 0 and W % self.p_w == 0, (
            "Video dimensions must be divisible by patch sizes (p_t, p_h, p_w)"
        )

        tokens: List[List[float]] = []
        coords: List[Tuple[int, int, int]] = []

        for ti in range(T // self.p_t):
            for yi in range(H // self.p_h):
                for xi in range(W // self.p_w):
                    flat: List[float] = []
                    for dt in range(self.p_t):
                        for dy in range(self.p_h):
                            for dx in range(self.p_w):
                                flat.extend(video[ti * self.p_t + dt][yi * self.p_h + dy][xi * self.p_w + dx])
                    tokens.append(flat)
                    coords.append((ti, yi, xi))
        return tokens, coords

    def unpatchify(
        self,
        tokens: List[List[float]],
        grid_shape: Tuple[int, int, int],
        channels: int,
    ) -> List[List[List[List[float]]]]:
        """Losslessly reconstructs (T, H, W, C) from spacetime patch tokens."""
        gt, gy, gx = grid_shape
        T, H, W = gt * self.p_t, gy * self.p_h, gx * self.p_w
        out = [
            [[[0.0 for _ in range(channels)] for _ in range(W)] for _ in range(H)]
            for _ in range(T)
        ]

        tok_idx = 0
        for ti in range(gt):
            for yi in range(gy):
                for xi in range(gx):
                    flat = tokens[tok_idx]
                    tok_idx += 1
                    pos = 0
                    for dt in range(self.p_t):
                        for dy in range(self.p_h):
                            for dx in range(self.p_w):
                                out[ti * self.p_t + dt][yi * self.p_h + dy][xi * self.p_w + dx] = flat[
                                    pos : pos + channels
                                ]
                                pos += channels
        return out


# ============================================================================
# Phase 2: Orthogonal 3D Rotary Position Embeddings (RoPE-3D)
# ============================================================================

class RoPE3D:
    """
    Partitions an embedding vector of dimension D into three orthogonal even-sized
    subspaces (d_t, d_y, d_x) with d_t + d_y + d_x == D, and applies independent
    2D complex rotations along Time (t), Height (y), and Width (x):
        - Preserves exact Euclidean norm: ||RoPE3D(v, p)|| == ||v||
        - Encodes exact relative 3D displacement: <RoPE3D(q, p1), RoPE3D(k, p2)>
          depends strictly on (t1 - t2, y1 - y2, x1 - x2)
        - Generalizes zero-shot to variable aspect ratios and durations.
    """

    def __init__(self, d_t: int = 4, d_y: int = 4, d_x: int = 4, base: float = 10000.0):
        assert d_t % 2 == 0 and d_y % 2 == 0 and d_x % 2 == 0, "Axis dims must be even"
        self.d_t = d_t
        self.d_y = d_y
        self.d_x = d_x
        self.dim = d_t + d_y + d_x
        self.base = base

    def _rotate_subspace(self, sub: List[float], pos: int) -> List[float]:
        d = len(sub)
        out = list(sub)
        for i in range(0, d, 2):
            theta = pos / (self.base ** (i / d))
            c, s = math.cos(theta), math.sin(theta)
            x0, x1 = sub[i], sub[i + 1]
            out[i] = x0 * c - x1 * s
            out[i + 1] = x0 * s + x1 * c
        return out

    def apply(self, vec: List[float], coord: Tuple[int, int, int]) -> List[float]:
        """Applies orthogonal 3D rotary transformation at 3D grid coordinate (t, y, x)."""
        assert len(vec) == self.dim, f"Expected dim {self.dim}, got {len(vec)}"
        t_pos, y_pos, x_pos = coord
        s_t = self._rotate_subspace(vec[: self.d_t], t_pos)
        s_y = self._rotate_subspace(vec[self.d_t : self.d_t + self.d_y], y_pos)
        s_x = self._rotate_subspace(vec[self.d_t + self.d_y :], x_pos)
        return s_t + s_y + s_x


# ============================================================================
# Phase 3: Variable-Aspect Video DiT Block with RoPE-3D & adaLN-Zero Gate
# ============================================================================

class VideoDiTBlock:
    """
    Sora-Style Native-Resolution Video Diffusion Transformer Block:
      1. Projects spacetime patch tokens to model width D.
      2. Rotates Q and K with RoPE-3D using exact (t, y, x) coordinates.
      3. Runs full spacetime self-attention gated by adaLN-Zero alpha (0.0 at init).
    Handles square, widescreen (16:9), and portrait (9:16) clips on identical weights.
    """

    def __init__(self, patch_dim: int, d_t: int = 4, d_y: int = 4, d_x: int = 4, gate_alpha: float = 0.0):
        self.patch_dim = patch_dim
        self.rope = RoPE3D(d_t=d_t, d_y=d_y, d_x=d_x)
        self.model_dim = self.rope.dim
        self.gate_alpha = gate_alpha

        scale = 1.0 / math.sqrt(patch_dim)
        self.in_proj: List[List[float]] = [
            [scale * math.sin((i + 1) * 0.23 + (j + 1) * 0.17) for j in range(patch_dim)]
            for i in range(self.model_dim)
        ]
        self.out_proj: List[List[float]] = [
            [scale * math.cos((i + 1) * 0.19 + (j + 1) * 0.29) for j in range(self.model_dim)]
            for i in range(patch_dim)
        ]

    def _matvec(self, mat: List[List[float]], vec: List[float]) -> List[float]:
        return [sum(row[j] * vec[j] for j in range(len(vec))) for row in mat]

    def forward(
        self,
        tokens: List[List[float]],
        coords: List[Tuple[int, int, int]],
    ) -> List[List[float]]:
        if self.gate_alpha == 0.0:
            return [list(tok) for tok in tokens]

        hidden = [self._matvec(self.in_proj, tok) for tok in tokens]
        q_rot = [self.rope.apply(h, c) for h, c in zip(hidden, coords)]
        k_rot = [self.rope.apply(h, c) for h, c in zip(hidden, coords)]

        inv_sqrt_d = 1.0 / math.sqrt(self.model_dim)
        n = len(tokens)
        outputs: List[List[float]] = []

        for i in range(n):
            scores = [
                sum(q_rot[i][d] * k_rot[j][d] for d in range(self.model_dim)) * inv_sqrt_d
                for j in range(n)
            ]
            max_s = max(scores)
            exps = [math.exp(s - max_s) for s in scores]
            denom = sum(exps)
            weights = [e / denom for e in exps]

            ctx = [0.0 for _ in range(self.model_dim)]
            for j in range(n):
                wj = weights[j]
                hj = hidden[j]
                for d in range(self.model_dim):
                    ctx[d] += wj * hj[d]

            delta = self._matvec(self.out_proj, ctx)
            outputs.append([orig + self.gate_alpha * d for orig, d in zip(tokens[i], delta)])

        return outputs


# ============================================================================
# Verification Suite
# ============================================================================

class TestVideoDiTSoraArchitecture(unittest.TestCase):
    def _make_video(self, T: int, H: int, W: int, C: int) -> List[List[List[List[float]]]]:
        return [
            [
                [
                    [0.5 * math.sin((t + 1) * 0.4 + (h + 1) * 0.3 + (w + 1) * 0.2 + c * 0.1) for c in range(C)]
                    for w in range(W)
                ]
                for h in range(H)
            ]
            for t in range(T)
        ]

    def test_spacetime_patchify_unpatchify_exact_roundtrip(self):
        """Patchifying (4, 4, 6, 2) with (2, 2, 2) patches must unpatchify bit-for-bit."""
        vid = self._make_video(4, 4, 6, 2)
        patcher = SpacetimePatchifier(p_t=2, p_h=2, p_w=2)
        tokens, coords = patcher.patchify(vid)
        self.assertEqual(len(tokens), 2 * 2 * 3)  # 12 spacetime tokens
        self.assertEqual(len(tokens[0]), 2 * 2 * 2 * 2)  # 16 values per patch
        self.assertEqual(coords[-1], (1, 1, 2))

        reconstructed = patcher.unpatchify(tokens, grid_shape=(2, 2, 3), channels=2)
        self.assertEqual(vid, reconstructed)

    def test_rope3d_preserves_exact_l2_norm(self):
        """Orthogonal 3D rotary transformations must preserve vector L2 norm."""
        rope = RoPE3D(d_t=4, d_y=4, d_x=4)
        vec = [0.3 * (i + 1) - 1.5 for i in range(12)]
        norm_before = math.sqrt(sum(v * v for v in vec))
        rotated = rope.apply(vec, (7, 13, 29))
        norm_after = math.sqrt(sum(v * v for v in rotated))
        self.assertAlmostEqual(norm_before, norm_after, places=9)

    def test_rope3d_relative_displacement_invariance(self):
        """Dot product <RoPE3D(q, p1), RoPE3D(k, p2)> must depend strictly on (p1 - p2)."""
        rope = RoPE3D(d_t=4, d_y=4, d_x=4)
        q = [math.sin(i * 0.7) for i in range(12)]
        k = [math.cos(i * 0.5) for i in range(12)]

        p1, p2 = (1, 2, 3), (4, 1, 7)
        shift = (5, 9, 2)
        p1_s = (p1[0] + shift[0], p1[1] + shift[1], p1[2] + shift[2])
        p2_s = (p2[0] + shift[0], p2[1] + shift[1], p2[2] + shift[2])

        dot_orig = sum(a * b for a, b in zip(rope.apply(q, p1), rope.apply(k, p2)))
        dot_shifted = sum(a * b for a, b in zip(rope.apply(q, p1_s), rope.apply(k, p2_s)))
        self.assertAlmostEqual(dot_orig, dot_shifted, places=9)

    def test_native_variable_aspect_ratios_on_shared_dit_weights(self):
        """One VideoDiTBlock must process widescreen (4x8) and portrait (8x4) natively."""
        patcher = SpacetimePatchifier(p_t=2, p_h=2, p_w=2)
        block = VideoDiTBlock(patch_dim=16, d_t=4, d_y=4, d_x=4, gate_alpha=0.25)

        wide_toks, wide_coords = patcher.patchify(self._make_video(2, 4, 8, 2))
        port_toks, port_coords = patcher.patchify(self._make_video(2, 8, 4, 2))

        wide_out = block.forward(wide_toks, wide_coords)
        port_out = block.forward(port_toks, port_coords)

        self.assertEqual(len(wide_out), 8)
        self.assertEqual(len(port_out), 8)
        self.assertNotEqual(wide_out, port_out)

    def test_adaln_zero_gate_preserves_identity_at_step_zero(self):
        """With gate_alpha == 0.0, VideoDiTBlock acts as an exact identity map."""
        patcher = SpacetimePatchifier(p_t=2, p_h=2, p_w=2)
        toks, coords = patcher.patchify(self._make_video(2, 4, 4, 2))
        block = VideoDiTBlock(patch_dim=16, gate_alpha=0.0)
        self.assertEqual(block.forward(toks, coords), toks)


if __name__ == "__main__":
    unittest.main(verbosity=2)

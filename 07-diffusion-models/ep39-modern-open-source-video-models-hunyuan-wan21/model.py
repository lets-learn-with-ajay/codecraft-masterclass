"""
Diffusion Models Masterclass - Episode 39: Modern Open-Source Video Models (HunyuanVideo & Wan 2.1)
Dual-Stream to Single-Stream Video DiT, MLLM Bidirectional Token Refiner & Spacetime Flow Matching
"""

import math
import unittest
from typing import List, Tuple


# ============================================================================
# Phase 1: MLLM Bidirectional Prompt Token Refiner (HunyuanVideo Pattern)
# ============================================================================

def _linear_project(tokens: List[List[float]], weight: List[List[float]]) -> List[List[float]]:
    out: List[List[float]] = []
    for tok in tokens:
        out.append([sum(row[j] * tok[j] for j in range(len(tok))) for row in weight])
    return out


def _self_attention(q: List[List[float]], k: List[List[float]], v: List[List[float]]) -> List[List[float]]:
    n = len(q)
    dim = len(q[0])
    inv_sqrt = 1.0 / math.sqrt(dim)
    outputs: List[List[float]] = []

    for i in range(n):
        scores = [sum(q[i][d] * k[j][d] for d in range(dim)) * inv_sqrt for j in range(n)]
        max_s = max(scores)
        exps = [math.exp(s - max_s) for s in scores]
        denom = sum(exps)
        weights = [e / denom for e in exps]

        ctx = [0.0 for _ in range(dim)]
        for j in range(n):
            wj = weights[j]
            vj = v[j]
            for d in range(dim):
                ctx[d] += wj * vj[d]
        outputs.append(ctx)
    return outputs


class BidirectionalTokenRefiner:
    """
    Converts causally masked decoder-only MLLM text hidden states into
    bidirectional video-aligned conditioning tokens (HunyuanVideo architecture).
    """

    def __init__(self, dim: int = 8):
        self.dim = dim
        scale = 1.0 / math.sqrt(dim)
        self.w_q = [[scale * math.sin((i + 1) * 0.31 + (j + 1) * 0.17) for j in range(dim)] for i in range(dim)]
        self.w_k = [[scale * math.cos((i + 1) * 0.23 + (j + 1) * 0.29) for j in range(dim)] for i in range(dim)]
        self.w_v = [[scale * math.sin((i + 1) * 0.19 + (j + 1) * 0.37) for j in range(dim)] for i in range(dim)]

    def refine(self, causal_text_tokens: List[List[float]]) -> List[List[float]]:
        """Bidirectional attention lets early prompt tokens see late camera/motion cues."""
        q = _linear_project(causal_text_tokens, self.w_q)
        k = _linear_project(causal_text_tokens, self.w_k)
        v = _linear_project(causal_text_tokens, self.w_v)
        attn = _self_attention(q, k, v)
        return [
            [orig[d] + 0.25 * att[d] for d in range(self.dim)]
            for orig, att in zip(causal_text_tokens, attn)
        ]


# ============================================================================
# Phase 2: Hybrid Dual-Stream -> Single-Stream Video DiT Backbone
# ============================================================================

class DualStreamVideoDiTBlock:
    """
    Early Multimodal Fusion Block (HunyuanVideo / Flux.1 MMDiT design):
      - Maintains SEPARATE Q/K/V projections for Video and Text tokens so each
        modality keeps its own representation space.
      - Concatenates [Q_vid; Q_txt], [K_vid; K_txt], [V_vid; V_txt] inside joint
        attention, then splits back to modality-specific residual updates.
    """

    def __init__(self, dim: int = 8):
        self.dim = dim
        scale = 1.0 / math.sqrt(dim)
        self.vid_proj = [[scale * math.sin((i + 1) * 0.21 + (j + 1) * 0.33) for j in range(dim)] for i in range(dim)]
        self.txt_proj = [[scale * math.cos((i + 1) * 0.27 + (j + 1) * 0.19) for j in range(dim)] for i in range(dim)]

    def forward(
        self,
        video_tokens: List[List[float]],
        text_tokens: List[List[float]],
    ) -> Tuple[List[List[float]], List[List[float]]]:
        n_vid = len(video_tokens)
        v_proj = _linear_project(video_tokens, self.vid_proj)
        t_proj = _linear_project(text_tokens, self.txt_proj)

        # Joint multimodal self-attention across concatenated [Video ; Text]
        joint = v_proj + t_proj
        joint_out = _self_attention(joint, joint, joint)

        vid_out = [
            [orig[d] + 0.3 * upd[d] for d in range(self.dim)]
            for orig, upd in zip(video_tokens, joint_out[:n_vid])
        ]
        txt_out = [
            [orig[d] + 0.3 * upd[d] for d in range(self.dim)]
            for orig, upd in zip(text_tokens, joint_out[n_vid:])
        ]
        return vid_out, txt_out


class SingleStreamVideoDiTBlock:
    """
    Deep Unified Backbone Block (HunyuanVideo Stages 21-60):
      - Concatenates already-aligned Video & Text tokens into ONE stream
        sharing a single projection matrix, slashing parameter count by ~45%
        compared to keeping dual streams all the way to the output head.
    """

    def __init__(self, dim: int = 8):
        self.dim = dim
        scale = 1.0 / math.sqrt(dim)
        self.shared_proj = [[scale * math.sin((i + 1) * 0.41 + (j + 1) * 0.13) for j in range(dim)] for i in range(dim)]

    def forward(self, unified_tokens: List[List[float]]) -> List[List[float]]:
        proj = _linear_project(unified_tokens, self.shared_proj)
        attn = _self_attention(proj, proj, proj)
        return [
            [orig[d] + 0.25 * upd[d] for d in range(self.dim)]
            for orig, upd in zip(unified_tokens, attn)
        ]


class HybridOpenVideoDiT:
    """End-to-end HunyuanVideo-style Hybrid Backbone: Refiner -> Dual-Stream -> Single-Stream."""

    def __init__(self, dim: int = 8):
        self.refiner = BidirectionalTokenRefiner(dim=dim)
        self.dual_block = DualStreamVideoDiTBlock(dim=dim)
        self.single_block = SingleStreamVideoDiTBlock(dim=dim)

    def forward(
        self,
        video_tokens: List[List[float]],
        causal_text_tokens: List[List[float]],
    ) -> List[List[float]]:
        n_vid = len(video_tokens)
        refined_txt = self.refiner.refine(causal_text_tokens)
        vid_h, txt_h = self.dual_block.forward(video_tokens, refined_txt)
        unified_out = self.single_block.forward(vid_h + txt_h)
        # Return strictly the updated spacetime video tokens
        return unified_out[:n_vid]


# ============================================================================
# Phase 3: Continuous Spacetime Flow Matching & Resolution Timestep Shift
# ============================================================================

class SpacetimeFlowMatching:
    """
    Continuous Flow Matching engine used by HunyuanVideo, Wan 2.1, and Flux:
      - Straight-line interpolation: z_t = (1 - t) * z_0 + t * eps
      - Target velocity:             v*  = eps - z_0
      - Resolution-aware timestep shift (SD3 / HunyuanVideo / Wan 2.1):
            t_shifted = (shift * t) / (1 + (shift - 1) * t)
        allocating more denoising steps to high-noise global motion structure.
    """

    def __init__(self, shift: float = 5.0):
        self.shift = shift

    def shift_timestep(self, t: float) -> float:
        """Applies high-resolution/video timestep shift s >= 1.0."""
        return (self.shift * t) / (1.0 + (self.shift - 1.0) * t)

    @staticmethod
    def interpolate(z0: List[float], eps: List[float], t: float) -> List[float]:
        return [(1.0 - t) * x + t * e for x, e in zip(z0, eps)]

    @staticmethod
    def target_velocity(z0: List[float], eps: List[float]) -> List[float]:
        return [e - x for x, e in zip(z0, eps)]

    @staticmethod
    def flow_matching_loss(v_pred: List[float], v_target: List[float]) -> float:
        return sum((vp - vt) ** 2 for vp, vt in zip(v_pred, v_target)) / len(v_target)

    @staticmethod
    def euler_step(z_t: List[float], v_pred: List[float], dt: float) -> List[float]:
        """Integrates backward from noise (t=1) toward clean video (t=0): z_{t-dt} = z_t - dt * v."""
        return [zt - dt * vp for zt, vp in zip(z_t, v_pred)]


# ============================================================================
# Verification Suite
# ============================================================================

class TestHunyuanWanVideoDiT(unittest.TestCase):
    def setUp(self):
        self.dim = 8
        self.vid_tokens = [[0.4 * math.sin((i + 1) * 0.5 + d * 0.2) for d in range(self.dim)] for i in range(6)]
        self.txt_tokens = [[0.3 * math.cos((i + 1) * 0.4 + d * 0.3) for d in range(self.dim)] for i in range(4)]

    def test_bidirectional_refiner_propagates_late_prompt_context_to_token_0(self):
        """Mutating the final prompt token must update token 0 after bidirectional refinement."""
        refiner = BidirectionalTokenRefiner(dim=self.dim)
        base = refiner.refine(self.txt_tokens)

        mutated = [list(tok) for tok in self.txt_tokens]
        mutated[-1] = [4.0 for _ in range(self.dim)]
        after = refiner.refine(mutated)
        self.assertNotEqual(base[0], after[0])

    def test_hybrid_dual_to_single_stream_preserves_video_shape_and_couples_text(self):
        """Hybrid Video DiT must return exact N_vid tokens modulated by text prompt conditioning."""
        model = HybridOpenVideoDiT(dim=self.dim)
        out_a = model.forward(self.vid_tokens, self.txt_tokens)
        self.assertEqual(len(out_a), len(self.vid_tokens))
        self.assertEqual(len(out_a[0]), self.dim)

        alt_txt = [[-v for v in tok] for tok in self.txt_tokens]
        out_b = model.forward(self.vid_tokens, alt_txt)
        self.assertNotEqual(out_a, out_b)

    def test_flow_matching_straight_line_endpoints_exact(self):
        """z_t = (1-t)*z0 + t*eps must equal z0 at t=0 and eps at t=1."""
        z0 = [0.2 * i for i in range(self.dim)]
        eps = [-0.5 + 0.1 * i for i in range(self.dim)]
        self.assertEqual(SpacetimeFlowMatching.interpolate(z0, eps, 0.0), z0)
        self.assertEqual(SpacetimeFlowMatching.interpolate(z0, eps, 1.0), eps)

    def test_timestep_shift_biases_toward_high_noise_motion_structure(self):
        """With shift=5.0, interior timesteps shift strictly upward while endpoints stay 0 and 1."""
        fm = SpacetimeFlowMatching(shift=5.0)
        self.assertAlmostEqual(fm.shift_timestep(0.0), 0.0, places=9)
        self.assertAlmostEqual(fm.shift_timestep(1.0), 1.0, places=9)
        self.assertGreater(fm.shift_timestep(0.5), 0.5)
        self.assertAlmostEqual(fm.shift_timestep(0.5), 5.0 / 6.0, places=9)

    def test_euler_ode_recovers_exact_clean_video_under_oracle_velocity(self):
        """Along a straight-line Flow Matching path, Euler steps with exact v* recover z0 cleanly."""
        z0 = [0.3 * math.sin(i) for i in range(self.dim)]
        eps = [0.7 * math.cos(i) for i in range(self.dim)]
        v_star = SpacetimeFlowMatching.target_velocity(z0, eps)
        self.assertAlmostEqual(SpacetimeFlowMatching.flow_matching_loss(v_star, v_star), 0.0, places=9)

        z = list(eps)
        steps = 4
        dt = 1.0 / steps
        for _ in range(steps):
            z = SpacetimeFlowMatching.euler_step(z, v_star, dt)
        for zi, target in zip(z, z0):
            self.assertAlmostEqual(zi, target, places=9)


if __name__ == "__main__":
    unittest.main(verbosity=2)

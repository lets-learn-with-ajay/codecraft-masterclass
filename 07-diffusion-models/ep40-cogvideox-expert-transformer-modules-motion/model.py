"""
Diffusion Models Masterclass - Episode 40: CogVideoX & Expert Transformer Modules
Expert Adaptive LayerNorm (ExpertAdaLN), Dynamic Sequence Masking & Motion Continuity
"""

import math
import unittest
from typing import List, Tuple, Dict


# ============================================================================
# Phase 1: Expert Adaptive LayerNorm (Modality-Specific Normalization)
# ============================================================================

def _layer_norm(vec: List[float], eps: float = 1e-6) -> List[float]:
    mean = sum(vec) / len(vec)
    var = sum((x - mean) ** 2 for x in vec) / len(vec)
    inv_std = 1.0 / math.sqrt(var + eps)
    return [(x - mean) * inv_std for x in vec]


class ExpertAdaLN:
    """
    THUDM CogVideoX Expert Adaptive LayerNorm:
    Because T5 text embeddings and 3D Causal VAE video latents occupy distinct
    statistical distributions, CogVideoX routes each modality through its OWN
    timestep-conditioned (gamma, beta) affine expert BEFORE joint 3D attention.
    """

    def __init__(self, dim: int = 8):
        self.dim = dim
        # Dedicated text expert modulation weights
        self.txt_gamma = [1.0 + 0.15 * math.sin((d + 1) * 0.4) for d in range(dim)]
        self.txt_beta = [0.05 * math.cos((d + 1) * 0.3) for d in range(dim)]
        # Dedicated video expert modulation weights
        self.vid_gamma = [1.0 + 0.25 * math.cos((d + 1) * 0.5) for d in range(dim)]
        self.vid_beta = [-0.04 * math.sin((d + 1) * 0.2) for d in range(dim)]

    def modulate_text(self, tokens: List[List[float]], t_scale: float = 1.0) -> List[List[float]]:
        out: List[List[float]] = []
        for tok in tokens:
            normed = _layer_norm(tok)
            out.append([
                normed[d] * (1.0 + t_scale * (self.txt_gamma[d] - 1.0)) + t_scale * self.txt_beta[d]
                for d in range(self.dim)
            ])
        return out

    def modulate_video(self, tokens: List[List[float]], t_scale: float = 1.0) -> List[List[float]]:
        out: List[List[float]] = []
        for tok in tokens:
            normed = _layer_norm(tok)
            out.append([
                normed[d] * (1.0 + t_scale * (self.vid_gamma[d] - 1.0)) + t_scale * self.vid_beta[d]
                for d in range(self.dim)
            ])
        return out


# ============================================================================
# Phase 2: Dynamic Variable-Length Masked 3D Expert Attention Block
# ============================================================================

class CogVideoXExpertBlock:
    """
    CogVideoX Expert Transformer Block:
      1. Applies separate ExpertAdaLN to Text vs Video tokens.
      2. Concatenates [Text ; Video] into a unified sequence with a dynamic
         boolean `valid_mask` (False on right-padded tokens for variable-length clips).
      3. Computes masked full 3D self-attention (-inf logit mask on padding),
         guaranteeing zero information leakage from padded slots.
    """

    def __init__(self, dim: int = 8):
        self.dim = dim
        self.expert_norm = ExpertAdaLN(dim=dim)
        scale = 1.0 / math.sqrt(dim)
        self.w_q = [[scale * math.sin((i + 1) * 0.29 + (j + 1) * 0.17) for j in range(dim)] for i in range(dim)]
        self.w_k = [[scale * math.cos((i + 1) * 0.23 + (j + 1) * 0.31) for j in range(dim)] for i in range(dim)]
        self.w_v = [[scale * math.sin((i + 1) * 0.19 + (j + 1) * 0.37) for j in range(dim)] for i in range(dim)]

    @staticmethod
    def _proj(tokens: List[List[float]], weight: List[List[float]]) -> List[List[float]]:
        return [[sum(row[j] * tok[j] for j in range(len(tok))) for row in weight] for tok in tokens]

    def forward(
        self,
        text_tokens: List[List[float]],
        video_tokens: List[List[float]],
        text_mask: List[bool],
        video_mask: List[bool],
        t_scale: float = 1.0,
    ) -> Tuple[List[List[float]], List[List[float]]]:
        n_txt = len(text_tokens)
        txt_mod = self.expert_norm.modulate_text(text_tokens, t_scale=t_scale)
        vid_mod = self.expert_norm.modulate_video(video_tokens, t_scale=t_scale)

        joint = txt_mod + vid_mod
        valid_mask = list(text_mask) + list(video_mask)

        q = self._proj(joint, self.w_q)
        k = self._proj(joint, self.w_k)
        v = self._proj(joint, self.w_v)

        inv_sqrt_d = 1.0 / math.sqrt(self.dim)
        n = len(joint)
        attended: List[List[float]] = []

        for i in range(n):
            if not valid_mask[i]:
                attended.append([0.0 for _ in range(self.dim)])
                continue

            # Masked dot-product scores: strictly exclude invalid/padded keys
            valid_indices = [j for j in range(n) if valid_mask[j]]
            raw_scores = [
                sum(q[i][d] * k[j][d] for d in range(self.dim)) * inv_sqrt_d
                for j in valid_indices
            ]
            max_s = max(raw_scores)
            exps = [math.exp(s - max_s) for s in raw_scores]
            denom = sum(exps)

            ctx = [0.0 for _ in range(self.dim)]
            for idx_pos, j in enumerate(valid_indices):
                w = exps[idx_pos] / denom
                vj = v[j]
                for d in range(self.dim):
                    ctx[d] += w * vj[d]
            attended.append(ctx)

        txt_out = [
            [orig[d] + 0.3 * upd[d] for d in range(self.dim)] if text_mask[i] else list(orig)
            for i, (orig, upd) in enumerate(zip(text_tokens, attended[:n_txt]))
        ]
        vid_out = [
            [orig[d] + 0.3 * upd[d] for d in range(self.dim)] if video_mask[i] else list(orig)
            for i, (orig, upd) in enumerate(zip(video_tokens, attended[n_txt:]))
        ]
        return txt_out, vid_out


# ============================================================================
# Phase 3: Progressive Curriculum & Motion-Continuity Acceleration Loss
# ============================================================================

def compute_motion_continuity_loss(frame_latents: List[List[float]]) -> float:
    """
    Second-order finite difference (acceleration) smoothness metric across frames:
        a_t = (z_{t+1} - z_t) - (z_t - z_{t-1}) = z_{t+1} - 2*z_t + z_{t-1}
    Vanishes identically for constant-velocity smooth motion while heavily
    penalizing abrupt frame-to-frame flicker or teleportation artifacts.
    """
    if len(frame_latents) < 3:
        return 0.0
    dim = len(frame_latents[0])
    total_sq = 0.0
    count = 0
    for t in range(1, len(frame_latents) - 1):
        prev_f, curr_f, next_f = frame_latents[t - 1], frame_latents[t], frame_latents[t + 1]
        for d in range(dim):
            accel = next_f[d] - 2.0 * curr_f[d] + prev_f[d]
            total_sq += accel * accel
            count += 1
    return total_sq / max(1, count)


def build_progressive_schedule() -> List[Dict[str, object]]:
    """CogVideoX multi-stage progressive resolution & sequence-length curriculum."""
    return [
        {"stage": "1_image_pretrain", "frames": 1, "resolution": "480p", "tokens": 1350},
        {"stage": "2_short_video", "frames": 25, "resolution": "480p", "tokens": 9450},
        {"stage": "3_long_hd_video", "frames": 49, "resolution": "720p", "tokens": 17550},
    ]


# ============================================================================
# Verification Suite
# ============================================================================

class TestCogVideoXExpertTransformer(unittest.TestCase):
    def setUp(self):
        self.dim = 8
        self.txt = [[0.4 * math.sin((i + 1) * 0.5 + d * 0.2) for d in range(self.dim)] for i in range(4)]
        self.vid = [[0.3 * math.cos((i + 1) * 0.4 + d * 0.3) for d in range(self.dim)] for i in range(6)]

    def test_expert_adaln_applies_distinct_modality_experts(self):
        """Identical input vectors must be modulated differently by text vs video experts."""
        norm = ExpertAdaLN(dim=self.dim)
        sample = [[0.1 * (d + 1) for d in range(self.dim)]]
        txt_m = norm.modulate_text(sample, t_scale=1.0)
        vid_m = norm.modulate_video(sample, t_scale=1.0)
        self.assertNotEqual(txt_m, vid_m)

    def test_dynamic_mask_strictly_isolates_padding_tokens(self):
        """Mutating masked padding tokens to 999.0 must not alter any valid video output."""
        block = CogVideoXExpertBlock(dim=self.dim)
        txt_mask = [True, True, True, False]
        vid_mask = [True, True, True, True, False, False]

        txt_a, vid_a = block.forward(self.txt, self.vid, txt_mask, vid_mask)

        txt_pad_mut = [list(r) for r in self.txt]
        vid_pad_mut = [list(r) for r in self.vid]
        txt_pad_mut[3] = [999.0] * self.dim
        vid_pad_mut[4] = [-999.0] * self.dim
        vid_pad_mut[5] = [777.0] * self.dim

        txt_b, vid_b = block.forward(txt_pad_mut, vid_pad_mut, txt_mask, vid_mask)

        for i in range(3):
            self.assertEqual(txt_a[i], txt_b[i])
        for i in range(4):
            self.assertEqual(vid_a[i], vid_b[i])

    def test_joint_expert_attention_couples_valid_text_to_video(self):
        """Changing a valid text token must propagate semantic conditioning into video tokens."""
        block = CogVideoXExpertBlock(dim=self.dim)
        txt_mask = [True] * 4
        vid_mask = [True] * 6

        _, vid_a = block.forward(self.txt, self.vid, txt_mask, vid_mask)
        alt_txt = [[-v for v in row] for row in self.txt]
        _, vid_b = block.forward(alt_txt, self.vid, txt_mask, vid_mask)
        self.assertNotEqual(vid_a, vid_b)

    def test_motion_continuity_loss_zero_for_smooth_linear_motion(self):
        """Constant-velocity linear camera pan must yield exact 0.0 acceleration penalty."""
        smooth_pan = [[0.1 * d + 0.25 * t for d in range(self.dim)] for t in range(8)]
        self.assertAlmostEqual(compute_motion_continuity_loss(smooth_pan), 0.0, places=9)

        jittered = [list(row) for row in smooth_pan]
        jittered[4] = [v + 2.5 for v in jittered[4]]
        self.assertGreater(compute_motion_continuity_loss(jittered), 1.0)

    def test_progressive_curriculum_strictly_scales_frame_count(self):
        """Progressive stages must increase frame counts and token budgets monotonically."""
        stages = build_progressive_schedule()
        self.assertEqual(len(stages), 3)
        self.assertLess(stages[0]["frames"], stages[1]["frames"])
        self.assertLess(stages[1]["frames"], stages[2]["frames"])
        self.assertLess(stages[0]["tokens"], stages[2]["tokens"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""
Diffusion Models Masterclass - Episode 36: Spatiotemporal Video Diffusion
5D Latent Volumes (B x C x T x H x W), Factorized Space-Time Attention & Zero-Init Temporal Blocks
"""

import math
import unittest
from typing import List, Tuple, Dict


# ============================================================================
# Phase 1: 5D Video Latent Volume (B, C, T, H, W) & Temporal Positional Encoding
# ============================================================================

class VideoLatentVolume:
    """
    Represents a 5D spatiotemporal video latent tensor of shape (B, C, T, H, W)
    stored as nested lists: data[b][t][h][w][c] for intuitive spatial/temporal slicing.
    """

    def __init__(self, batch: int, channels: int, frames: int, height: int, width: int):
        self.batch = batch
        self.channels = channels
        self.frames = frames
        self.height = height
        self.width = width
        self.data: List[List[List[List[List[float]]]]] = [
            [
                [
                    [
                        [
                            0.4 * math.sin((b + 1) * 0.3 + (t + 1) * 0.45 + (h + 1) * 0.25 + (w + 1) * 0.19 + c * 0.11)
                            for c in range(channels)
                        ]
                        for w in range(width)
                    ]
                    for h in range(height)
                ]
                for t in range(frames)
            ]
            for b in range(batch)
        ]

    @property
    def shape(self) -> Tuple[int, int, int, int, int]:
        """Returns canonical PyTorch 5D video layout: (B, C, T, H, W)."""
        return (self.batch, self.channels, self.frames, self.height, self.width)

    def clone(self) -> "VideoLatentVolume":
        out = VideoLatentVolume(self.batch, self.channels, self.frames, self.height, self.width)
        out.data = [
            [[[list(vec) for vec in row] for row in frame] for frame in vid]
            for vid in self.data
        ]
        return out


def sinusoidal_temporal_encoding(num_frames: int, channels: int) -> List[List[float]]:
    """Computes sinusoidal temporal positional embeddings PE[t, c] for frame index t."""
    pe: List[List[float]] = []
    for t in range(num_frames):
        vec: List[float] = []
        for c in range(channels):
            div = 10000.0 ** ((2 * (c // 2)) / max(1, channels))
            val = math.sin(t / div) if c % 2 == 0 else math.cos(t / div)
            vec.append(val)
        pe.append(vec)
    return pe


# ============================================================================
# Phase 2: Scaled Dot-Product Attention & Factorized Space-Time Block
# ============================================================================

def scaled_dot_product_attention(tokens: List[List[float]]) -> List[List[float]]:
    """
    Computes multi-token self-attention over sequence of shape (L, C):
        Attn(X) = softmax((X @ X^T) / sqrt(C)) @ X
    """
    seq_len = len(tokens)
    dim = len(tokens[0])
    inv_sqrt_d = 1.0 / math.sqrt(dim)

    outputs: List[List[float]] = []
    for i in range(seq_len):
        qi = tokens[i]
        scores = [
            sum(qi[c] * tokens[j][c] for c in range(dim)) * inv_sqrt_d
            for j in range(seq_len)
        ]
        max_s = max(scores)
        exps = [math.exp(s - max_s) for s in scores]
        denom = sum(exps)
        weights = [e / denom for e in exps]

        out_vec = [0.0 for _ in range(dim)]
        for j in range(seq_len):
            wj = weights[j]
            vj = tokens[j]
            for c in range(dim):
                out_vec[c] += wj * vj[c]
        outputs.append(out_vec)
    return outputs


def compare_attention_complexity(frames: int, height: int, width: int) -> Dict[str, float]:
    """
    Compares quadratic token-pair operations:
      - Full 3D Joint Attention:       (T * H * W)^2
      - Factorized Space-Time Attn:    T * (H * W)^2 + (H * W) * T^2
    """
    spatial_tokens = height * width
    full_3d_ops = (frames * spatial_tokens) ** 2
    factorized_ops = frames * (spatial_tokens ** 2) + spatial_tokens * (frames ** 2)
    return {
        "full_3d_ops": float(full_3d_ops),
        "factorized_ops": float(factorized_ops),
        "speedup_ratio": full_3d_ops / factorized_ops,
    }


# ============================================================================
# Phase 3: Interleaved Spatial + Zero-Initialized Temporal Residual Block
# ============================================================================

class FactorizedSpatiotemporalBlock:
    """
    Inflated 2D-to-3D Video Diffusion Block (AnimateDiff / SVD / Sora-style):
      1. Spatial Self-Attention runs independently inside each frame over (H*W) patches.
      2. Temporal Self-Attention runs across T frames at each fixed pixel coordinate (h, w).
      3. Residual gate `temporal_alpha` initializes to 0.0 so a pretrained 2D image
         diffusion backbone starts as an exact identity map on step 0 without flicker.
    """

    def __init__(self, channels: int, temporal_alpha: float = 0.0):
        self.channels = channels
        self.temporal_alpha = temporal_alpha

    def spatial_attention_pass(self, vol: VideoLatentVolume) -> VideoLatentVolume:
        """Applies self-attention strictly within each frame's H*W spatial grid."""
        out = vol.clone()
        for b in range(vol.batch):
            for t in range(vol.frames):
                # Flatten (H, W, C) -> (H*W, C)
                flat = [
                    out.data[b][t][h][w]
                    for h in range(vol.height)
                    for w in range(vol.width)
                ]
                attended = scaled_dot_product_attention(flat)
                idx = 0
                for h in range(vol.height):
                    for w in range(vol.width):
                        # Residual connection
                        out.data[b][t][h][w] = [
                            orig + 0.25 * att
                            for orig, att in zip(out.data[b][t][h][w], attended[idx])
                        ]
                        idx += 1
        return out

    def temporal_attention_pass(self, vol: VideoLatentVolume) -> VideoLatentVolume:
        """Applies temporal self-attention across T frames for each fixed (h, w) coordinate."""
        out = vol.clone()
        if self.temporal_alpha == 0.0:
            # Exact zero-init residual bypass: guarantees bit-exact pretrained 2D preservation
            return out

        pe = sinusoidal_temporal_encoding(vol.frames, vol.channels)
        for b in range(vol.batch):
            for h in range(vol.height):
                for w in range(vol.width):
                    # Gather T-length sequence at pixel (h, w) + temporal positional encoding
                    seq = [
                        [out.data[b][t][h][w][c] + 0.05 * pe[t][c] for c in range(vol.channels)]
                        for t in range(vol.frames)
                    ]
                    attended = scaled_dot_product_attention(seq)
                    for t in range(vol.frames):
                        out.data[b][t][h][w] = [
                            orig + self.temporal_alpha * att
                            for orig, att in zip(out.data[b][t][h][w], attended[t])
                        ]
        return out

    def forward(self, vol: VideoLatentVolume) -> VideoLatentVolume:
        h_spatial = self.spatial_attention_pass(vol)
        return self.temporal_attention_pass(h_spatial)


def measure_frame_to_frame_variance(vol: VideoLatentVolume) -> float:
    """Measures mean squared difference between consecutive frames t and t+1."""
    total_sq = 0.0
    count = 0
    for b in range(vol.batch):
        for t in range(vol.frames - 1):
            for h in range(vol.height):
                for w in range(vol.width):
                    for c in range(vol.channels):
                        diff = vol.data[b][t + 1][h][w][c] - vol.data[b][t][h][w][c]
                        total_sq += diff * diff
                        count += 1
    return total_sq / max(1, count)


# ============================================================================
# Verification Suite
# ============================================================================

class TestSpatiotemporalVideoDiffusion(unittest.TestCase):
    def setUp(self):
        self.vol = VideoLatentVolume(batch=1, channels=8, frames=6, height=4, width=4)

    def test_5d_video_latent_shape_preserved(self):
        """Factorized block must preserve exact 5D latent tensor shape (B, C, T, H, W)."""
        block = FactorizedSpatiotemporalBlock(channels=8, temporal_alpha=0.5)
        out = block.forward(self.vol)
        self.assertEqual(out.shape, (1, 8, 6, 4, 4))

    def test_factorized_attention_beats_full_3d_complexity(self):
        """For 16-frame 32x32 latents, factorized attention must deliver >15x FLOPs reduction."""
        stats = compare_attention_complexity(frames=16, height=32, width=32)
        self.assertGreater(stats["speedup_ratio"], 15.0)
        self.assertLess(stats["factorized_ops"], stats["full_3d_ops"])

    def test_zero_init_temporal_block_preserves_2d_identity(self):
        """At temporal_alpha == 0.0, temporal pass must be a bit-exact identity map."""
        block = FactorizedSpatiotemporalBlock(channels=8, temporal_alpha=0.0)
        after_spatial = block.spatial_attention_pass(self.vol)
        after_full = block.forward(self.vol)
        self.assertEqual(after_spatial.data, after_full.data)

    def test_spatial_pass_keeps_frames_strictly_independent(self):
        """Mutating frame 0 must not leak into frame 5 during spatial-only attention."""
        block = FactorizedSpatiotemporalBlock(channels=8, temporal_alpha=0.0)
        baseline = block.spatial_attention_pass(self.vol)

        perturbed = self.vol.clone()
        for h in range(perturbed.height):
            for w in range(perturbed.width):
                perturbed.data[0][0][h][w] = [9.9 for _ in range(perturbed.channels)]

        out_perturbed = block.spatial_attention_pass(perturbed)
        self.assertEqual(baseline.data[0][5], out_perturbed.data[0][5])

    def test_temporal_attention_enables_cross_frame_coupling(self):
        """With temporal_alpha > 0, mutating frame 0 must propagate motion context to frame 5."""
        block = FactorizedSpatiotemporalBlock(channels=8, temporal_alpha=0.5)
        baseline = block.forward(self.vol)

        perturbed = self.vol.clone()
        for h in range(perturbed.height):
            for w in range(perturbed.width):
                perturbed.data[0][0][h][w] = [5.0 for _ in range(perturbed.channels)]

        out_perturbed = block.forward(perturbed)
        self.assertNotEqual(baseline.data[0][5], out_perturbed.data[0][5])
        self.assertGreater(measure_frame_to_frame_variance(out_perturbed), 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

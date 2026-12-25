"""
Diffusion Models Masterclass - Episode 37: 3D Causal Variational Autoencoders (3D Causal VAE)
Causal 3D Convolutions, 4x Temporal + 8x Spatial Compression & Memory-Efficient Tiled Decoding
"""

import math
import unittest
from typing import List, Tuple, Dict


# ============================================================================
# Phase 1: Causal 3D Convolution (Strict Past-Only Temporal Padding)
# ============================================================================

class CausalConv3D:
    """
    Implements a 1D-temporal / spatial-factorized Causal 3D Convolution:
      - Temporal kernel size k_t pads strictly on the LEFT (past frames) using
        first-frame replication: pad_left = k_t - 1, pad_right = 0.
      - Guarantees zero future information leakage: output[t] depends ONLY on
        input[0..=t]. This allows the exact same 3D VAE weights to encode both
        single static images (T=1) and arbitrary-length videos (T = 1 + 4k).
    """

    def __init__(self, kernel_t: int = 3):
        self.kernel_t = kernel_t
        # Normalized causal temporal taps [oldest ... current]
        raw = [0.2, 0.3, 0.5] if kernel_t == 3 else [1.0 / kernel_t] * kernel_t
        self.weights_t = raw

    def forward(self, frames: List[List[float]]) -> List[List[float]]:
        """
        frames: shape (T, D) representing flattened spatial features per frame.
        Returns shape (T, D) with strict temporal causality.
        """
        num_frames = len(frames)
        dim = len(frames[0])
        pad_left = self.kernel_t - 1

        # Replicate frame 0 on the left (CogVideoX / HunyuanVideo / Wan 2.1 convention)
        padded = [frames[0] for _ in range(pad_left)] + list(frames)

        outputs: List[List[float]] = []
        for t in range(num_frames):
            out_vec = [0.0 for _ in range(dim)]
            for k in range(self.kernel_t):
                wk = self.weights_t[k]
                src = padded[t + k]
                for d in range(dim):
                    out_vec[d] += wk * src[d]
            outputs.append(out_vec)
        return outputs


# ============================================================================
# Phase 2: 3D Causal VAE (4x Temporal x 8x Spatial Compression + KL Latent)
# ============================================================================

class CausalVideoVAE:
    """
    Compresses video clips of length T = 1 + 4*k into T_lat = 1 + k latent slices:
      - Frame 0 stays isolated (preserving 1-frame image autoencoding).
      - Each subsequent 4-frame group compresses into 1 temporal latent slice.
      - Combined with 8x8 spatial downsampling -> 4 * 8 * 8 = 256x volumetric compression.
    """

    def __init__(self, temporal_factor: int = 4, spatial_factor: int = 8):
        self.temporal_factor = temporal_factor
        self.spatial_factor = spatial_factor
        self.enc_conv = CausalConv3D(kernel_t=3)
        self.dec_conv = CausalConv3D(kernel_t=3)

    def volumetric_compression_stats(self, frames: int, height: int, width: int) -> Dict[str, float]:
        """Computes compressed 3D latent dimensions and total volumetric compression ratio."""
        t_lat = 1 + max(0, (frames - 1) // self.temporal_factor)
        h_lat = max(1, height // self.spatial_factor)
        w_lat = max(1, width // self.spatial_factor)
        pixel_voxels = frames * height * width
        latent_voxels = t_lat * h_lat * w_lat
        return {
            "t_lat": float(t_lat),
            "h_lat": float(h_lat),
            "w_lat": float(w_lat),
            "volumetric_ratio": pixel_voxels / latent_voxels,
        }

    def encode(self, video_frames: List[List[float]]) -> Tuple[List[List[float]], List[List[float]]]:
        """Encodes (T, D) frames -> (mu, logvar) of shape (T_lat, D)."""
        causal_feats = self.enc_conv.forward(video_frames)
        dim = len(causal_feats[0])

        # Frame 0 kept intact so T=1 image encoding works identically
        mu: List[List[float]] = [list(causal_feats[0])]
        logvar: List[List[float]] = [[-2.0 for _ in range(dim)]]

        idx = 1
        while idx < len(causal_feats):
            group = causal_feats[idx : idx + self.temporal_factor]
            mean_vec = [
                sum(frame[d] for frame in group) / len(group)
                for d in range(dim)
            ]
            mu.append(mean_vec)
            logvar.append([-2.0 for _ in range(dim)])
            idx += self.temporal_factor

        return mu, logvar

    def kl_divergence(self, mu: List[List[float]], logvar: List[List[float]]) -> float:
        """Standard Gaussian KL penalty: -0.5 * mean(1 + logvar - mu^2 - exp(logvar))."""
        total = 0.0
        count = 0
        for m_row, lv_row in zip(mu, logvar):
            for m, lv in zip(m_row, lv_row):
                total += -0.5 * (1.0 + lv - m * m - math.exp(lv))
                count += 1
        return total / max(1, count)

    def decode(self, latents: List[List[float]], is_first_chunk: bool = True) -> List[List[float]]:
        """
        Expands latent slices back into pixel-frame sequence:
          - First chunk preserves 1-frame image anchor: 1 + 4 * (T_lat - 1) frames
          - Subsequent temporal tiles expand every latent slice by temporal_factor: 4 * T_lat frames
        """
        if not latents:
            return []
        expanded: List[List[float]] = []
        if is_first_chunk:
            expanded.append(list(latents[0]))
            tail = latents[1:]
        else:
            tail = latents
        for slice_vec in tail:
            for _ in range(self.temporal_factor):
                expanded.append(list(slice_vec))
        return self.dec_conv.forward(expanded)


# ============================================================================
# Phase 3: Memory-Efficient Tiled Temporal Decoding with Linear Blending
# ============================================================================

class TiledVideoDecoder:
    """
    Decodes long latent videos in fixed-size temporal tiles with overlap blending,
    bounding peak GPU activation memory to O(tile_frames) instead of O(T_total).
    """

    def __init__(self, vae: CausalVideoVAE, tile_latents: int = 3, overlap_latents: int = 1):
        assert overlap_latents < tile_latents, "overlap must be strictly smaller than tile size"
        self.vae = vae
        self.tile_latents = tile_latents
        self.overlap_latents = overlap_latents

    def decode_tiled(self, latents: List[List[float]]) -> Tuple[List[List[float]], int]:
        """
        Decodes `latents` in overlapping temporal tiles and cross-fades seams.
        Guarantees exact frame count match: 1 + temporal_factor * (len(latents) - 1).
        Returns (reconstructed_frames, max_tile_latent_slice_seen).
        """
        total_lat = len(latents)
        if total_lat <= self.tile_latents:
            return self.vae.decode(latents, is_first_chunk=True), total_lat

        stride = self.tile_latents - self.overlap_latents
        overlap_frames = self.overlap_latents * self.vae.temporal_factor

        merged: List[List[float]] = []
        max_chunk = 0
        start = 0

        while start < total_lat:
            end = min(total_lat, start + self.tile_latents)
            chunk = latents[start:end]
            max_chunk = max(max_chunk, len(chunk))
            decoded_chunk = self.vae.decode(chunk, is_first_chunk=(start == 0))

            if not merged:
                merged.extend(decoded_chunk)
            else:
                blend_len = min(overlap_frames, len(merged), len(decoded_chunk))
                # Linear cross-fade across overlapping temporal seam
                for k in range(blend_len):
                    alpha = (k + 1) / (blend_len + 1)
                    prev_vec = merged[len(merged) - blend_len + k]
                    curr_vec = decoded_chunk[k]
                    merged[len(merged) - blend_len + k] = [
                        (1.0 - alpha) * p + alpha * c for p, c in zip(prev_vec, curr_vec)
                    ]
                merged.extend(decoded_chunk[blend_len:])

            if end == total_lat:
                break
            start += stride

        return merged, max_chunk


# ============================================================================
# Verification Suite
# ============================================================================

class TestCausal3DVideoVAE(unittest.TestCase):
    def setUp(self):
        self.dim = 8
        # 17 frames = 1 + 4*4 -> compresses to 5 temporal latent slices
        self.frames_17 = [
            [0.5 * math.sin((t + 1) * 0.35 + d * 0.21) for d in range(self.dim)]
            for t in range(17)
        ]

    def test_causal_conv3d_strict_no_future_leakage(self):
        """Mutating future frames t >= 1 must produce bit-exact identical output at t = 0."""
        conv = CausalConv3D(kernel_t=3)
        base_out = conv.forward(self.frames_17)

        mutated = [list(f) for f in self.frames_17]
        for t in range(1, len(mutated)):
            mutated[t] = [99.0 for _ in range(self.dim)]
        mut_out = conv.forward(mutated)

        self.assertEqual(base_out[0], mut_out[0])
        self.assertNotEqual(base_out[5], mut_out[5])

    def test_single_frame_image_and_17_frame_video_compression(self):
        """3D Causal VAE must handle both T=1 images and T=17 videos (1+4k -> 1+k)."""
        vae = CausalVideoVAE(temporal_factor=4, spatial_factor=8)

        mu_img, _ = vae.encode([self.frames_17[0]])
        self.assertEqual(len(mu_img), 1)

        mu_vid, logvar_vid = vae.encode(self.frames_17)
        self.assertEqual(len(mu_vid), 5)  # 1 + (17 - 1) // 4 == 5
        self.assertGreaterEqual(vae.kl_divergence(mu_vid, logvar_vid), 0.0)

        decoded = vae.decode(mu_vid)
        self.assertEqual(len(decoded), 17)

    def test_volumetric_compression_exceeds_200x(self):
        """4x temporal + 8x8 spatial compression on 65-frame 1080p video exceeds 200x."""
        vae = CausalVideoVAE(temporal_factor=4, spatial_factor=8)
        stats = vae.volumetric_compression_stats(frames=65, height=1024, width=1024)
        self.assertEqual(stats["t_lat"], 17.0)
        self.assertEqual(stats["h_lat"], 128.0)
        self.assertGreater(stats["volumetric_ratio"], 240.0)

    def test_tiled_decoder_bounds_peak_chunk_memory(self):
        """Tiled decoding of 9 latent slices with tile_latents=3 never processes >3 slices at once."""
        vae = CausalVideoVAE(temporal_factor=4, spatial_factor=8)
        latents_9 = [
            [0.3 * math.cos(t * 0.4 + d * 0.2) for d in range(self.dim)]
            for t in range(9)
        ]
        tiler = TiledVideoDecoder(vae, tile_latents=3, overlap_latents=1)
        frames, max_chunk = tiler.decode_tiled(latents_9)
        self.assertEqual(max_chunk, 3)
        self.assertEqual(len(frames), 33)  # Exact match: 1 + 4 * (9 - 1) == 33 frames
        self.assertTrue(all(math.isfinite(v) for row in frames for v in row))

    def test_kl_divergence_vanishes_for_standard_normal_latent(self):
        """KL(N(0, I) || N(0, I)) must equal exactly 0.0."""
        vae = CausalVideoVAE()
        zeros = [[0.0] * self.dim for _ in range(4)]
        self.assertAlmostEqual(vae.kl_divergence(zeros, zeros), 0.0, places=9)


if __name__ == "__main__":
    unittest.main(verbosity=2)

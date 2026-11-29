"""
Diffusion Models Masterclass - Episode 29: ControlNet Architecture
Zero-Convolution Cloned Encoders, Locked Diffusion Backbones, and Spatial Conditioning
"""

import math
import random
import unittest
from dataclasses import dataclass
from typing import List, Tuple, Optional, Dict


# ============================================================================
# Phase 1: Zero-Initialized 1x1 Convolution Core Math
# ============================================================================

class ZeroConv2d:
    """
    Mathematical implementation of Zero-Initialized 1x1 Convolution:
    Z(x; W, b) = W * x + b
    Initialized strictly with:
    W = 0, b = 0
    Properties:
    1. At training step 0: Z(x; 0, 0) = 0, ensuring zero disturbance to frozen model.
    2. Gradient: dZ/dx = W = 0 (initially), but dZ/dW = x, allowing gradients to update W.
    """
    def __init__(self, in_channels: int, out_channels: int):
        self.in_channels = in_channels
        self.out_channels = out_channels
        # Weight shape [out_channels, in_channels]
        self.weights = [[0.0 for _ in range(in_channels)] for _ in range(out_channels)]
        self.bias = [0.0 for _ in range(out_channels)]

    def forward(self, x: List[List[List[float]]]) -> List[List[List[float]]]:
        """
        Forward pass for tensor shaped [channels, height, width].
        """
        c_in = len(x)
        h = len(x[0])
        w = len(x[0][0])
        assert c_in == self.in_channels, f"Expected {self.in_channels} channels, got {c_in}"

        out = []
        for oc in range(self.out_channels):
            channel_map = []
            b = self.bias[oc]
            w_row = self.weights[oc]
            for r in range(h):
                row = []
                for col in range(w):
                    # 1x1 convolution is a dot product over input channels
                    val = b
                    for ic in range(self.in_channels):
                        val += w_row[ic] * x[ic][r][col]
                    row.append(val)
                channel_map.append(row)
            out.append(channel_map)
        return out


# ============================================================================
# Phase 2: Conditioning Hint Processor & Cloned Encoder Block
# ============================================================================

class SpatialHintEncoder:
    """
    Encodes raw spatial hints (e.g., Canny edge, depth map, OpenPose skeleton)
    from [3, H_img, W_img] into matching latent feature dimensions [C_latent, H, W].
    """
    def __init__(self, in_channels: int = 3, out_channels: int = 64):
        self.in_channels = in_channels
        self.out_channels = out_channels
        # Simple projection kernel matrix
        self.scale = 1.0 / math.sqrt(in_channels)

    def encode(self, hint: List[List[List[float]]]) -> List[List[List[float]]]:
        c_in = len(hint)
        h = len(hint[0])
        w = len(hint[0][0])
        out = []
        for oc in range(self.out_channels):
            layer = []
            for r in range(h):
                row = []
                for c in range(w):
                    # Normalized spatial hint aggregation
                    avg_val = sum(hint[ic][r][c] for ic in range(c_in)) * self.scale
                    row.append(avg_val)
                layer.append(row)
            out.append(layer)
        return out


class ClonedEncoderBlock:
    """
    Cloned encoder block that mirrors a locked foundation model block.
    Maintains independent trainable weights while the original block is frozen.
    """
    def __init__(self, channels: int, block_id: str):
        self.channels = channels
        self.block_id = block_id
        # Trainable weights for cloned block
        self.multiplier = 1.05

    def forward(
        self,
        x: List[List[List[float]]],
        hint_feature: Optional[List[List[List[float]]]] = None
    ) -> List[List[List[float]]]:
        c = len(x)
        h = len(x[0])
        w = len(x[0][0])
        out = []
        for ch in range(c):
            channel_map = []
            for r in range(h):
                row = []
                for col in range(w):
                    val = x[ch][r][col] * self.multiplier
                    if hint_feature is not None and ch < len(hint_feature):
                        val += hint_feature[ch][r][col]
                    row.append(val)
                channel_map.append(row)
            out.append(channel_map)
        return out


# ============================================================================
# Phase 3: ControlNet Composite Architecture & Skip Injection
# ============================================================================

class ControlNetComposite:
    """
    Full ControlNet system architecture:
    1. Base Locked Backbone F(x; Theta): Completely frozen parameters.
    2. ZeroConv1: Bridges spatial hint conditioning into the cloned encoder.
    3. Cloned Trainable Encoder F_clone(x + ZeroConv1(hint); Theta_clone).
    4. ZeroConv2: Bridges cloned features back into base model decoder skip connections:
       Output y = F_base(x) + ZeroConv2(F_clone(x + ZeroConv1(hint)))
    """
    def __init__(self, channels: int = 16):
        self.channels = channels
        self.zero_conv_in = ZeroConv2d(channels, channels)
        self.cloned_encoder = ClonedEncoderBlock(channels, block_id="clone_0")
        self.zero_conv_out = ZeroConv2d(channels, channels)

    def base_frozen_forward(self, x: List[List[List[float]]]) -> List[List[List[float]]]:
        """Represents deterministic, frozen foundation diffusion backbone."""
        c = len(x)
        h = len(x[0])
        w = len(x[0][0])
        return [[[x[ch][r][col] * 2.0 for col in range(w)] for r in range(h)] for ch in range(c)]

    def forward(
        self,
        latent_x: List[List[List[float]]],
        hint: List[List[List[float]]]
    ) -> Tuple[List[List[List[float]]], List[List[List[float]]]]:
        """
        Executes ControlNet forward pass:
        Returns (composite_output, base_output)
        At initialization, composite_output is mathematically IDENTICAL to base_output.
        """
        # 1. Base frozen pass
        base_out = self.base_frozen_forward(latent_x)

        # 2. Condition zero-convolution
        hint_modulated = self.zero_conv_in.forward(hint)

        # 3. Add to latent and pass through cloned encoder
        c, h, w = len(latent_x), len(latent_x[0]), len(latent_x[0][0])
        cloned_in = [
            [[latent_x[ch][r][col] + hint_modulated[ch][r][col] for col in range(w)] for r in range(h)]
            for ch in range(c)
        ]
        cloned_out = self.cloned_encoder.forward(cloned_in)

        # 4. Pass cloned features through output zero-convolution
        control_signal = self.zero_conv_out.forward(cloned_out)

        # 5. Composite residual addition to base decoder
        composite_out = [
            [[base_out[ch][r][col] + control_signal[ch][r][col] for col in range(w)] for r in range(h)]
            for ch in range(c)
        ]
        return composite_out, base_out


# ============================================================================
# PyTorch Reference Implementation (when torch is available)
# ============================================================================

try:
    import torch
    import torch.nn as nn

    def make_zero_conv(channels: int) -> nn.Conv2d:
        """Creates a 1x1 2D convolution with strictly zero-initialized weights and biases."""
        conv = nn.Conv2d(channels, channels, kernel_size=1, padding=0)
        nn.init.zeros_(conv.weight)
        nn.init.zeros_(conv.bias)
        return conv

    class PyTorchControlNetBlock(nn.Module):
        """Standard PyTorch ControlNet connection block."""
        def __init__(self, channels: int):
            super().__init__()
            self.zero_conv_in = make_zero_conv(channels)
            self.cloned_block = nn.Sequential(
                nn.Conv2d(channels, channels, kernel_size=3, padding=1),
                nn.SiLU(),
                nn.Conv2d(channels, channels, kernel_size=3, padding=1)
            )
            self.zero_conv_out = make_zero_conv(channels)

        def forward(self, x: torch.Tensor, hint: torch.Tensor) -> torch.Tensor:
            modulated_x = x + self.zero_conv_in(hint)
            features = self.cloned_block(modulated_x)
            return self.zero_conv_out(features)

except ImportError:
    torch = None


# ============================================================================
# Verification Suite & Self-Checking Unit Tests
# ============================================================================

class TestControlNetArchitecture(unittest.TestCase):
    def setUp(self):
        self.channels = 4
        self.height = 8
        self.width = 8
        self.zero_conv = ZeroConv2d(self.channels, self.channels)
        self.controlnet = ControlNetComposite(self.channels)

    def test_zero_convolution_initialization(self):
        """Verifies zero-convolution outputs all zeros regardless of input magnitude."""
        dummy_input = [
            [[random.uniform(-100.0, 100.0) for _ in range(self.width)] for _ in range(self.height)]
            for _ in range(self.channels)
        ]
        out = self.zero_conv.forward(dummy_input)
        for ch in range(self.channels):
            for r in range(self.height):
                for c in range(self.width):
                    self.assertEqual(out[ch][r][c], 0.0)

    def test_zero_conv_weight_update_effect(self):
        """Verifies zero-conv propagates values once weights become non-zero during training."""
        self.zero_conv.weights[0][0] = 0.5
        dummy_input = [
            [[2.0 for _ in range(self.width)] for _ in range(self.height)]
            for _ in range(self.channels)
        ]
        out = self.zero_conv.forward(dummy_input)
        # Channel 0 dot product: 0.5 * 2.0 = 1.0
        self.assertAlmostEqual(out[0][0][0], 1.0)
        # Channel 1 remains 0.0
        self.assertEqual(out[1][0][0], 0.0)

    def test_spatial_hint_encoder_projection(self):
        """Validates spatial hint dimensionality transformation."""
        hint_encoder = SpatialHintEncoder(in_channels=3, out_channels=self.channels)
        rgb_hint = [
            [[1.0 for _ in range(self.width)] for _ in range(self.height)]
            for _ in range(3)
        ]
        encoded = hint_encoder.encode(rgb_hint)
        self.assertEqual(len(encoded), self.channels)
        self.assertEqual(len(encoded[0]), self.height)
        self.assertEqual(len(encoded[0][0]), self.width)

    def test_controlnet_composite_zero_disturbance(self):
        """Validates that ControlNet causes ZERO disturbance to base model at step 0."""
        latent = [
            [[random.uniform(-1.0, 1.0) for _ in range(self.width)] for _ in range(self.height)]
            for _ in range(self.channels)
        ]
        hint = [
            [[random.uniform(0.0, 1.0) for _ in range(self.width)] for _ in range(self.height)]
            for _ in range(self.channels)
        ]
        composite_out, base_out = self.controlnet.forward(latent, hint)

        # At step 0, composite_out must equal base_out exactly
        for ch in range(self.channels):
            for r in range(self.height):
                for c in range(self.width):
                    self.assertAlmostEqual(composite_out[ch][r][c], base_out[ch][r][c], places=6)


if __name__ == "__main__":
    unittest.main(verbosity=2)

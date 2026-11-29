# Phase 1: Zero-Initialized 1x1 Convolution Layer
import torch
import torch.nn as nn

class ZeroConv2d(nn.Module):
    def __init__(self, channels: int):
        super().__init__()
        self.conv = nn.Conv2d(channels, channels, kernel_size=1, padding=0)
        nn.init.zeros_(self.conv.weight)
        nn.init.zeros_(self.conv.bias)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.conv(x)

# Phase 2: Trainable Cloned Encoder Block
class ClonedControlBlock(nn.Module):
    def __init__(self, in_ch: int, out_ch: int):
        super().__init__()
        self.block = nn.Sequential(
            nn.GroupNorm(32, in_ch),
            nn.SiLU(),
            nn.Conv2d(in_ch, out_ch, kernel_size=3, padding=1),
            nn.GroupNorm(32, out_ch),
            nn.SiLU(),
            nn.Conv2d(out_ch, out_ch, kernel_size=3, padding=1)
        )

    def forward(self, x: torch.Tensor, hint: torch.Tensor) -> torch.Tensor:
        return self.block(x + hint)

# Phase 3: Spatial Hint Extraction & Residual Skip Injection
class SpatialConditioningInjector(nn.Module):
    def __init__(self, hint_ch: int = 3, feature_ch: int = 320):
        super().__init__()
        self.hint_encoder = nn.Sequential(
            nn.Conv2d(hint_ch, 64, kernel_size=3, padding=1),
            nn.SiLU(),
            nn.Conv2d(64, feature_ch, kernel_size=3, padding=1)
        )
        self.zero_conv_in = ZeroConv2d(feature_ch)
        self.zero_conv_out = ZeroConv2d(feature_ch)

    def forward(
        self,
        base_features: torch.Tensor,
        spatial_hint: torch.Tensor,
        cloned_block: nn.Module
    ) -> torch.Tensor:
        encoded_hint = self.zero_conv_in(self.hint_encoder(spatial_hint))
        control_signal = self.zero_conv_out(cloned_block(base_features, encoded_hint))
        return base_features + control_signal

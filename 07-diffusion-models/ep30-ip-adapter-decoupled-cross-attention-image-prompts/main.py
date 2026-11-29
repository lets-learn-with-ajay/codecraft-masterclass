# Phase 1: CLIP Image Feature Projection Layer
import torch
import torch.nn as nn
import torch.nn.functional as F

class ImageProjection(nn.Module):
    def __init__(self, clip_dim: int = 1024, cross_attn_dim: int = 768, num_tokens: int = 4):
        super().__init__()
        self.num_tokens = num_tokens
        self.proj = nn.Linear(clip_dim, num_tokens * cross_attn_dim)
        self.norm = nn.LayerNorm(cross_attn_dim)

    def forward(self, image_embeds: torch.Tensor) -> torch.Tensor:
        projected = self.proj(image_embeds)
        b, _ = image_embeds.shape
        tokens = projected.view(b, self.num_tokens, -1)
        return self.norm(tokens)

# Phase 2: Decoupled Cross-Attention Module
class DecoupledCrossAttention(nn.Module):
    def __init__(self, hidden_dim: int = 768):
        super().__init__()
        # Trainable decoupled projection matrices for image tokens
        self.to_k_ip = nn.Linear(hidden_dim, hidden_dim, bias=False)
        self.to_v_ip = nn.Linear(hidden_dim, hidden_dim, bias=False)

    def forward(
        self,
        q: torch.Tensor,
        k_text: torch.Tensor,
        v_text: torch.Tensor,
        ip_tokens: torch.Tensor,
        scale: float = 1.0
    ) -> torch.Tensor:
        # Standard frozen text cross-attention
        text_out = F.scaled_dot_product_attention(q, k_text, v_text)

        # Decoupled image prompt cross-attention
        k_ip = self.to_k_ip(ip_tokens)
        v_ip = self.to_v_ip(ip_tokens)
        ip_out = F.scaled_dot_product_attention(q, k_ip, v_ip)

        return text_out + scale * ip_out

# Phase 3: Runtime Prompt & Style Blending Controller
def blend_image_and_text_features(
    text_attention: torch.Tensor,
    image_attention: torch.Tensor,
    style_fidelity: float = 0.8
) -> torch.Tensor:
    clamped_scale = max(0.0, min(1.5, style_fidelity))
    return text_attention + clamped_scale * image_attention

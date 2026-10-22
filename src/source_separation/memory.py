import gc

import torch


def clear_memory(device: str) -> None:
    """Free cached accelerator memory; a no-op for devices this machine lacks."""
    if device == "mps" and torch.backends.mps.is_available():
        torch.mps.empty_cache()
    elif device == "cuda" and torch.cuda.is_available():
        torch.cuda.empty_cache()
    gc.collect()

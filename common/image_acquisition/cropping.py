from PIL import Image

from .contracts import Crop


def crop_image(normalized: Image.Image, crop: Crop) -> Image.Image:
    """Crop without resampling or lossy encoding. Validate the crop before calling."""
    return normalized.crop(crop.box())

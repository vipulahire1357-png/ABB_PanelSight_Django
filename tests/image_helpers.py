import io

import numpy as np
from PIL import Image


def pattern(width=160, height=100):
    y, x = np.indices((height, width))
    return Image.fromarray(np.stack((x % 256, y % 256, (x + y) % 256), axis=-1).astype("uint8"))


def encode(image=None, fmt="PNG", **kwargs):
    image = image if image is not None else pattern()
    stream = io.BytesIO()
    image.save(stream, format=fmt, **kwargs)
    return stream.getvalue()

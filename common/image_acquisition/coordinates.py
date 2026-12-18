"""Half-open pixel boxes and transformations in the canonical oriented frame."""
from .contracts import Crop, Dimensions, Orientation
from .exceptions import CropError


def orientation_transform(exif, width, height):
    # Matrices map pixel edges, so translations use width/height instead of width-1/height-1.
    matrices = {
        1: ((1, 0, 0), (0, 1, 0)),
        2: ((-1, 0, width), (0, 1, 0)),
        3: ((-1, 0, width), (0, -1, height)),
        4: ((1, 0, 0), (0, -1, height)),
        5: ((0, 1, 0), (1, 0, 0)),
        6: ((0, -1, height), (1, 0, 0)),
        7: ((0, -1, height), (-1, 0, width)),
        8: ((0, 1, 0), (-1, 0, width)),
    }
    return Orientation(exif, matrices[exif])


def validate_crop(data, dimensions: Dimensions, min_side: int) -> Crop:
    if not isinstance(data, dict) or set(data) != {"x", "y", "width", "height"}:
        raise CropError("Provide x, y, width and height in image pixels.")
    if any(type(value) is not int for value in data.values()):
        raise CropError("Crop coordinates must be integer pixels.")
    crop = Crop(**data)
    if crop.x < 0 or crop.y < 0 or crop.width < min_side or crop.height < min_side:
        raise CropError(f"Crop must be at least {min_side} × {min_side} pixels.")
    if crop.x + crop.width > dimensions.width or crop.y + crop.height > dimensions.height:
        raise CropError("Crop must stay within the normalized image.")
    return crop


def box_to_crop(box, crop: Crop):
    x0, y0, x1, y1 = box
    return (x0 - crop.x, y0 - crop.y, x1 - crop.x, y1 - crop.y)


def box_to_source(box, crop: Crop):
    """Map crop-local edges to the normalized source frame."""
    x0, y0, x1, y1 = box
    return (x0 + crop.x, y0 + crop.y, x1 + crop.x, y1 + crop.y)


def compose_crops(parent: Crop, child: Crop):
    """Map a validated child crop within a parent back to normalized source pixels."""
    child = validate_crop(
        {"x": child.x, "y": child.y, "width": child.width, "height": child.height},
        Dimensions(parent.width, parent.height), 1,
    )
    return Crop(parent.x + child.x, parent.y + child.y, child.width, child.height)


def transform_box(box, orientation: Orientation):
    """Map an original pixel-edge box to the normalized frame."""
    x0, y0, x1, y1 = box
    (a, b, c), (d, e, f) = orientation.original_to_normalized
    points = [(a*x + b*y + c, d*x + e*y + f)
              for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))]
    return (min(p[0] for p in points), min(p[1] for p in points),
            max(p[0] for p in points), max(p[1] for p in points))

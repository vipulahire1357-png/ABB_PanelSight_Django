class AcquisitionError(Exception):
    status = 400
    code = "invalid_image"


class ImageLimitError(AcquisitionError):
    status = 413
    code = "image_limit"


class CropError(AcquisitionError):
    code = "invalid_crop"


class AcquisitionConflict(AcquisitionError):
    status = 409
    code = "conflict"


class AcquisitionMissing(AcquisitionError):
    status = 404
    code = "not_found"


class IntegrityFailure(AcquisitionError):
    status = 409
    code = "integrity_error"

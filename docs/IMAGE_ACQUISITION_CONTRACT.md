# Image acquisition contract

## Coordinate conventions

All crop coordinates refer to the server-normalized RGB image. The origin is the top-left pixel edge, with x increasing right and y increasing down. A crop is `{x, y, width, height}` in integer pixels. A box is `[xmin, ymin, xmax, ymax]` with exclusive right and bottom edges. A crop covers `[x, x + width) × [y, y + height)`.

`coordinates.box_to_crop` subtracts the crop origin. `box_to_source` adds it. `compose_crops` maps a nested crop to the normalized source. `transform_box` maps original encoded-image pixel edges to normalized edges using the EXIF transform. The orientation matrix is a two-row affine matrix operating on `[x, y, 1]` and covers all eight EXIF orientations. Pixel centers lie at half-integer coordinates.

The browser loads the authenticated server-normalized PNG. Its canvas may be resized for display, and pointer coordinates are scaled back to the normalized dimensions. The server independently validates the integer crop and extracts pixels without resizing.

## Version 1.0

`common.image_acquisition.contracts.AcquisitionOutput` is the frozen Python dataclass for a prepared acquisition. Its JSON representation is returned by the prepare endpoint.

| Field | Meaning |
| --- | --- |
| `acquisition_id` | Server-generated UUID |
| `schema_version` | `1.0` |
| `method` | `upload` or `camera`, supplied by the client |
| `source.source_image_id`, `source.source_sha256` | Opaque original identity and SHA-256 of the exact uploaded bytes |
| `source.normalized_image_id`, `source.normalized_sha256` | Opaque normalized PNG identity and SHA-256 |
| `source.original_dimensions`, `source.normalized_dimensions` | Width and height before and after orientation correction |
| `source.orientation` | EXIF value and `original_to_normalized` affine matrix |
| `source.source_format` | Decoded JPEG, PNG or WebP format |
| `crop`, `crop_dimensions` | Normalized-frame rectangle and resulting width and height |
| `cropped_image_id`, `cropped_sha256` | Opaque crop identity and SHA-256 of the lossless PNG |
| `quality` | Laplacian variance, mean luminance, dark and bright fractions, and sample dimensions |
| `quality_warnings` | Advisory messages for blur and exposure |
| `status`, `created_at` | `prepared` and the acquisition creation timestamp in ISO 8601 |

All hashes are lowercase hexadecimal SHA-256. The client receives authenticated relative preview URLs separately. The contract contains no filesystem paths.

Quality metrics describe the crop. Analysis uses a deterministic box-resized sample with a longest side of at most 1024 pixels. Dark and bright fractions count grayscale values at or below 30 and at or above 225 respectively. Thresholds in the environment control advisory warnings. Minimum image and crop dimensions are hard validation limits.

## Phase 3 consumption

Use `prepared_output(user, acquisition_id)` from `common.image_acquisition.services` to obtain the typed contract after ownership, purpose, expiry and crop integrity checks. Use `image_file(user, acquisition_id, "crop")` to resolve and verify the private crop internally. Pass the verified PNG and typed metadata to the Common Inspection Engine. Reject unsupported schema versions.

Temporary acquisitions expire. Before expiry, a future authorized workflow must explicitly promote or copy the verified artifact into its approved durable evidence store and retain the hash and coordinate metadata. Phase 2 provides no permanent reference or inspection records.

## HTTP lifecycle

- `POST /image-acquisitions/{setup|inspection}/upload/` accepts multipart `image` and `method` fields with CSRF protection. It returns an acquisition ID, source metadata and a private preview URL.
- `POST /image-acquisitions/{id}/prepare/` accepts JSON with a `crop` object. Repeating the same crop is idempotent. A different crop after preparation requires a new acquisition.
- `GET /image-acquisitions/{id}/{original|normalized|crop}/` checks the owner, purpose, role and expiry. The original is served as an attachment. Crop access requires preparation.

The setup purpose requires ADMIN. Inspection allows ADMIN and INSPECTOR. Cross-account and expired acquisitions return 404.

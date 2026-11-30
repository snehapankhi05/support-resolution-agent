"""Photograph signatures and limits. These checks do not touch the database."""

from app.services.damage_photographs import (
    MAX_PHOTOGRAPH_BYTES,
    MAX_PHOTOGRAPHS,
    detected_image_type,
)


def test_limits_match_the_approved_cap():
    assert MAX_PHOTOGRAPHS == 5
    assert MAX_PHOTOGRAPH_BYTES == 5 * 1024 * 1024


def test_signatures_accept_jpeg_png_and_webp_only():
    assert detected_image_type(b"\xff\xd8\xff\x00") == "image/jpeg"
    assert detected_image_type(b"\x89PNG\r\n\x1a\nrest") == "image/png"
    assert detected_image_type(b"RIFF\x00\x00\x00\x00WEBP") == "image/webp"
    assert detected_image_type(b"GIF89a") is None
    assert detected_image_type(b"<svg></svg>") is None
    assert detected_image_type(b"") is None

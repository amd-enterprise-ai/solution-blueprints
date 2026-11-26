# /// script
# requires-python = ">=3.10"
# ///
# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
"""Generate a test ID card (front + back) for testing FinTech KYC Onboarding.

The card is original artwork and carries sample data only. The back side
holds a PDF417 barcode whose payload matches the printed front-side data, so the blueprint's
cross-checks (front OCR vs barcode) pass. Supply a portrait photo of YOURSELF so the final
face-match step succeeds against your live webcam capture; without --photo a silhouette
placeholder is drawn (face detection will fail, by design, which demonstrates the negative path).

Usage:
    uv run --with-requirements tools/requirements.txt tools/create-test-id.py \
        --photo me.jpg [--first JAMIE --last SAMPLE] \
        [--dob 03/15/1990] [--sex M] [--out-dir .]

Outputs test-id-front.png and test-id-back.png in --out-dir.
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

import pdf417gen
from PIL import Image, ImageDraw, ImageFont

CARD_W, CARD_H = 1050, 660
PHOTO_BOX = (40, 170, 340, 550)  # left, top, right, bottom
ACCENT = (0, 82, 147)
INK = (24, 28, 34)
MUTED = (90, 98, 110)
NOTICE_RED = (196, 30, 58)

FONT_CANDIDATES = [
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/arial.ttf",
]


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [p for p in FONT_CANDIDATES if ("Bold" in p or "bd" in p) == bold] + FONT_CANDIDATES
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def build_payload(first: str, last: str, dob_mmddyyyy: str, sex: str) -> str:
    """Barcode payload in the field format the blueprint's parser reads. IIN 999999 is unassigned."""
    issue = datetime.now().strftime("%m%d%Y")
    expiry = datetime.now().replace(year=datetime.now().year + 5).strftime("%m%d%Y")
    return "\n".join(
        [
            "@",
            "ANSI 999999090102DL00410288ZA03290015DL",
            "DAQT1234567",
            f"DCS{last.upper()}",
            f"DAC{first.upper()}",
            "DADNONE",
            f"DBB{dob_mmddyyyy}",
            f"DBA{expiry}",
            f"DBD{issue}",
            "DBC1" if sex.upper() == "M" else "DBC2",
            "DAU5-11",
            "DAZBRN",
            "DCAC",
            "DCBNONE",
            "DCDNONE",
        ]
    )


def draw_placeholder_portrait(size: tuple[int, int]) -> Image.Image:
    """Grey silhouette used when no --photo is given. Intentionally not a detectable face."""
    img = Image.new("RGB", size, (225, 229, 234))
    d = ImageDraw.Draw(img)
    w, h = size
    d.ellipse([w * 0.3, h * 0.18, w * 0.7, h * 0.48], fill=(160, 168, 178))
    d.pieslice([w * 0.12, h * 0.52, w * 0.88, h * 1.3], 180, 360, fill=(160, 168, 178))
    return img


def fit_photo(photo: Image.Image, box_w: int, box_h: int) -> Image.Image:
    """Center-crop the photo to the photo box aspect ratio."""
    src_w, src_h = photo.size
    scale = max(box_w / src_w, box_h / src_h)
    photo = photo.resize((round(src_w * scale), round(src_h * scale)))
    left = (photo.width - box_w) // 2
    top = (photo.height - box_h) // 2
    return photo.crop((left, top, left + box_w, top + box_h))


def render_front(first: str, last: str, dob: str, sex: str, photo_path: Path | None) -> Image.Image:
    card = Image.new("RGB", (CARD_W, CARD_H), (244, 247, 250))
    d = ImageDraw.Draw(card)

    # Header band
    d.rectangle([0, 0, CARD_W, 110], fill=ACCENT)
    d.text((40, 30), "TEST ID FRONT", font=load_font(44, bold=True), fill=(255, 255, 255))

    # Photo
    box_w, box_h = PHOTO_BOX[2] - PHOTO_BOX[0], PHOTO_BOX[3] - PHOTO_BOX[1]
    if photo_path:
        portrait = fit_photo(Image.open(photo_path).convert("RGB"), box_w, box_h)
    else:
        portrait = draw_placeholder_portrait((box_w, box_h))
    card.paste(portrait, PHOTO_BOX[:2])
    d.rectangle(PHOTO_BOX, outline=ACCENT, width=3)

    # Fields: labels the blueprint's OCR prompt knows (LN, FN, DOB, SEX)
    label_font, value_font = load_font(22, bold=True), load_font(34, bold=True)
    small_value = load_font(28, bold=True)
    x_label, x_value = 390, 500
    rows = [
        ("ID NO", "T1234567", 160),
        ("LN", last.upper(), 250),
        ("FN", first.upper(), 340),
        ("DOB", dob, 430),
    ]
    for label, value, y in rows:
        d.text((x_label, y + 8), label, font=label_font, fill=MUTED)
        d.text((x_value, y), value, font=value_font, fill=INK)

    for label, value, x in [("SEX", sex.upper(), 390), ("EYES", "BRN", 560), ("HGT", "5'-11\"", 730)]:
        d.text((x, 523), label, font=label_font, fill=MUTED)
        d.text((x + 70, 515), value, font=small_value, fill=INK)

    d.text((40, 590), "FOR SOFTWARE TESTING ONLY", font=load_font(22, bold=True), fill=NOTICE_RED)
    return card


def render_back(payload: str) -> Image.Image:
    card = Image.new("RGB", (CARD_W, CARD_H), (248, 249, 251))
    d = ImageDraw.Draw(card)
    d.rectangle([0, 0, CARD_W, 70], fill=ACCENT)
    d.text((40, 18), "TEST ID BACK", font=load_font(26, bold=True), fill=(255, 255, 255))

    codes = pdf417gen.encode(payload, columns=12, security_level=5)
    barcode = pdf417gen.render_image(codes, scale=4, ratio=3, padding=0)
    scale = min((CARD_W - 120) / barcode.width, 300 / barcode.height)
    barcode = barcode.resize((round(barcode.width * scale), round(barcode.height * scale)), Image.NEAREST)
    card.paste(barcode, ((CARD_W - barcode.width) // 2, 140))

    d.text((40, 590), "FOR SOFTWARE TESTING ONLY", font=load_font(22, bold=True), fill=NOTICE_RED)
    return card


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--photo", type=Path, default=None, help="portrait photo of YOURSELF (jpg/png)")
    parser.add_argument("--first", default="JAMIE", help="first name (default: JAMIE)")
    parser.add_argument("--last", default="SAMPLE", help="last name (default: SAMPLE)")
    parser.add_argument("--dob", default="03/15/1990", help="date of birth, MM/DD/YYYY (default: 03/15/1990)")
    parser.add_argument("--sex", default="M", choices=["M", "F", "m", "f"], help="sex, M or F (default: M)")
    parser.add_argument("--out-dir", type=Path, default=Path("."), help="output directory (default: .)")
    args = parser.parse_args()

    dob_compact = ""
    try:
        dob_compact = datetime.strptime(args.dob, "%m/%d/%Y").strftime("%m%d%Y")
    except ValueError:
        parser.error(f"--dob must be MM/DD/YYYY, got {args.dob!r}")
    if args.photo and not args.photo.is_file():
        parser.error(f"--photo not found: {args.photo}")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    front = render_front(args.first, args.last, args.dob, args.sex, args.photo)
    back = render_back(build_payload(args.first, args.last, dob_compact, args.sex))

    front_path, back_path = args.out_dir / "test-id-front.png", args.out_dir / "test-id-back.png"
    front.save(front_path)
    back.save(back_path)
    print(f"Wrote {front_path} and {back_path}")
    if not args.photo:
        print("Note: no --photo given; the placeholder silhouette will NOT pass face detection (by design).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

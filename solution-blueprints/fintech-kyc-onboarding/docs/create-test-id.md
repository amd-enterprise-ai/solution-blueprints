<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Creating a Test ID

The onboarding flow needs a two-sided ID document: a **front side with your face** and a **back
side with a PDF417 barcode** whose data matches the front. Because the final step compares the
face on the document with your live webcam capture, the document must contain a photo of your face.

This blueprint therefore ships a small generator that creates a test ID card from a portrait
photo of yourself, in one command.

> **Important:**
> The generated card carries sample data only.
> It is intended **for testing this service only**. Do not use it for any other purpose or in
> production environments.

---

## Quick start

1. Take (or pick) a well-lit, front-facing portrait photo of yourself, e.g. `me.jpg`.
2. Clone the [Solution Blueprints repository](https://github.com/amd-enterprise-ai/solution-blueprints)
   and change into this blueprint's directory:

   ```bash
   git clone https://github.com/amd-enterprise-ai/solution-blueprints.git
   cd solution-blueprints/solution-blueprints/fintech-kyc-onboarding
   ```

3. Run the generator (requires [uv](https://docs.astral.sh/uv/)):

   ```bash
   uv run --with-requirements tools/requirements.txt tools/create-test-id.py --photo /path/to/me.jpg
   ```

   This writes `test-id-front.png` and `test-id-back.png` to the current directory.
4. In the onboarding UI, complete the liveness check with your webcam, then upload
   `test-id-front.png` as the front side and `test-id-back.png` as the back side.


Optional overrides (all data is sample data by default):

```bash
uv run --with-requirements tools/requirements.txt tools/create-test-id.py --photo /path/to/me.jpg \
  --first JAMIE --last SAMPLE --dob 03/15/1990 --sex M --out-dir /tmp
```

## What the generated card looks like

These reference images were generated without `--photo`, so the photo box holds a placeholder
silhouette:

![Test ID front side](img/test-id-front.png)

![Test ID back side](img/test-id-back.png)


## How it works

- The **front side** is rendered with field labels the blueprint's OCR understands
  (`LN`, `FN`, `DOB`, `SEX`), and your photo is placed in the photo box as input to
  so face detection (YuNet) and embedding (SFace).
- The **back side** carries a PDF417 barcode (generated locally with `pdf417gen` — no data is
  sent externally) whose payload matches the front-side data in the field format
  the blueprint's barcode parser reads.
- Dates are printed and parsed in **MM/DD/YYYY** format.

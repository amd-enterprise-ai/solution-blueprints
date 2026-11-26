// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

export interface PendingImage {
  dataUri: string;
  name: string;
}

export const MAX_IMAGE_BYTES = 10 * 1024 * 1024;

export function readImageFile(file: File): Promise<PendingImage> {
  return new Promise((resolve, reject) => {
    if (!file.type.startsWith("image/")) {
      reject(new Error("That file isn't an image."));
      return;
    }
    if (file.size > MAX_IMAGE_BYTES) {
      reject(new Error("That image is too large (max 10 MB)."));
      return;
    }
    const reader = new FileReader();
    reader.onload = () => resolve({ dataUri: String(reader.result), name: file.name });
    reader.onerror = () => reject(new Error("Couldn't read that image."));
    reader.readAsDataURL(file);
  });
}

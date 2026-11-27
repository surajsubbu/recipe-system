/** A full-width horizontal strip to black out, as fractions of the image height (0 = top, 1 = bottom). */
export interface CoverBand {
  top: number;
  bottom: number;
}

/** Extra margin added above and below each band so a shaky finger can't leave a line of text peeking out. */
const COVER_MARGIN = 0.004;

/**
 * Paint solid black over the given bands and return a new JPEG. The covered pixels are destroyed
 * on the phone, before anything is uploaded, so nothing underneath can be recovered from the file.
 * With no bands the file is returned untouched. Throws when the browser can't process the image,
 * and the caller must then NOT send the original.
 */
export async function coverBands(file: File, bands: CoverBand[], quality = 0.9): Promise<File> {
  if (bands.length === 0) return file;
  const bitmap = await createImageBitmap(file);
  try {
    const { width, height } = bitmap;
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("Canvas is not available");
    ctx.drawImage(bitmap, 0, 0);
    ctx.fillStyle = "#000000";
    const clamp = (n: number) => Math.min(1, Math.max(0, n));
    for (const band of bands) {
      const top = Math.floor(clamp(Math.min(band.top, band.bottom) - COVER_MARGIN) * height);
      const bottom = Math.ceil(clamp(Math.max(band.top, band.bottom) + COVER_MARGIN) * height);
      ctx.fillRect(0, top, width, bottom - top);
    }
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
    if (!blob) throw new Error("Could not encode the image");
    return new File([blob], "receipt.jpg", { type: "image/jpeg" });
  } finally {
    bitmap.close();
  }
}

/**
 * Shrink a phone photo before it is uploaded: longest side `maxSide` px, JPEG.
 *
 * A 12-megapixel camera shot is ~4 MB; the receipt reader needs far less, and a
 * smaller upload is faster on mobile data. Re-encoding through a canvas also
 * applies the camera's rotation and drops EXIF metadata, including GPS position.
 * Throws when the browser can't decode the file (e.g. HEIC outside Safari).
 */
export async function downscaleImage(file: File, maxSide = 1800, quality = 0.85): Promise<File> {
  const bitmap = await createImageBitmap(file);
  try {
    const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
    const width = Math.max(1, Math.round(bitmap.width * scale));
    const height = Math.max(1, Math.round(bitmap.height * scale));

    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("Canvas is not available");
    ctx.fillStyle = "#ffffff"; // JPEG has no transparency (screenshots of receipts are often PNG)
    ctx.fillRect(0, 0, width, height);
    ctx.drawImage(bitmap, 0, 0, width, height);

    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
    if (!blob) throw new Error("Could not encode the image");
    return new File([blob], "receipt.jpg", { type: "image/jpeg" });
  } finally {
    bitmap.close();
  }
}

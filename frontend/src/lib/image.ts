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

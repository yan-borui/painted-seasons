// Chromium honors JPEG orientation during decode. PNG and WebP can carry the
// same TIFF tag even when their decoder ignores it. Neutralize that tag in a
// temporary Blob so our canvas applies it exactly once in either browser.
const view = async (file, start, end) => new DataView(await file.slice(start, end).arrayBuffer());
const fourCC = (data, offset) => String.fromCharCode(...new Uint8Array(data.buffer, offset, 4));

async function findOrientation(file, start, end) {
  const header = await view(file, start, Math.min(end, start + 14));
  if (header.byteLength < 8) return null;
  const prefix = fourCC(header, 0) === "Exif" && header.getUint16(4) === 0 ? 6 : 0;
  if (header.byteLength < prefix + 8) return null;
  const order = header.getUint16(prefix);
  const little = order === 0x4949;
  if ((!little && order !== 0x4d4d) || header.getUint16(prefix + 2, little) !== 42) return null;
  const directory = start + prefix + header.getUint32(prefix + 4, little);
  if (directory + 2 > end) return null;
  const count = (await view(file, directory, directory + 2)).getUint16(0, little);
  const entriesStart = directory + 2, entriesEnd = entriesStart + count * 12;
  if (entriesEnd > end) return null;
  const entries = await view(file, entriesStart, entriesEnd);
  for (let i = 0; i < entries.byteLength; i += 12) {
    if (entries.getUint16(i, little) !== 0x0112 || entries.getUint16(i + 2, little) !== 3
        || entries.getUint32(i + 4, little) !== 1) continue;
    const value = entries.getUint16(i + 8, little);
    if (value >= 2 && value <= 8) return { value, offset: entriesStart + i + 8, little };
  }
  return null;
}

export async function sourceForDecode(file) {
  const head = await view(file, 0, 12);
  const native = { blob: file, orientation: 1 };
  if (head.byteLength >= 3 && head.getUint16(0) === 0xffd8 && head.getUint8(2) === 0xff) return native;
  const png = head.byteLength >= 8 && head.getUint32(0) === 0x89504e47 && head.getUint32(4) === 0x0d0a1a0a;
  const webp = head.byteLength === 12 && fourCC(head, 0) === "RIFF" && fourCC(head, 8) === "WEBP";
  if (!png && !webp) throw new Error("请选择 JPG、PNG 或 WebP 图片。");

  for (let offset = png ? 8 : 12; offset + 8 <= file.size;) {
    const chunk = await view(file, offset, offset + 8);
    const length = chunk.getUint32(png ? 0 : 4, webp);
    const kind = fourCC(chunk, png ? 4 : 0);
    const end = offset + 8 + length;
    const next = end + (png ? 4 : length % 2);
    if (next > file.size || kind === "IEND") break;
    if (kind === (png ? "eXIf" : "EXIF")) {
      const tag = await findOrientation(file, offset + 8, end);
      if (!tag) return native;
      // PNG checksums cover whole chunks. Drop the optional metadata chunk.
      // In RIFF a two-byte replacement keeps chunk sizes and padding intact.
      const parts = png ? [file.slice(0, offset), file.slice(next)] : [
        file.slice(0, tag.offset), new Uint8Array(tag.little ? [1, 0] : [0, 1]), file.slice(tag.offset + 2),
      ];
      return { blob: new Blob(parts, { type: png ? "image/png" : "image/webp" }), orientation: tag.value };
    }
    offset = next;
  }
  return native;
}

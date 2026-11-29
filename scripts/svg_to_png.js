#!/usr/bin/env node
import sharp from 'sharp';
const [,, input, output, rawWidth] = process.argv;
if (!input || !output) {
  console.error('usage: svg_to_png.js input.svg output.png [targetWidth]');
  process.exit(2);
}
const requestedWidth = Number.parseInt(rawWidth || '2400', 10);
const baseWidth = Number.isFinite(requestedWidth) && requestedWidth > 0 ? requestedWidth : 2400;
const SAFE_DIM_SUM = 9600;

(async () => {
  const meta = await sharp(input, { density: 300 }).metadata();
  let width = baseWidth;
  if (meta.width > 0 && meta.height > 0) {
    const ratio = meta.height / meta.width;
    if (width * (1 + ratio) > SAFE_DIM_SUM) {
      width = Math.max(200, Math.floor(SAFE_DIM_SUM / (1 + ratio)));
    }
  }
  await sharp(input, { density: 300 })
    .resize({ width, withoutEnlargement: false })
    .png({ quality: 95, compressionLevel: 6, adaptiveFiltering: true, palette: true })
    .sharpen(1.2, 1.0, 2.0)
    .toFile(output);
})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });

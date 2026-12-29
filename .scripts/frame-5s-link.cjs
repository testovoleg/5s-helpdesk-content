// Оформление обезличенного экрана 5S LINK в согласованной рамке 338×735.
const path = require('node:path');
const sharp = require('sharp');

async function render(input, output, templates) {
  if (!input || !output || !templates) {
    throw new Error('Укажите исходный PNG, выходной PNG и папку «Шаблон рамки».');
  }
  const masks = ['Black', 'White'].map(color => path.join(templates, `sample-frame-${color}.png`));
  if ([input, ...masks].some(file => path.resolve(file) === path.resolve(output))) {
    throw new Error('Сохраните результат отдельно от исходника и масок.');
  }
  const shot = sharp(input);
  const { format, width, height } = await shot.metadata();
  if (format !== 'png') throw new Error('Нужен обезличенный исходник в PNG.');
  // Оба формата целиком помещаются между скруглениями и вырезом маски.
  const native = width === 360 && height === 800;
  if (!native && (width !== 1163 || height !== 2560)) {
    throw new Error('Поддерживаются исходники 360×800 и 1163×2560.');
  }
  const { data: screen, info } = await shot.resize(350, 770, { fit: 'inside' })
    .ensureAlpha().raw().toBuffer({ resolveWithObject: true });
  const { width: screenWidth, height: screenHeight } = info;
  const left = 23 + Math.floor((350 - screenWidth) / 2);
  const top = 50 + Math.floor((770 - screenHeight) / 2);
  const [black, white] = await Promise.all(masks.map(async file => {
    const { data, info } = await sharp(file).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
    if (info.width !== 400 || info.height !== 870 || info.channels !== 4) {
      throw new Error(`Нужна маска RGBA 400×870: ${file}`);
    }
    return data;
  }));
  // Разница между белой и чёрной подложками задаёт, сколько экрана видно под рамкой.
  const canvas = Buffer.from(black);
  for (let y = 0; y < 870; y++) {
    const sy = Math.min(screenHeight - 1, Math.max(0, y - top));
    for (let x = 0; x < 400; x++) {
      // Над и под экраном продолжаем фон угла, чтобы не растягивать значки.
      const sx = y < top || y >= top + screenHeight ? 0 : Math.min(screenWidth - 1, Math.max(0, x - left));
      const src = (sy * screenWidth + sx) * 4;
      const dst = (y * 400 + x) * 4;
      for (let c = 0; c < 3; c++) {
        const visibility = white[dst + c] - black[dst + c];
        if (visibility !== 255 && x >= left && x < left + screenWidth && y >= top && y < top + screenHeight) {
          throw new Error('Рамка перекрывает часть снимка. Проверьте маски телефона.');
        }
        const blend = visibility * screen[src + c];
        // У нативной сборки целочисленное деление C#, у сборки Telegram — округление JS.
        canvas[dst + c] += native ? Math.trunc((blend + 127) / 255) : Math.round(blend / 255);
      }
    }
  }
  const frame = await sharp(canvas, { raw: { width: 400, height: 870, channels: 4 } }).png().toBuffer();
  const scaled = kernel => sharp(frame).resize(338, 735, { fit: 'fill', kernel });
  const [soft, detailed] = await Promise.all([
    scaled('lanczos2').raw().toBuffer(),
    scaled('lanczos3').sharpen({ sigma: 0.58, m1: 0.4, m2: 1.25, x1: 2, y2: 8, y3: 8 }).raw().toBuffer(),
  ]);
  for (let i = 0; i < soft.length; i++) soft[i] = Math.round((3 * soft[i] + detailed[i]) / 4);
  await sharp(soft, { raw: { width: 338, height: 735, channels: 4 } }).withDensity(72).png().toFile(output);
}

render(...process.argv.slice(2)).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});

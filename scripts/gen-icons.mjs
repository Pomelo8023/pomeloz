// 生成 PWA 图标（纯 Node，不依赖任何图形库）
// 用极简像素数学画：品牌绿圆角方块 + 白色 "P"
import { deflateSync } from 'zlib'
import { mkdirSync, writeFileSync } from 'fs'
import { dirname, join } from 'path'

const OUT = join(process.cwd(), 'public', 'icons')

const CRC_TABLE = (() => {
  const t = new Int32Array(256)
  for (let n = 0; n < 256; n++) {
    let c = n
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
    t[n] = c
  }
  return t
})()

function crc32(buf) {
  let c = -1
  for (let i = 0; i < buf.length; i++) c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8)
  return (c ^ -1) >>> 0
}

function chunk(type, data) {
  const len = Buffer.alloc(4)
  len.writeUInt32BE(data.length)
  const body = Buffer.concat([Buffer.from(type, 'ascii'), data])
  const crc = Buffer.alloc(4)
  crc.writeUInt32BE(crc32(body))
  return Buffer.concat([len, body, crc])
}

function encodePNG(width, height, rgba) {
  const raw = Buffer.alloc((width * 4 + 1) * height)
  for (let y = 0; y < height; y++) {
    raw[y * (width * 4 + 1)] = 0
    rgba.copy(raw, y * (width * 4 + 1) + 1, y * width * 4, (y + 1) * width * 4)
  }
  const ihdr = Buffer.alloc(13)
  ihdr.writeUInt32BE(width, 0)
  ihdr.writeUInt32BE(height, 4)
  ihdr[8] = 8
  ihdr[9] = 6
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk('IHDR', ihdr),
    chunk('IDAT', deflateSync(raw, { level: 9 })),
    chunk('IEND', Buffer.alloc(0)),
  ])
}

const inRoundRect = (x, y, x0, y0, x1, y1, r) => {
  if (x < x0 || x > x1 || y < y0 || y > y1) return false
  const cx = Math.min(Math.max(x, x0 + r), x1 - r)
  const cy = Math.min(Math.max(y, y0 + r), y1 - r)
  return (x - cx) ** 2 + (y - cy) ** 2 <= r * r
}

function drawIcon(size, scale = 1) {
  const S = Math.round(size)
  const buf = Buffer.alloc(S * S * 4)
  const r = S * 0.22
  const cx = S / 2
  const cy = S / 2
  // "P" 的几何参数（以 S 为单位，scale<1 时主体缩小，给 maskable 留安全区）
  const ph = S * 0.52 * scale       // 高度
  const pw = S * 0.098 * scale      // 竖笔宽度
  const px = cx - S * 0.17 * scale  // 竖笔左边
  const py = cy - ph / 2
  const bowlR = ph * 0.272
  const bowlCy = py + ph * 0.285
  const bowlCx = px + pw + bowlR * 0.78
  const holeR = bowlR * 0.44

  for (let y = 0; y < S; y++) {
    for (let x = 0; x < S; x++) {
      const px_ = x + 0.5
      const py_ = y + 0.5
      const i = (y * S + x) * 4
      // 背景：绿色渐变 + 圆角
      if (!inRoundRect(px_, py_, 0, 0, S, S, r)) {
        buf[i + 3] = 0
        continue
      }
      const t = y / S
      buf[i] = Math.round(122 + (154 - 122) * t)
      buf[i + 1] = Math.round(158 + (196 - 158) * t)
      buf[i + 2] = Math.round(46 + (74 - 46) * t)
      buf[i + 3] = 255
      // 白色 P
      const stem = px_ >= px && px_ <= px + pw && py_ >= py && py_ <= py + ph
      const dist = (px_ - bowlCx) ** 2 + (py_ - bowlCy) ** 2
      const bowl = dist <= bowlR * bowlR && dist >= holeR * holeR && px_ >= px + pw * 0.5
      if (stem || bowl) {
        buf[i] = 255
        buf[i + 1] = 255
        buf[i + 2] = 255
      }
    }
  }
  return encodePNG(S, S, buf)
}

mkdirSync(OUT, { recursive: true })
for (const [name, size, scale] of [
  ['icon-192.png', 192, 1],
  ['icon-512.png', 512, 1],
  ['icon-512-maskable.png', 512, 0.72],
]) {
  const png = drawIcon(size, scale)
  writeFileSync(join(OUT, name), png)
  console.log(name, (png.length / 1024).toFixed(1) + 'KB')
}

import { formatPrice } from './format.ts'

const cases: Array<[number, string]> = [
  [1999, '¥19.99'],
  [2000, '¥20.00'],
  [5, '¥0.05'],
]

for (const [cents, want] of cases) {
  const got = formatPrice(cents)
  if (got !== want) {
    console.error(`formatPrice(${cents}) = ${got}，期望 ${want}`)
    process.exit(1)
  }
}
console.log('ok')

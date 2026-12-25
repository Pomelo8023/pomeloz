/** 金额格式化：分 → "¥19.99"。 */
export function formatPrice(cents: number): string {
  return `¥${cents / 100}`
}

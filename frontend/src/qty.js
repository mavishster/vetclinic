// Количество в единицах учёта → то же упаковками: 437 мл → «21 упак. 8 амп. 1 мл».
// Тот же расчёт, что catalog.services._qty_parts на сервере (страница «Остатки»).
// units — единицы товара: [{ ratio, unit_name }]; пусто — крупной тары нет.

const num = (v) => {
  const r = Math.round(v * 1000) / 1000
  return String(r).replace('.', ',')
}
const kind = (name) => name.split(' ')[0].replace(/\.+$/, '').toLowerCase()

export function packsText(qty, units) {
  const seen = new Set()
  const ratios = (units || [])
    .map((u) => [Number(u.ratio), u.unit_name || u.name || ''])
    .filter(([r, n]) => r > 0 && n && !seen.has(`${r}|${n}`) && seen.add(`${r}|${n}`))
    .sort((a, b) => a[0] - b[0])
  if (new Set(ratios.map(([r]) => r)).size < 2) return ''
  const [pieceRatio, piece] = ratios[0]
  const levels = [ratios[ratios.length - 1]]
  for (const [ratio, name] of ratios.slice(1, -1).reverse()) {
    const inner = levels[levels.length - 1][0]
    const kinds = new Set([...levels.map(([, n]) => kind(n)), kind(piece)])
    const fits = Math.abs(inner / ratio - Math.round(inner / ratio)) < 1e-9
    if (!/^\d/.test(name) && !kinds.has(kind(name)) && ratio < inner && fits) levels.push([ratio, name])
  }
  let rest = Math.abs(Number(qty) || 0)
  const parts = []
  for (const [ratio, name] of levels) {
    let whole = Math.floor(rest / ratio + 1e-9)
    let left = rest - whole * ratio
    if (left / pieceRatio > ratio / pieceRatio - 0.02) { whole += 1; left = 0 }
    if (whole) parts.push(`${whole} ${name}`)
    rest = left
  }
  if (!parts.length) return ''
  let pieces = rest / pieceRatio
  if (Math.abs(pieces - Math.round(pieces)) < 0.02) pieces = Math.round(pieces)
  if (pieces) parts.push(`${num(pieces)} ${piece}`)
  return `${Number(qty) < 0 ? '-' : ''}${parts.join(' ')}`
}

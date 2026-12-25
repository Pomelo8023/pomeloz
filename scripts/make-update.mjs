#!/usr/bin/env node
/**
 * 生成可验证的升级包 + 已签名 manifest.json。
 *
 * 产出：
 *   <out>/PomeloZ_<version>.zip   升级包（backend.exe + dist/**）
 *   <out>/manifest.json           升级清单，含 sha256 与 RSA-SHA256 签名
 *
 * 用法：
 *   node scripts/make-update.mjs [--backend 路径] [--dist 路径] [--out 目录]
 *                                [--notes "更新说明"] [--url 包地址] [--key 私钥路径]
 *
 * url 可写相对文件名（默认 PomeloZ_<version>.zip），也可写完整 HTTPS 地址。
 * 签名私钥默认读 POMELOZ_UPDATE_SIGNING_KEY 或 ~/.pomeloz/updater_signing_key.pem。
 */
import { execFileSync, spawnSync } from 'node:child_process'
import crypto from 'node:crypto'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const isWin = process.platform === 'win32'
const py = isWin ? path.join(root, '.venv', 'Scripts', 'python.exe') : path.join(root, '.venv', 'bin', 'python')

function arg(name, fallback = '') {
  const i = process.argv.indexOf(`--${name}`)
  return i >= 0 && process.argv[i + 1] ? process.argv[i + 1] : fallback
}

const pkg = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'))
const version = pkg.version
const initPy = fs.readFileSync(path.join(root, 'backend', '__init__.py'), 'utf8')
const m = initPy.match(/^__version__\s*=\s*"([^"]+)"/m)
if (!m) throw new Error('backend/__init__.py 里没找到 __version__')
if (m[1] !== version) {
  throw new Error(`版本不一致：package.json=${version}，backend/__init__.py=${m[1]}；先跑 npm run version:sync`)
}

const backend = path.resolve(arg('backend', path.join(root, 'src-tauri', 'resources', 'backend.exe')))
const dist = path.resolve(arg('dist', path.join(root, 'dist')))
const outDir = path.resolve(arg('out', path.join(root, 'release')))
const notes = arg('notes', `PomeloZ v${version}`)
const ref = arg('url', `PomeloZ_${version}.zip`)
const defaultKey = path.join(os.homedir(), '.pomeloz', 'updater_signing_key.pem')
const keyPath = path.resolve(arg('key', process.env.POMELOZ_UPDATE_SIGNING_KEY || defaultKey))

if (!fs.existsSync(backend)) throw new Error(`找不到后端程序：${backend}`)
if (!fs.existsSync(path.join(dist, 'index.html'))) throw new Error(`找不到前端产物：${dist}\\index.html`)
if (!fs.existsSync(keyPath)) throw new Error(`找不到签名私钥：${keyPath}`)

const zipPath = path.join(outDir, `PomeloZ_${version}.zip`)
const manifestPath = path.join(outDir, 'manifest.json')
fs.mkdirSync(outDir, { recursive: true })
if (fs.existsSync(zipPath)) fs.unlinkSync(zipPath)

const zipScript = [
  'import os, sys, zipfile',
  'exe, dist, out = sys.argv[1:4]',
  'with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:',
  '    z.write(exe, "backend.exe")',
  '    for base, dirs, files in os.walk(dist):',
  '        dirs.sort(); files.sort()',
  '        for f in files:',
  '            full = os.path.join(base, f)',
  '            rel = os.path.relpath(full, dist).replace(os.sep, "/")',
  '            z.write(full, "dist/" + rel)',
].join('\n')
execFileSync(py, ['-c', zipScript, backend, dist, zipPath], { stdio: 'inherit' })

const sha256 = crypto.createHash('sha256').update(fs.readFileSync(zipPath)).digest('hex')

function canonical(value) {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`
  if (value && typeof value === 'object') {
    return `{${Object.keys(value).sort().map((k) => `${JSON.stringify(k)}:${canonical(value[k])}`).join(',')}}`
  }
  return JSON.stringify(value)
}

const manifest = {
  version,
  notes,
  url: ref,
  sha256,
  signature_algorithm: 'rsa-sha256',
}
const payload = Buffer.from(canonical(manifest), 'utf8')
const privateKey = fs.readFileSync(keyPath, 'utf8')
manifest.signature = crypto.sign('sha256', payload, privateKey).toString('base64')
fs.writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + '\n', 'utf8')
console.log(`升级包：${zipPath}  ${(fs.statSync(zipPath).size / 1024 / 1024).toFixed(1)}MB`)
console.log(`清单：${manifestPath}  sha256=${sha256}`)

// 用后端同一套验签逻辑复核（仅当使用内置公钥对应的默认私钥时要求必须通过）
const verify = spawnSync(
  py,
  ['-c', 'import json,sys; from backend import updater; ok=updater.verify_manifest_signature(json.load(open(sys.argv[1],encoding="utf-8"))); print("verify:", ok); sys.exit(0 if ok else 1)', manifestPath],
  { cwd: root, encoding: 'utf8' },
)
if (verify.stdout) process.stdout.write(verify.stdout)
if (verify.status !== 0) {
  if (path.resolve(keyPath) === path.resolve(defaultKey)) {
    throw new Error(`清单自检失败（退出码 ${verify.status}），请检查私钥与内置公钥是否配对：${verify.stderr || ''}`)
  }
  console.warn('提示：使用非默认私钥签名，内置公钥验签未通过（仅测试密钥时属正常）。')
}
console.log('升级清单已签名（RSA-SHA256）。')
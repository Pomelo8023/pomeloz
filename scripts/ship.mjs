#!/usr/bin/env node
/**
 * 一键出包：统一版本号 → 构建前端 → 打后端 exe → 打安装包。
 * 用法：npm run ship
 *
 * 注意：这不是"验证"，装完还得跑一次安装包才算数（历史上就因为没装过，
 * "找不到 backend.exe" 的 bug 一直藏着）。
 */
import { execSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const isWin = process.platform === 'win32'
const py = isWin ? path.join(root, '.venv', 'Scripts', 'python.exe') : path.join(root, '.venv', 'bin', 'python')

function run(cmd) {
  console.log(`\n$ ${cmd}`)
  execSync(cmd, { cwd: root, stdio: 'inherit' })
}

function mb(p) {
  return `${(fs.statSync(p).size / 1024 / 1024).toFixed(1)}MB`
}

const t0 = Date.now()

run('node scripts/sync-version.mjs')
run('npm run build')

const tmpDist = path.join(os.tmpdir(), `pz_dist_${Date.now()}`)
const tmpBuild = path.join(os.tmpdir(), `pz_build_${Date.now()}`)
run(
  `"${py}" -m PyInstaller backend.spec --noconfirm --distpath "${tmpDist}" --workpath "${tmpBuild}"`,
)

const builtExe = path.join(tmpDist, 'backend.exe')
const targetExe = path.join(root, 'src-tauri', 'resources', 'backend.exe')
if (!fs.existsSync(builtExe)) throw new Error('PyInstaller 没产出 backend.exe')
fs.copyFileSync(builtExe, targetExe)
console.log(`backend.exe -> ${mb(targetExe)}`)

run('npm run tauri:build -- --bundles nsis')

const version = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8')).version
const setup = path.join(root, 'src-tauri', 'target', 'release', 'bundle', 'nsis', `PomeloZ_${version}_x64-setup.exe`)
if (!fs.existsSync(setup)) throw new Error(`没找到安装包：${setup}`)
console.log(`\n安装包：${setup}  ${mb(setup)}`)
// 同步生成应用内升级用的签名升级包与 manifest（release/），可直接放到 HTTPS 升级源
run('node scripts/make-update.mjs --notes "PomeloZ v' + version + '"')
console.log(`耗时 ${((Date.now() - t0) / 60000).toFixed(1)} 分钟`)
console.log('下一步：装一遍（/S 静默），确认能启动、能连上 WS。')

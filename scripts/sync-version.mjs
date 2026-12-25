#!/usr/bin/env node
/**
 * 版本号只有一个来源：package.json。
 * 跑一下就把 tauri.conf.json 和 Cargo.toml 的版本对齐，别再手改三处。
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const pkg = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'))
const version = pkg.version

// tauri.conf.json
const confPath = path.join(root, 'src-tauri', 'tauri.conf.json')
const conf = JSON.parse(fs.readFileSync(confPath, 'utf8'))
if (conf.version !== version) {
  conf.version = version
  fs.writeFileSync(confPath, JSON.stringify(conf, null, 2) + '\n', 'utf8')
  console.log(`tauri.conf.json -> ${version}`)
}

// Cargo.toml（只改 [package] 里第一处 version）
const cargoPath = path.join(root, 'src-tauri', 'Cargo.toml')
let cargo = fs.readFileSync(cargoPath, 'utf8')
const next = cargo.replace(/^version\s*=\s*"[^"]+"/m, `version = "${version}"`)
if (next !== cargo) {
  fs.writeFileSync(cargoPath, next, 'utf8')
  console.log(`Cargo.toml -> ${version}`)
}

// backend/__init__.py（后端 exe 与 /api/system/version 的版本来源）
const initPath = path.join(root, 'backend', '__init__.py')
let initPy = fs.readFileSync(initPath, 'utf8')
const nextInit = initPy.replace(/^__version__\s*=\s*"[^"]+"/m, `__version__ = "${version}"`)
if (nextInit !== initPy) {
  fs.writeFileSync(initPath, nextInit, 'utf8')
  console.log(`backend/__init__.py -> ${version}`)
}

console.log(`版本号统一为 ${version}`)

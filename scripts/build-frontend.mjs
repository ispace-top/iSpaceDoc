#!/usr/bin/env node
/**
 * iSpaceDoc 前端资源构建脚本（esbuild）
 *
 * 对项目自研 JS/CSS 做安全压缩（保留顶层全局名称，不改变脚本执行语义与加载顺序）、
 * 写入内容哈希文件名并生成 manifest.json 供 Django built_static 模板标签读取。
 *
 * 用法: npm run build:frontend
 */
import { transform } from 'esbuild';
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const STATIC_DIR = path.join(ROOT, 'frontend', 'static');
const DIST_DIR = path.join(STATIC_DIR, 'dist');

const ENTRIES = [
  'js/theme/theme-manager.js',
  'js/theme/core.js',
  'js/theme/components.js',
  'js/theme/spa-nav.js',
  'js/theme/notification.js',
  'js/theme/author-card.js',
  'js/theme/doc-settings.js',
  'js/theme/table-resize.js',
  'js/theme/code-formatter.js',
  'js/attachment-preview.js',
  'js/icon-picker.js',
  'js/inline-comments.js',
  'js/sidebar-tree.js',
  'js/recent-views.js',
  'css/theme/reset.css',
  'css/theme/tokens.css',
  'css/theme/themes/light.css',
  'css/theme/themes/dark.css',
  'css/theme/layout.css',
  'css/theme/components.css',
  'css/theme/utilities.css',
  'css/theme/redesign.css',
  'css/theme/vditor-fixes.css',
  'css/md-themes/default.css',
  'css/md-themes/github.css',
  'css/md-themes/minimal.css',
];

function rewriteCssUrls(css, relPath) {
  const relDir = path.posix.dirname(relPath);
  return css.replace(/url\(\s*(['"]?)([^)'"]+)\1\s*\)/g, (match, quote, raw) => {
    const value = raw.trim();
    if (/^(data:|https?:|ftp:|#|\/)/i.test(value)) return match;
    const m = value.match(/^([^?#]+)(.*)$/);
    const clean = m ? m[1] : value;
    const suffix = m ? m[2] : '';
    const abs = path.posix.normalize(path.posix.join(relDir, clean));
    return `url(${quote}/static/${abs}${suffix}${quote})`;
  });
}

async function buildEntry(relPath) {
  const sourcePath = path.join(STATIC_DIR, relPath);
  if (!fs.existsSync(sourcePath)) {
    throw new Error(`Frontend entry not found: ${relPath}`);
  }
  let source = fs.readFileSync(sourcePath, 'utf8');
  const ext = path.extname(relPath).toLowerCase();
  let output;
  if (ext === '.js') {
    const result = await transform(source, {
      loader: 'js',
      target: ['es2018'],
      minifyWhitespace: true,
      minifySyntax: true,
      minifyIdentifiers: false, // 保留顶层全局变量/函数名，兼容现有内联脚本调用
      legalComments: 'none',
      charset: 'utf8',
    });
    output = result.code;
  } else if (ext === '.css') {
    source = rewriteCssUrls(source, relPath);
    const result = await transform(source, {
      loader: 'css',
      minify: true,
      legalComments: 'none',
      charset: 'utf8',
    });
    output = result.code;
  } else {
    return null;
  }
  const hash = createHash('sha256').update(output).digest('hex').slice(0, 10);
  const parsed = path.posix.parse(relPath);
  const outRel = path.posix.join('dist', parsed.dir, `${parsed.name}.${hash}${parsed.ext}`);
  const outPath = path.join(STATIC_DIR, outRel);
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, output);
  return outRel;
}

async function main() {
  fs.rmSync(DIST_DIR, { recursive: true, force: true });
  fs.mkdirSync(DIST_DIR, { recursive: true });
  const manifest = {};
  for (const entry of ENTRIES) {
    const outRel = await buildEntry(entry);
    if (outRel) manifest[entry] = outRel;
  }
  const manifestPath = path.join(DIST_DIR, 'manifest.json');
  fs.writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + '\n');
  console.log(`Built ${Object.keys(manifest).length} frontend assets -> ${path.relative(ROOT, manifestPath)}`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});

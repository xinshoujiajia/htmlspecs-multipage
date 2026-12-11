#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""htmlspecs.com 单页版 → 多页版 + EPUB 自动构建。

用法:
    python3 build.py                 # 抓官网, 有更新才构建
    python3 build.py --force         # 忽略版本检查, 强制构建
    python3 build.py --local a.html  # 用本地文件代替抓取（调试用）
    python3 build.py --out dist      # 输出目录, 默认 dist

版本判断: 页面里含 WHATWG 快照链接
    https://html.spec.whatwg.org/commit-snapshots/<40位sha>/
取这个 sha 与 .snapshot 比对, 未变则直接退出(退出码 0), 用于 CI 里跳过无意义的构建。
"""
import argparse, hashlib, os, re, shutil, sys, urllib.request, zipfile
from lxml import html as LH, etree

URL = 'https://htmlspecs.com/'
UA = {'User-Agent': 'Mozilla/5.0 (compatible; spec-multipage-bot)'}
SKIP = {'table-of-contents', 'contents'}

CSS = """body{font-family:serif;line-height:1.7;margin:0 auto;max-width:52em;padding:0 4%}
h1{font-size:1.6em}h2{font-size:1.3em;margin-top:1.4em}h3{font-size:1.1em;margin-top:1.2em}
p{margin:.7em 0}b,strong{font-weight:700}
code,kbd,samp{font-family:monospace;font-size:.86em}
pre{font-family:monospace;font-size:.78em;line-height:1.45;white-space:pre-wrap;word-wrap:break-word;
background:#f5f5f5;border-left:3px solid #cfcfcf;padding:.6em .8em;margin:.9em 0;overflow-x:auto}
dl{margin:.8em 0}dt{font-weight:700;margin-top:.6em}dd{margin:.2em 0 .6em 1.5em}
ul,ol{margin:.7em 0;padding-left:1.6em}li{margin:.3em 0}
table{border-collapse:collapse;font-size:.84em;margin:.9em 0}
td,th{border:1px solid #c8c8c8;padding:.25em .5em;vertical-align:top}th{background:#f0f0f0}
img{max-width:100%;height:auto}dfn{font-style:normal;font-weight:700}
a{color:#0a58a8;text-decoration:none}a:hover{text-decoration:underline}
.pager{display:flex;justify-content:space-between;gap:1em;margin:2.5em 0 3em;padding-top:1em;
border-top:1px solid #ddd;font-size:.9em}
.pager a{flex:1}.pager .next{text-align:right}
.toc{columns:2;column-gap:2em;list-style:none;padding:0}
.toc li{margin:.35em 0;break-inside:avoid}
.t-p{color:#777}.t-f{color:#a31515}.t-s{color:#b03060}.t-e{color:#6a3d9a}
.t-o{color:#777}.t-c{color:#3a7d3a}.t-k{color:#0033aa}.t-n{color:#a0522d}.t-v{color:#8b4513}
@media(max-width:34em){.toc{columns:1}}
"""


def fetch(src):
    if src:
        with open(src, 'rb') as f:
            return f.read()
    req = urllib.request.Request(URL, headers=UA)
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def snapshot_id(raw):
    """返回 (上游快照 sha 或 None, 整页 md5)。md5 用于判断内容是否真的变了。"""
    m = re.search(rb'commit-snapshots/([0-9a-f]{40})', raw)
    return (m.group(1).decode() if m else None), hashlib.md5(raw).hexdigest()


def download_images(doc, outdir):
    """把所有 <img> 下载到 outdir/images, 返回 {原始src: 文件名}。"""
    os.makedirs(outdir, exist_ok=True)
    mapping = {}
    for im in doc.xpath('//img'):
        src = im.get('src') or ''
        if not src or src.startswith('data:'):
            continue
        url = src if src.startswith('http') else 'https://html.spec.whatwg.org/' + src.lstrip('/')
        ext = os.path.splitext(url.split('?')[0])[1].lower()
        if ext not in ('.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp'):
            ext = '.png'
        name = hashlib.md5(url.encode()).hexdigest()[:12] + ext
        dst = os.path.join(outdir, name)
        if not os.path.exists(dst):
            for attempt in range(3):
                try:
                    req = urllib.request.Request(url, headers=UA)
                    with urllib.request.urlopen(req, timeout=60) as r, open(dst, 'wb') as f:
                        f.write(r.read())
                    break
                except Exception as e:
                    if attempt == 2:
                        print('  图片失败:', url, e)
                        dst = None
        if os.path.exists(dst):
            mapping[src] = name
    return mapping


def clean(doc):
    for xp in ('//script', '//link', '//meta', '//style', '//header', '//nav', '//footer'):
        for el in doc.xpath(xp):
            el.getparent().remove(el)
    for el in doc.iter():
        if isinstance(el.tag, str) and el.tag == 'c-':
            cls = [k for k in el.attrib if k != 'class']
            el.tag = 'span'
            el.attrib.clear()
            if cls:
                el.set('class', 't-' + cls[0])
    for el in doc.xpath('//a[contains(@class,"self-link")]|//a[contains(@class,"button")]'):
        el.getparent().remove(el)


def split(doc, limit=250_000):
    """按 h2 切章, 超长再按 h3 切; 返回 [(id, 标题, [节点])]。"""
    body = doc.body
    chapters, cur = [], None
    for el in list(body):
        if el.tag == 'h2':
            cid = el.get('id') or ''
            if cid in SKIP:
                cur = None
                continue
            cur = (cid, [el])
            chapters.append(cur)
        elif cur is not None:
            cur[1].append(el)
    out = []
    for cid, els in chapters:
        title = ''.join(els[0].itertext()).strip()
        parts, part, size = [], [els[0]], len(''.join(els[0].itertext()))
        for e in els[1:]:
            if e.tag == 'h3' and size > limit:
                parts.append(part)
                part, size = [], 0
            part.append(e)
            size += len(''.join(e.itertext()))
        parts.append(part)
        for i, p in enumerate(parts):
            if len(parts) == 1:
                out.append((cid, title, p))
            else:
                out.append((cid if i == 0 else '%s-%d' % (cid, i + 1),
                            '%s（%s）' % (title, '一二三四五六七八九十'[i] if i < 10 else i + 1), p))
    return out


def build_pages(chapters, outdir, imgmap=None):
    idmap = {}
    for cid, _t, els in chapters:
        for e in els:
            if e.get('id'):
                idmap.setdefault(e.get('id'), cid + '.html')

    os.makedirs(outdir, exist_ok=True)
    for cid, _t, els in chapters:
        fn = cid + '.html'
        for e in els:
            for a in e.iter('a'):
                h = a.get('href')
                if not h:
                    continue
                frag = None
                if h.startswith('#'):
                    frag = h[1:]
                elif 'html.spec.whatwg.org' in h and '#' in h:
                    frag = h.split('#', 1)[1]
                if frag is None:
                    continue
                tgt = idmap.get(frag)
                if tgt:
                    a.set('href', ('#' if tgt == fn else tgt + '#') + frag)
                else:
                    del a.attrib['href']

    for i, (cid, title, els) in enumerate(chapters):
        fn = cid + '.html'
        prev = chapters[i - 1] if i else None
        nxt = chapters[i + 1] if i + 1 < len(chapters) else None
        pager = ['<div class="pager">']
        pager.append('<a class="prev" href="%s">← %s</a>' % (prev[0] + '.html', prev[1]) if prev else '<span></span>')
        pager.append('<a class="next" href="%s">%s →</a>' % (nxt[0] + '.html', nxt[1]) if nxt else '<span></span>')
        pager.append('</div>')
        html = ['<!DOCTYPE html>\n<html lang="zh-CN"><head><meta charset="utf-8">',
                '<meta name="viewport" content="width=device-width,initial-scale=1">',
                '<title>%s</title><link rel="stylesheet" href="style.css">' % title,
                '</head><body>', '<p style="font-size:.85em"><a href="index.html">目录</a></p>']
        for im in [x for e in els for x in e.iter('img')]:
            n = (imgmap or {}).get(im.get('src'))
            if n:
                im.set('src', '../images/' + n)
        html += [etree.tostring(e, method='html', encoding='unicode') for e in els]
        html.append(''.join(pager))
        html.append('</body></html>')
        with open(os.path.join(outdir, fn), 'w', encoding='utf-8') as f:
            f.write('\n'.join(html))

    toc = ['<!DOCTYPE html>\n<html lang="zh-CN"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           '<title>HTML 标准 目录</title><link rel="stylesheet" href="style.css"></head><body>',
           '<h1>HTML 标准</h1><p>简体中文 · 多页版</p><ul class="toc">']
    for cid, title, _ in chapters:
        toc.append('<li><a href="%s.html">%s</a></li>' % (cid, title))
    toc.append('</ul></body></html>')
    with open(os.path.join(outdir, 'index.html'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(toc))
    with open(os.path.join(outdir, 'style.css'), 'w', encoding='utf-8') as f:
        f.write(CSS)


def build_epub(chapters, path, imgmap=None, imgdir=None):
    work = path + '.d'
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(os.path.join(work, 'images'))
    head = ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:xlink="http://www.w3.org/1999/xlink"'
            ' xml:lang="zh-CN" lang="zh-CN"><head><meta charset="utf-8"/><title>%s</title>'
            '<link rel="stylesheet" type="text/css" href="s.css"/></head><body>')
    man, spine, nav, pts, imgitems = [], [], [], [], []
    if imgmap and imgdir and os.path.isdir(imgdir):
        for name in sorted(os.listdir(imgdir)):
            shutil.copy(os.path.join(imgdir, name), os.path.join(work, 'images', name))
            mt = {'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg',
                  'gif': 'image/gif', 'svg': 'image/svg+xml', 'webp': 'image/webp'}.get(
                      name.rsplit('.', 1)[-1].lower(), 'image/png')
            imgitems.append('<item id="i_%s" href="images/%s" media-type="%s"/>'
                            % (name.replace('.', '_'), name, mt))
    for i, (cid, title, els) in enumerate(chapters, 1):
        if imgmap:
            for im in [x for e in els for x in e.iter('img')]:
                n = imgmap.get(im.get('src'))
                if n:
                    im.set('src', 'images/' + n)
        body = ''.join(etree.tostring(e, method='xml', encoding='unicode') for e in els)
        with open(os.path.join(work, cid + '.xhtml'), 'w', encoding='utf-8') as f:
            f.write((head % title) + body + '</body></html>')
        man.append('<item id="c%d" href="%s.xhtml" media-type="application/xhtml+xml"/>' % (i, cid))
        spine.append('<itemref idref="c%d"/>' % i)
        nav.append('<li><a href="%s.xhtml">%s</a></li>' % (cid, title))
        pts.append('<navPoint id="n%d" playOrder="%d"><navLabel><text>%s</text></navLabel>'
                   '<content src="%s.xhtml"/></navPoint>' % (i, i, title, cid))
    with open(os.path.join(work, 's.css'), 'w', encoding='utf-8') as f:
        f.write(CSS)
    navdoc = ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
              '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"'
              ' xml:lang="zh-CN" lang="zh-CN"><head><meta charset="utf-8"/><title>目录</title>'
              '<link rel="stylesheet" type="text/css" href="s.css"/></head><body>'
              '<nav epub:type="toc" id="toc"><h1>目录</h1><ol>' + ''.join(nav) + '</ol></nav>'
              '</body></html>')
    with open(os.path.join(work, 'nav.xhtml'), 'w', encoding='utf-8') as f:
        f.write(navdoc)
    with open(os.path.join(work, 'toc.ncx'), 'w', encoding='utf-8') as f:
        f.write('<?xml version="1.0" encoding="utf-8"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"'
                ' version="2005-1"><head><meta name="dtb:uid" content="htmlspecs-zh"/></head>'
                '<docTitle><text>HTML 标准</text></docTitle><navMap>' + ''.join(pts) + '</navMap></ncx>')
    opf = ('<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf"'
           ' version="3.0" unique-identifier="uid" xml:lang="zh-CN"><metadata'
           ' xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="uid">htmlspecs-zh</dc:identifier>'
           '<dc:title>HTML 标准（中文版）</dc:title><dc:language>zh-CN</dc:language>'
           '<dc:source>https://htmlspecs.com/</dc:source>'
           '<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta></metadata><manifest>'
           '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
           '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
           '<item id="css" href="s.css" media-type="text/css"/>' + ''.join(man) + ''.join(imgitems) +
           '</manifest><spine toc="ncx">' + ''.join(spine) + '</spine></package>')
    with open(os.path.join(work, 'content.opf'), 'w', encoding='utf-8') as f:
        f.write(opf)
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('mimetype', 'application/epub+zip', zipfile.ZIP_STORED)
        z.writestr('META-INF/container.xml',
                   '<?xml version="1.0" encoding="utf-8"?><container version="1.0"'
                   ' xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                   '</rootfiles></container>', zipfile.ZIP_DEFLATED)
        for root, _, files in os.walk(work):
            for f in files:
                p = os.path.join(root, f)
                z.write(p, 'OEBPS/' + os.path.relpath(p, work).replace(os.sep, '/'), zipfile.ZIP_DEFLATED)
    shutil.rmtree(work, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--local')
    ap.add_argument('--out', default='dist')
    ap.add_argument('--force', action='store_true')
    a = ap.parse_args()

    raw = fetch(a.local)
    sha, digest = snapshot_id(raw)
    print('上游快照:', sha or '(未识别)')
    print('内容指纹:', digest)

    stamp = os.path.join(a.out, '.snapshot')
    if not a.force and os.path.exists(stamp) and open(stamp).read().strip() == digest:
        print('上游未变化，跳过构建')
        os.makedirs(a.out, exist_ok=True)
        open(os.path.join(a.out, '.skip'), 'w').close()
        return 0

    doc = LH.fromstring(raw)
    clean(doc)
    chapters = split(doc)
    print('章节:', len(chapters))

    imgdir = os.path.join(a.out, 'images')
    shutil.rmtree(imgdir, ignore_errors=True)
    imgmap = download_images(doc, imgdir)
    print('图片:', len(imgmap))

    pages = os.path.join(a.out, 'multipage')
    shutil.rmtree(pages, ignore_errors=True)
    build_pages(chapters, pages, imgmap)
    build_epub(chapters, os.path.join(a.out, 'HTML标准中文版.epub'), imgmap, imgdir)
    os.makedirs(a.out, exist_ok=True)
    with open(stamp, 'w') as f:
        f.write(digest + '\n')
    skip = os.path.join(a.out, '.skip')
    if os.path.exists(skip):
        os.remove(skip)
    with open(os.path.join(a.out, 'index.html'), 'w', encoding='utf-8') as f:
        f.write('<!DOCTYPE html><meta charset="utf-8"><meta http-equiv="refresh" '
                'content="0;url=multipage/index.html"><a href="multipage/index.html">HTML 标准</a>')
    print('输出:', a.out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
#（注：内容由AI生成）
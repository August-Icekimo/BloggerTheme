"""Local draft images and read-only reconciliation with Blogger media."""
import base64
import os
import re
import tempfile
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit


class Images(HTMLParser):
    def __init__(self, content):
        super().__init__()
        self.by_alt = defaultdict(list)
        self.feed(content)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == 'img':
            a = dict(attrs)
            self.by_alt[a.get('alt', '').strip()].append(a.get('data-src') or a.get('src', ''))


def local(src):
    return not urlsplit(src).scheme and not src.startswith(('//', '#'))


def local_images(content):
    result = {}
    for alt, urls in Images(content).by_alt.items():
        if any(local(u) for u in urls):
            if not alt or len(urls) != 1:
                raise ValueError('每張本機圖片需要唯一、非空白的替代文字。')
            result[alt] = urls[0]
    return result


def data_uri(folder, src):
    root = folder.resolve()
    path = (root / unquote(urlsplit(src).path)).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f'圖片必須位於文章目錄或其子目錄內：{src}')
    data = path.read_bytes()
    for signature, mime in [(b'\xff\xd8\xff', 'jpeg'), (b'\x89PNG\r\n\x1a\n', 'png'),
                            (b'GIF87a', 'gif'), (b'GIF89a', 'gif')]:
        if data.startswith(signature):
            return f'data:image/{mime};base64,' + base64.b64encode(data).decode('ascii')
    raise ValueError(f'僅支援 JPEG、PNG、GIF：{src}')


# Match the destination only. Re-render with markers to distinguish actual
# Markdown images from identical text inside code, comments or frontmatter.
DEST = re.compile(r'!\[[^\]\n]*\]\(\s*(?:<([^>\n]+)>|([^\s()]+))(?=\s|\))')


def reconcile(source, rendered, remote, render):
    targets = local_images(rendered)
    if not targets:
        return source, 0
    hosted = Images(remote).by_alt
    matches = list(DEST.finditer(source))
    # Keep the closing angle bracket paired for angle-delimited paths.
    marked = source
    spans = {}
    for m in reversed(matches):
        start, end = m.span(1 if m[1] else 2)
        marker = f'blogger-marker-{start}'
        spans[marker] = start, end
        marked = marked[:start] + marker + marked[end:]
    locations = Images(render(marked)).by_alt
    edits = []
    for alt, src in targets.items():
        urls = hosted.get(alt, [])
        if len(urls) != 1 or not re.fullmatch(
                r'https://blogger\.googleusercontent\.com/[^\s<>"()]+', urls[0]):
            raise ValueError(f'尚未轉換或無法唯一配對「{alt}」。請在 Blogger 預覽、儲存後再同步。')
        markers = locations.get(alt, [])
        if len(markers) != 1 or markers[0] not in spans:
            raise ValueError(f'找不到可安全替換的行內圖片「{alt}」。')
        start, end = spans[markers[0]]
        if source[start:end] != src:
            raise ValueError(f'圖片路徑與原稿不一致「{alt}」。')
        edits.append((start, end, urls[0]))
    for start, end, url in sorted(edits, reverse=True):
        source = source[:start] + url + source[end:]
    checked = Images(render(source)).by_alt
    if any(checked.get(alt) != hosted[alt] for alt in targets):
        raise ValueError('回填驗證失敗，未修改檔案。')
    return source, len(edits)


def record_id(source, post_id):
    header, body = source.split('---', 2)[1:]
    newline = '\r\n' if '\r\n' in header else '\n'
    line = f'post_id: "{post_id}"'
    header, count = re.subn(r'(?m)^post_id:[ \t]*(?:null|~|""|\x27\x27)?[ \t]*(?=#|\r?$)',
                            lambda m: line + (' ' if header[m.end():].startswith('#') else ''),
                            header, count=1)
    if not count:
        if re.search(r'(?m)^post_id:', header):
            raise ValueError('請清空 post_id 欄位。')
        header += line + newline
    return '---' + header + '---' + body


def save(path, original, updated):
    if original == updated:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(updated.encode())
    try:
        temp.chmod(path.stat().st_mode & 0o777)
        if path.read_bytes() != original.encode():
            raise ValueError('本機稿件已有變動，未覆寫。')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)

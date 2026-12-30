import os
import re
import yaml
import markdown
import argparse
import pickle
from dotenv import load_dotenv
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
import html
from pathlib import Path

if __package__:
    from . import blogger_images as images
else:
    import blogger_images as images

# Define paths relative to the project root
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(BASE_DIR, '.env')
TOKEN_PATH = os.path.join(BASE_DIR, 'token.pickle')

# Load environment variables
load_dotenv(ENV_PATH)

CLIENT_ID = os.getenv("CLIENT_ID")
CLIENT_SECRET = os.getenv("CLIENT_SECRET")
BLOG_ID = os.getenv("BLOG_ID")
SCOPES = ['https://www.googleapis.com/auth/blogger']
TRANSPARENT_BASE64 = "data:image/png;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw=="

def get_credentials():
    creds = None
    if os.path.exists(TOKEN_PATH):
        with open(TOKEN_PATH, 'rb') as token:
            creds = pickle.load(token)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            client_config = {
                "installed": {
                    "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET,
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth", "token_uri": "https://oauth2.googleapis.com/token",
                }
            }
            flow = InstalledAppFlow.from_client_config(client_config, SCOPES)
            creds = flow.run_local_server(port=0)
        with open(TOKEN_PATH, 'wb') as token:
            pickle.dump(creds, token)
    return creds

def replace_sms_tokens(content):
    # PRE-PROCESS: Hide code blocks to avoid expanding tokens inside them
    placeholders = {}
    def hide_code(m):
        p = f"CODEBLOCKPLACEHOLDER_{len(placeholders)}_"
        placeholders[p] = m.group(0)
        return p
    
    # 1. Protect fenced code blocks
    content = re.sub(r'```.*?```', hide_code, content, flags=re.DOTALL)
    # 2. Protect inline code
    content = re.sub(r'`.*?`', hide_code, content)

    # 3. Check for unclosed wrapper tokens before replacement
    fold_start_pattern = re.compile(r'\{\{sms-fold-start:\s*(.*?)\s*\}\}')
    fold_starts = len(fold_start_pattern.findall(content))
    fold_ends = content.count('{{sms-fold-end}}')
    if fold_starts > fold_ends:
        print(f"Warning: {fold_starts - fold_ends} unclosed {{sms-fold-start}} detected.")

    thread_starts = content.count('{{sms-thread-start}}')
    thread_ends = content.count('{{sms-thread-end}}')
    if thread_starts > thread_ends:
        print(f"Warning: {thread_starts - thread_ends} unclosed {{sms-thread-start}} detected.")

    # 4. Replace fold tokens
    content = fold_start_pattern.sub(lambda m: f'<details class="sms-fold"><summary>{html.escape(m.group(1).strip() or "展開對話")}</summary>', content)
    content = content.replace('{{sms-fold-end}}', '</details>')

    # 5. Replace thread tokens
    content = content.replace('{{sms-thread-start}}', '<div class="sms-thread">')
    content = content.replace('{{sms-thread-end}}', '</div>')

    # 6. Replace bubble tokens
    bubble_pattern = re.compile(r'\{\{sms-(left|right):\s*(.*?)\s*\}\}')
    def bubble_repl(m):
        side = m.group(1)
        inner = m.group(2)
        if not inner.strip():
            print(f"Warning: Empty message in {{sms-{side}}} token. Skipping.")
            return ""
        
        # Split by '|' for optional parameters
        parts = inner.split('|')
        message = parts[0].strip()
        params = {}
        for p in parts[1:]:
            if '=' in p:
                k, v = p.split('=', 1)
                params[k.strip().lower()] = v.strip()
        
        name = params.get('name')
        time = params.get('time')
        
        # Convert message markdown to HTML (will be wrapped in <p>)
        msg_html = markdown.markdown(message, extensions=['fenced_code', 'tables'])
        
        res = f'<div class="sms sms-{side}">'
        if name:
            res += f'<span class="sms-name">{html.escape(name)}</span>'
        res += f'<div class="sms-bubble">{msg_html}</div>'
        if time:
            res += f'<span class="sms-time">{html.escape(time)}</span>'
        res += '</div>'
        return res

    content = bubble_pattern.sub(bubble_repl, content)

    # 7. Restore code blocks
    for p, original in placeholders.items():
        content = content.replace(p, original)
        
    return content

def parse_markdown(filepath):
    path = Path(filepath)
    return render_markdown(path.read_text(encoding='utf-8'))


def render_markdown(content, embed_folder=None):
    content = content.replace('\r\n', '\n')
    # Extract YAML frontmatter
    frontmatter = {}
    if content.startswith('---'):
        parts = content.split('---', 2)
        if len(parts) >= 3:
            frontmatter = yaml.safe_load(parts[1])
            content = parts[2]

    # PRE-PROCESS: Mermaid blocks -> <div class="mermaid">...</div>
    mermaid_pattern = re.compile(r'```mermaid\n(.*?)\n```', re.DOTALL)
    content = mermaid_pattern.sub(r'<div class="mermaid">\n\1\n</div>', content)

    # PRE-PROCESS: YouTube {{youtube: ID}}
    yt_pattern = re.compile(r'\{\{youtube:\s*([a-zA-Z0-9_-]{11})\}\}')
    def yt_repl(m):
        vid = m.group(1)
        return f'<div class="youtubelazy" data-embed="{vid}"><figure><img alt="YouTube Video" class="lazy" data-src="https://i.ytimg.com/vi/{vid}/sddefault.jpg" src="{TRANSPARENT_BASE64}"></figure></div>'
    content = yt_pattern.sub(yt_repl, content)

    # PRE-PROCESS: SMS Bubbles
    content = replace_sms_tokens(content)

    # Convert to HTML
    # nl2br: 一行一個意思、不加標點的文體 每個換行都強制轉成 <br>
    html_out = markdown.markdown(content, extensions=['fenced_code', 'tables', 'nl2br'])

    # Blogger's editor must see the actual data URI in src for local images.
    if embed_folder:
        images.local_images(html_out)

    def image_tag(match):
        alt, src, title = match.groups()
        title = title or ''
        url = html.unescape(src)
        if images.local(url):
            if not embed_folder:
                return match[0]
            data = images.data_uri(embed_folder, url)
            return f'<img alt="{alt}" src="{data}"{title} style="max-width:100%;height:auto" />'
        if url.startswith('data:'):
            return match[0]
        return f'<img alt="{alt}" class="lazy" data-src="{src}" src="{TRANSPARENT_BASE64}"{title} />'

    html_out = re.sub(r'<img\s+alt="([^"]*)"\s+src="([^"]+)"( title="[^"]*")?\s*/?>',
                      image_tag, html_out)
    return frontmatter, html_out


def posts_api():
    return build('blogger', 'v3', credentials=get_credentials()).posts()


def push_to_blogger(frontmatter, html, *, draft_only=False):
    posts = posts_api()
    post_body = {
        "title": frontmatter.get('title', 'Untitled Request'),
        "content": html,
        "labels": frontmatter.get('labels', [])
    }
    
    post_id = frontmatter.get('post_id')
    is_draft = not frontmatter.get('published', False)

    if post_id:
        if draft_only:
            status = posts.get(blogId=BLOG_ID, postId=str(post_id), view='ADMIN',
                               fields='status').execute()['status']
            if status != 'DRAFT':
                raise ValueError('內嵌圖片只適用於草稿，已停止更新。')
        print(f"Updating existing post {post_id}...")
        request = posts.update(blogId=BLOG_ID, postId=str(post_id), body=post_body)
    else:
        print("Creating a new post...")
        request = posts.insert(blogId=BLOG_ID, body=post_body, isDraft=is_draft)

    response = request.execute()
    
    print("\n=== Success ===")
    print(f"Post Title: {response.get('title')}")
    print(f"Post URL: {response.get('url', 'Draft -> No URL yet')}")
    if not post_id:
        print(f"NEW POST ID: {response.get('id')}")
    return str(response['id'])


def run(path, *, sync_images=False, embed_images=False):
    path = path.resolve()
    source = path.read_bytes().decode()
    fm, content = render_markdown(source)
    post_id = fm.get('post_id')
    if sync_images:
        if not post_id:
            raise ValueError('同步需要 post_id。')
        if not images.local_images(content):
            print('沒有待同步的本機圖片。')
            return
        remote = posts_api().get(blogId=BLOG_ID, postId=str(post_id), view='ADMIN',
                                 fields='title,status,content').execute()
        if remote['title'] != fm.get('title'):
            raise ValueError('標題不一致，請檢查 post_id。')
        updated, count = images.reconcile(source, content, remote['content'],
                                          lambda text: render_markdown(text)[1])
        images.save(path, source, updated)
        print(f"已回填 {count} 張圖片，線上文章保持 {remote['status']}。")
        return

    if embed_images:
        if not fm.get('title') or fm.get('published', False) is not False:
            raise ValueError('請確認標題並設定 published: false。')
        if not post_id:
            images.record_id(source, '0')  # Check the header before creating a draft.
        fm, content = render_markdown(source, path.parent)
    if images.local_images(content):
        raise ValueError('發現本機圖片。請用 --embed-images 建立草稿，或 --sync-images 同步網址。')
    result = push_to_blogger(fm, content, draft_only=embed_images)
    if embed_images:
        if not post_id:
            images.save(path, source, images.record_id(source, result))
        print(f'https://www.blogger.com/blog/post/edit/{BLOG_ID}/{result}')
        print('請在 Blogger 預覽並儲存後，使用 --sync-images 回填圖片網址。')
    elif not post_id:
        print(f'請回填 post_id: "{result}"')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="Blogger Tech Blog Toolchain")
    parser.add_argument('markdown_file', type=Path, help="Path to the markdown file")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--embed-images', action='store_true', help='將本機圖片嵌入 Blogger 草稿')
    mode.add_argument('--sync-images', action='store_true', help='唯讀查詢 Blogger，回填本機圖片網址')
    args = parser.parse_args()
    try:
        run(args.markdown_file, sync_images=args.sync_images, embed_images=args.embed_images)
    except Exception as e:
        parser.exit(1, f'Error: {e}\n')

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from publishBot import blogger_toolchain as bot

HEADER = '---\ntitle: Prague\npublished: false\npost_id: "42"\n---\n'
PHOTO = '![照片](pic.jpg)'
BASE = 'https://blogger.googleusercontent.com/img/b/test/s1600/'
REMOTE = f'<img alt="照片" src="{BASE}cup.jpg">'


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'post.md'
        self.path.write_text(HEADER + PHOTO)
        patcher = patch.object(bot, 'posts_api')
        self.posts = patcher.start().return_value
        self.addCleanup(patcher.stop)
        self.remote(REMOTE)

    def remote(self, body):
        self.posts.get.return_value.execute.return_value = dict(
            title='Prague', status='LIVE', content=body)

    def test_sync_only_changes_destinations_and_is_idempotent(self):
        code = f'\n\n`{PHOTO}`\n\n~~~\n{PHOTO}\n~~~'
        external = '\n\n![外部](https://example.org/image.jpg)'
        source = HEADER + PHOTO + '\n\n![海報](p.png "title")' + code + external
        self.path.write_bytes(source.replace('\n', '\r\n').encode())
        self.remote(f'<img src="{BASE}poster.jpg" alt="海報">' + REMOTE)
        bot.run(self.path, sync_images=True)
        bot.run(self.path, sync_images=True)
        expected = source.replace('pic.jpg', BASE + 'cup.jpg', 1).replace('p.png', BASE + 'poster.jpg')
        self.assertEqual(self.path.read_bytes(), expected.replace('\n', '\r\n').encode())
        self.posts.get.assert_called_once()
        self.posts.update.assert_not_called()
        self.posts.insert.assert_not_called()

    def test_incomplete_or_ambiguous_keeps_original(self):
        source = HEADER + PHOTO + '\n\n![海報](p.png)'
        self.path.write_text(source)
        for extra in ('', '<img alt="海報" src="data:image/png;base64,AA==">',
                      f'<img alt="海報" src="{BASE}1">' * 2,
                      '<img alt="海報" src="https://example.org/1">'):
            self.remote(REMOTE + extra)
            with self.assertRaises(ValueError):
                bot.run(self.path, sync_images=True)
            self.assertEqual(source, self.path.read_text())

    def test_new_draft(self):
        self.path.write_text(HEADER.replace('"42"', ' # new') + PHOTO)
        self.path.with_name('pic.jpg').write_bytes(b'\xff\xd8\xff')
        self.posts.insert.return_value.execute.return_value = dict(id='123')
        bot.run(self.path, embed_images=True)
        params = self.posts.insert.call_args.kwargs
        self.assertTrue(params['isDraft'])
        self.assertIn('src="data:image/jpeg;base64,/9j/"', params['body']['content'])
        self.assertIn('post_id: "123" # new', self.path.read_text())
        self.assertIn(PHOTO, self.path.read_text())

    def test_live_and_default_guard(self):
        self.path.with_name('pic.jpg').write_bytes(b'\xff\xd8\xff')
        with self.assertRaises(ValueError):
            bot.run(self.path)
        with self.assertRaisesRegex(ValueError, '草稿'):
            bot.run(self.path, embed_images=True)
        self.posts.update.assert_not_called()

    def test_no_local_file_disclosure(self):
        for target in ('../post.md', 'post.md'):
            with self.assertRaises((ValueError, FileNotFoundError)):
                bot.images.data_uri(self.path.parent, target)

    def test_remote_lazy_loading_and_sms(self):
        _, body = bot.render_markdown(HEADER + '![x](https://example.org/a.jpg)\n\n{{sms-left: hello}}')
        self.assertIn('data-src="https://example.org/a.jpg"', body)
        self.assertIn('sms-bubble', body)

import ast, unittest
from unittest.mock import Mock
from types import SimpleNamespace as NS
from pathlib import Path
import json
root=Path(__file__).resolve().parents[1]/'maintenance'
class DialogTests(unittest.TestCase):
    def test_finish_then_update_again(self):
        for text in [(root/'design3/panels/base_panel.py').read_text(encoding='utf8'),
                     'class Panel:\n'+'\n'.join(json.loads((root/'recovery/progress_ui.json').read_bytes()).values())]:
            methods={n.name:n for n in ast.walk(ast.parse(text)) if isinstance(n,ast.FunctionDef)}
            scope={'GLib':Mock()}
            def run(name,*args):
                exec(compile(ast.Module([methods[name]],[]),'dialog','exec'),scope)
                return scope[name](panel,*args)
            panel=Mock()
            panel.labels={'update_details':Mock(),'update_log_scroll':Mock()}
            scroll=panel.labels['update_log_scroll']
            scroll.get_vadjustment.return_value=None
            run('scroll_update_details')
            adj=Mock()
            adj.get_lower.return_value=0
            adj.get_upper.return_value=100
            adj.get_page_size.return_value=25
            scroll.get_vadjustment.return_value=adj
            run('scroll_update_details')
            adj.set_value.assert_called_once_with(75)
            for _ in range(2):
                panel.update_dialog=dialog=Mock()
                panel.close_update_timer=99
                run('release_update_dialog',Mock())
                self.assertIs(panel.update_dialog,dialog)
                run('release_update_dialog',dialog)
                self.assertIsNone(panel.update_dialog)
                self.assertIsNone(panel.close_update_timer)
            self.assertIn('dialog.connect("destroy", self.release_update_dialog)',text)

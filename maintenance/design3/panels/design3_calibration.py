from pathlib import Path
from gi.repository import Gtk
from panels.design3_hub import Panel as Hub
from panels.xy_model import TITLE

class Panel(Hub):
    def __init__(self,screen,title=None):
        super().__init__(screen,title,extra='calibration')
        if not (Path.home()/".local/share/lugoware/m5p-xy-v1").is_file():
            return
        box=self.content.get_children()[0]
        button=self._gtk.Button('move',TITLE,scale=.7,position=Gtk.PositionType.LEFT)
        button.connect('clicked',lambda _:screen.show_panel('xy151_panel',title=TITLE))
        box.pack_start(button,True,True,0)
        box.reorder_child(button,3)

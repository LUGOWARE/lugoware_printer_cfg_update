from gi.repository import Gtk
from ks_includes.screen_panel import ScreenPanel
from ks_includes.design3_details import compact

class Panel(ScreenPanel):
    def __init__(self,screen,title=None):
        super().__init__(screen,title or _('Settings'))
        box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8,valign=Gtk.Align.START)
        for caption,icon,target in [(_('Tool temperatures'),'heat-up','tool_temperature'),(_('Fan'),'fan','fan')]:
            button=self._gtk.Button(icon,caption,position=Gtk.PositionType.LEFT)
            compact(self,button,icon,height=94)
            button.connect('clicked',self.menu_item_clicked,{'panel':target})
            box.pack_start(button,False,True,0)
        self.content.add(box)

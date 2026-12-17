from gi.repository import Gtk
from ks_includes.screen_panel import ScreenPanel

class Panel(ScreenPanel):
    def __init__(self,screen,title):
        super().__init__(screen,title or _('Fine Tuning'))
        rows=[(_('Tool temperatures'),'heat-up','tool_temperature'),(_('Z offset'),'z-farther','design3_z_offset'),(_('Print speed'),'speed+','design3_print_speed'),(_('Extrusion'),'extrude','design3_flow'),(_('Fan'),'fan','fan')]
        self.service=self._gtk.Button('extrude',_('Tool service'),scale=.6)
        self.service.connect('clicked',self.menu_item_clicked,{'panel':'paused_tool_service'})
        self.service.set_no_show_all(True)
        for label,icon,target in rows:
            button=self._gtk.Button(icon,label,scale=.6)
            button.connect('clicked',self.menu_item_clicked,{'panel':target})
            self.content.pack_start(button,True,True,3)

        self.content.pack_start(self.service,False,True,3)

    def activate(self):
        paused=(self._printer.get_stat('print_stats','state')=='paused'
                and self._printer.get_stat('fast_cancel','phase') != 'dock_sensor_hold'
                and bool(self._printer.get_config_section('paused_tool_service')))
        self.service.set_visible(paused)
        if paused and self.service.get_child():self.service.get_child().show_all()

    def process_update(self,action,data):
        if action=='notify_status_update':self.activate()

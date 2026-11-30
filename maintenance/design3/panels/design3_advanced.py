from gi.repository import Gtk
from ks_includes.screen_panel import ScreenPanel

class Panel(ScreenPanel):
    def __init__(self,screen,title=None):
        super().__init__(screen,title or _('Advanced Settings'))
        entries=[(_('Advanced Move'),'move','move_advanced'),(_('Limits'),'speed+','limits'),(_('Pressure Advance'),'extrude','pressure_advance'),(_('Input Shaper'),'settings','input_shaper'),(_('Macros'),'custom-script','gcode_macros'),(_('Console'),'console','console')]
        if self._printer.get_config_section('firmware_retraction'):
            entries.append((_('Retraction'),'retract','retraction'))
        if self._printer.get_output_pins():entries.append((_('Output Pins'),'settings','pins'))
        for label,icon,target in entries:
            button=self._gtk.Button(icon,label,scale=.5)
            button.connect('clicked',self.menu_item_clicked,{'panel':target})
            self.content.pack_start(button,True,True,2)

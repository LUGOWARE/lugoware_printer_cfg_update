from gi.repository import Gtk
from ks_includes.screen_panel import ScreenPanel
class Panel(ScreenPanel):
    def __init__(self,screen,title=None,extra='settings'):
        super().__init__(screen,title or (_('Calibration') if extra=='calibration' else _('Settings')))
        entries=[(_('Bed Level'),'bed-level','bed_level'),(_('Bed Mesh'),'bed-mesh','bed_mesh'),(_('Z Calibrate'),'home-z','zcalibrate'),(_('Diagnostics'),'info','diagnostics')] if extra=='calibration' else [(_('Fan'),'fan','fan'),(_('Update'),'refresh','updater'),(_('KlipperScreen'),'settings','settings'),(_('System'),'info','system')]
        box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8,hexpand=True,vexpand=True)
        if extra != 'calibration':entries.extend([(('알림' if self._config.get_main_config().get('language','en') == 'ko' else _('Notifications')),'d3-notifications','notifications'),(_('Console'),'console','console')])
        for name,icon,panel in entries:
            b=self._gtk.Button(icon,name,scale=.7,position=Gtk.PositionType.LEFT)
            b.test_navigation=True
            b.connect('clicked',lambda w,p=panel,n=name:self._screen.show_panel(p,title=n))
            box.pack_start(b,True,True,0)
        self.content.add(box)
        self.section=extra

    def set_extra(self,extra='settings',**kwargs):
        if extra != self.section:
            self.__init__(self._screen,None,extra)

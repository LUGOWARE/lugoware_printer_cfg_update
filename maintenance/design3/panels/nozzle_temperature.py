from panels.heater_temperature import Panel as HeaterPanel

class Panel(HeaterPanel):
    def __init__(self,screen,title,**kwargs):
        kwargs['extra']=screen.printer.get_stat('toolhead','extruder') or 'extruder'
        super().__init__(screen,title,**kwargs)

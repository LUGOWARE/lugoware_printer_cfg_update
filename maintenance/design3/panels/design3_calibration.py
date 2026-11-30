from panels.design3_hub import Panel as Hub
class Panel(Hub):
    def __init__(self,screen,title=None):
        super().__init__(screen,title,extra='calibration')

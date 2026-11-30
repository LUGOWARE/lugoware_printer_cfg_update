from panels.settings import Panel as Settings
class Panel(Settings):
    def __init__(self,screen,title=None):
        super().__init__(screen,title or _('Screen settings'),extra='advanced')
